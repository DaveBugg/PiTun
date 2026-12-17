"""Linux integration fixture. Run through test_leak_guard inside unshare -n only.

Client and upstream have their own network namespaces. No physical NIC, host
firewall or real public network is used. Each listener returns its identity.
"""
from contextlib import ExitStack
import json
import os
import socket
import subprocess as sp
import sys
import time

LISTENER = """
import selectors, socket, sys
poll = selectors.DefaultSelector()
for port in map(int,sys.argv[3:]):
 for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
  sock = socket.socket(socket.AF_INET6,kind)
  sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
  sock.bind((sys.argv[1],port))
  if kind == socket.SOCK_STREAM:
   sock.listen()
  poll.register(sock,selectors.EVENT_READ,kind)
print('ready',flush=True)
while True:
 for key, _ in poll.select():
  sock = key.fileobj
  if key.data == socket.SOCK_DGRAM:
   _, addr = sock.recvfrom(1024)
   sock.sendto(sys.argv[2].encode(),addr)
  else:
   conn,_=sock.accept()
   with conn:
    conn.recv(32)
    conn.sendall(sys.argv[2].encode())
"""
REQUEST = """
import socket, sys
ip, port, proto = sys.argv[1:4]
family = socket.AF_INET6 if ':' in ip else socket.AF_INET
with socket.socket(family, socket.SOCK_DGRAM if proto == 'udp' else socket.SOCK_STREAM) as s:
 if len(sys.argv)>4:
  s.bind(('0.0.0.0',int(sys.argv[4])))
 s.settimeout(0.6)
 try:
  s.connect((ip,int(port)))
  s.send(b'probe')
  print(s.recv(128).decode())
 except OSError:
  print('blocked')
"""


def run(*args, data=None):
    return sp.run(args, input=data, text=True, check=True, stdout=sp.PIPE, timeout=6).stdout.strip()


def child(stack, *args):
    process = stack.enter_context(sp.Popen(args, stdout=sp.PIPE, text=True))
    stack.callback(process.terminate)
    return process


def link(stack, dev):
    process = child(stack, "unshare", "-n", "sh", "-c", "echo ready; exec sleep 60")
    assert process.stdout.readline().strip() == "ready"
    ns = ["nsenter", "-t", str(process.pid), "-n", "--"]
    assert run(*ns, "readlink", "/proc/self/ns/net") != os.readlink("/proc/self/ns/net")
    run("ip", "link", "add", dev, "type", "veth", "peer", "name", "end" + dev)
    run("ip", "link", "set", "end" + dev, "netns", str(process.pid))
    run(*ns, "ip", "link", "set", "lo", "up")
    return ns


def network(stack, dev, n):
    ns = link(stack, dev)
    for commands, name, suffix in (([], dev, 1), (ns, "end" + dev, 2)):
        run(*commands, "ip", "link", "set", name, "up")
        run(*commands, "ip", "addr", "add", f"{n}.{suffix}/24", "dev", name)
        run(*commands, "ip", "-6", "addr", "add", f"2001:db8:{dev[-1]}::{suffix}/64", "dev", name, "nodad")
    run(*ns, "ip", "route", "add", "default", "via", n + ".1")
    run(*ns, "ip", "-6", "route", "add", "default", "via", f"2001:db8:{dev[-1]}::1")
    return ns


def gateway(stack, scripts):
    """Client, PiTun and upstream share a LAN. Keep one old UDP NAT mapping."""
    run("ip", "link", "add", "client0", "type", "bridge")
    run("ip", "addr", "add", "192.0.2.1/24", "dev", "client0")
    run("ip", "link", "set", "client0", "up")
    run("sysctl", "-qw", "net.ipv4.conf.all.send_redirects=1")
    client, upstream = link(stack, "pc"), link(stack, "gw")
    for ns, dev, suffix in [(client, "pc", 2), (upstream, "gw", 254)]:
        run("ip", "link", "set", dev, "master", "client0")
        run("ip", "link", "set", dev, "up")
        run(*ns, "ip", "link", "set", "end" + dev, "up")
        run(*ns, "ip", "addr", "add", f"192.0.2.{suffix}/24", "dev", "end" + dev)
    lan, remote = "192.0.2.1", "198.51.100.53"
    run(*client, "ip", "route", "add", "default", "via", lan)
    run(*upstream, "ip", "addr", "add", remote + "/32", "dev", "lo")
    run("ip", "route", "add", "default", "via", "192.0.2.254")
    for ns, label, ports in [([], "pitun", ("53",)), ([], "panel", ("80", "443")),
                             ([], "rescue", ("911",)), (upstream, "remote", ("53", "443", "853"))]:
        listen = "::ffff:" + remote if ns else "::"
        listener = child(stack, *ns, sys.executable, "-c", LISTENER, listen, label, *ports)
        assert listener.stdout.readline().strip() == "ready"
    run("nft", "-f", "-", data="""
table ip existing_nat {
    chain prerouting { type nat hook prerouting priority dstnat; policy accept; }
    chain postrouting { type nat hook postrouting priority srcnat; policy accept;
        ip saddr 192.0.2.2 ip daddr 198.51.100.53 masquerade
    }
}
""")

    def redirects():
        with open("/proc/net/snmp") as f:
            rows = [r.split() for r in f if r.startswith("Icmp:")]
        return int(dict(zip(*rows))["OutRedirects"])

    def probe(ip, port, proto="tcp", *source):
        return run(*client, sys.executable, "-c", REQUEST, ip, str(port), proto, *source)

    assert probe(remote, 53, "udp", "31278") == "remote"
    initial = redirects()
    assert initial > 0
    run("nft", "-f", "-", data=scripts["normal"])
    assert probe(remote, 53, "udp", "31278") == "blocked"
    for proto in ["udp", "tcp"]:
        assert probe(remote, 53, proto) == "pitun"
        assert probe(lan, 53, proto) == "pitun"
        assert probe(remote, 853, proto) == "blocked"
    assert redirects() == initial
    for port in (80, 443):
        assert probe(lan, port) == "panel"
    run("nft", "-f", "-", data=scripts["rescue"])
    for port in (80, 443, 911):
        assert probe(lan, port) == "rescue"
    assert probe(remote, 53, "udp") == "pitun"
    assert probe(remote, 443) == "remote"
    run("nft", "delete", "table", "ip", "pitun_rescue")
    for port in (80, 443):
        assert probe(lan, port) == "panel"
    print(run("nft", "-j", "list", "table", "inet", "pitun_leak"))


def main():
    if os.readlink("/proc/self/ns/net") == os.readlink("/proc/1/ns/net") or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Requires a fresh isolated network namespace")
    scripts = json.load(sys.stdin)
    with ExitStack() as stack:
        run("ip", "link", "set", "lo", "up")
        run("sysctl", "-qw", "net.ipv4.ip_forward=1", "net.ipv6.conf.all.forwarding=1")
        if "rescue" in scripts:
            return gateway(stack, scripts)
        client = network(stack, "client0", "192.0.2")
        upstream = network(stack, "uplink1", "198.51.100")
        known = scripts["known"]
        run(*upstream, "ip", "addr", "add", known + "/32", "dev", "enduplink1")
        run("ip", "route", "add", known + "/32", "via", "198.51.100.2")
        for ns, label, ports in [([], "pitun", ("53", "911")), (upstream, "remote", ("53", "443", "853"))]:
            listener = child(stack, *ns, sys.executable, "-c", LISTENER, "::", label, *ports)
            assert listener.stdout.readline().strip() == "ready"

        def probe(ip, port, expected, proto="udp", namespace=client, warmup=False):
            actual = run(*namespace, sys.executable, "-c", REQUEST, ip, str(port), proto)
            # A new veth pair may still be completing IPv6 neighbour discovery.
            if warmup:
                for _ in range(5):
                    if actual == expected:
                        break
                    time.sleep(0.3)
                    actual = run(*namespace, sys.executable, "-c", REQUEST, ip, str(port), proto)
            assert actual == expected, (ip, port, proto, actual, expected)

        other = "198.51.100.2"
        v6 = "2001:db8:1::2"
        probe(other, 53, "remote")
        probe(v6, 443, "remote", "tcp", warmup=True)
        # Docker already owns a NAT hook on a real box. Simulate the PiTun
        # TPROXY socket selection point as a trap for unreserved client DNS.
        run("nft", "-f", "-", data="""
table ip existing_nat {
    chain prerouting { type nat hook prerouting priority dstnat; policy accept; }
}
table inet proxy_check {
    chain prerouting {
        type filter hook prerouting priority mangle - 1; policy accept;
        iifname "client0" meta mark 255 return
        iifname "client0" meta l4proto { tcp, udp } th dport 53 drop
    }
}
""")
        run("nft", "-f", "-", data=scripts["strict"])
        for proto in ("udp", "tcp"):
            probe(other, 53, "pitun", proto)
            probe(other, 853, "blocked", proto)
            probe(known, 443, "blocked", proto)
            probe(other, 443, "remote", proto)
            probe(v6, 443, "blocked", proto)
            probe("192.0.2.1", 911, "pitun", proto)
            probe("198.51.100.1", 53, "pitun", proto, upstream)
        probe(other, 53, "remote", namespace=[])
        probe("192.0.2.1", 53, "pitun")
        active = run("nft", "-j", "list", "table", "inet", "pitun_leak")
        run("nft", "-f", "-", data=scripts["normal"])
        probe(known, 443, "remote", "tcp")
        probe(other, 853, "blocked")
        run("nft", "-f", "-", data=scripts["off"])
        run("nft", "delete", "table", "inet", "proxy_check")
        probe(other, 53, "remote")
        probe(v6, 443, "remote", "tcp")
        probe(other, 853, "remote")
        print(active)


if __name__ == "__main__":
    main()
