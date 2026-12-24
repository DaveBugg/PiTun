"""Disposable Linux gateway, LAN client and upstream. Requires unshare -n."""
from contextlib import ExitStack
import json
import os
import socket
import subprocess
import sys
import time

from netns_leak_guard import LISTENER, REQUEST, child, network, run


# Keep both UDP sockets and the SOCKS association alive across the restart.
GAME = r"""
import socket, struct, sys
gateway = '192.0.2.1'
remote = ('198.51.100.2', 27015)
control = socket.create_connection((gateway, 1081), 2)
control.sendall(b'\x05\x01\x00')
assert control.recv(2, socket.MSG_WAITALL) == b'\x05\x00'
control.sendall(b'\x05\x03\x00\x01' + bytes(6))
reply = control.recv(10, socket.MSG_WAITALL)
assert reply[:4] == b'\x05\x00\x00\x01', reply
relay = (gateway, int.from_bytes(reply[-2:], 'big'))
header = bytes(3) + b'\x01' + socket.inet_aton(remote[0]) + struct.pack('!H', remote[1])
direct, socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2)]
for s in (direct, socks):
    s.settimeout(1)
for _ in sys.stdin:
    direct.sendto(b'game', remote)
    socks.sendto(header + b'game', relay)
    assert direct.recvfrom(1024)[0] == b'upstream'
    assert socks.recvfrom(1024)[0] == header + b'upstream'
    print('ok', flush=True)
"""


def start_xray(stack, config, port):
    process = stack.enter_context(subprocess.Popen(
        [os.environ["FLEET_XRAY_BINARY"], "run", "-c", "stdin:"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
    ))
    stack.callback(process.terminate)
    process.stdin.write(json.dumps(config))
    process.stdin.close()
    for _ in range(50):
        assert process.poll() is None
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.1):
                return process
        except OSError:
            time.sleep(.05)
    raise AssertionError("Xray failed to listen")


def main():
    assert os.readlink("/proc/self/ns/net") != os.readlink("/proc/1/ns/net")
    assert socket.if_nameindex() == [(1, "lo")]
    cfg, endpoint, rules, mac, direct = json.load(sys.stdin)
    with ExitStack() as stack:
        run("ip", "link", "set", "lo", "up")
        run("sysctl", "-qw", "net.ipv4.ip_forward=1")
        client = network(stack, "lan0", "192.0.2")
        remote = network(stack, "wan1", "198.51.100")
        run(*client, "ip", "link", "set", "endlan0", "address", mac)
        run("ip", "rule", "add", "fwmark", "1", "lookup", "100")
        run("ip", "route", "add", "local", "default", "dev", "lo", "table", "100")
        run("nft", "-f", "-", data="""
table ip test_nat {
    chain postrouting { type nat hook postrouting priority srcnat; oifname "wan1" masquerade; }
}
""")
        for ns, label, port in [(remote, "upstream", "27015"), ([], "selected", "38002")]:
            listener = child(stack, *ns, sys.executable, "-c", LISTENER, "::", label, port)
            assert listener.stdout.readline().strip() == "ready"
        main_process = start_xray(stack, cfg, 1080)
        proxy = start_xray(stack, endpoint, 1081)
        run("nft", "-f", "-", data=rules)
        for proto in ("tcp", "udp"):
            assert run(*client, sys.executable, "-c", REQUEST,
                       "198.51.100.2", "27015", proto) == "selected"
        run(*client, "ip", "link", "set", "endlan0", "address", direct)
        run("ip", "neigh", "flush", "dev", "lan0")
        game = stack.enter_context(subprocess.Popen(
            [*client, sys.executable, "-c", GAME], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True,
        ))
        stack.callback(game.terminate)

        def exchange():
            assert game.stdin is not None and game.stdout is not None
            game.stdin.write("send\n")
            game.stdin.flush()
            assert game.stdout.readline().strip() == "ok"

        exchange()
        main_process.terminate()
        main_process.wait(timeout=3)
        for _ in range(10):
            run("nft", "-f", "-", data=rules)
            exchange()
        start_xray(stack, cfg, 1080)
        exchange()
        assert proxy.poll() is None
        print("MAC TCP/UDP and DIRECT + SOCKS UDP passed")


if __name__ == "__main__":
    main()
