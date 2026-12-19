"""PiTun host watchdog. No dependencies on the managed app or its interpreter."""
from __future__ import annotations

import collections
import concurrent.futures
import contextlib
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
STATE = Path("/var/lib/pitun-rescue")
CERTS = Path("/etc/pitun/certs")
ROOT = Path("/opt/pitun")
LOCK = Path("/var/lock/pitun-update.lock")
PORT = 911
EXPORT_SOCKET = b"\0pitun-recovery-v1"
PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
INTERFACE = re.compile(r"[A-Za-z0-9._-]{1,15}")
LOG = logging.getLogger("rescue")


def cmd(*args, timeout=8, data=None):
    """Fixed argv only. Do not pipe diagnostics or service logs to clients."""
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout, text=True)
    if result.returncode:
        raise RuntimeError(args[0] + " failed")
    return result.stdout.strip()


def atomic(path, content, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            os.fchmod(f.fileno(), mode)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def read_settings():
    # Keep a last known network selection outside the app database. Never
    # infer that a host with a missing database is a single-interface gateway.
    db = ROOT / "data/pitun.db"
    with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.4)) as con:
        con.execute("PRAGMA trusted_schema=OFF")
        rows = dict(con.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('operating_mode','interface','lan_interface','wan_interface','wan_admin_access')"))
    if rows.get("operating_mode") not in {"router", "gateway", "proxy"}:
        raise ValueError("network not configured")
    return rows


def upstream_address(filename="home-network"):
    """Explicit local opt-in, pinned to a single host address and its subnet."""
    path = STATE / filename
    try:
        if trusted_file(path):
            address = ipaddress.IPv4Interface(path.read_text().strip())
            if any(address.network.subnet_of(n) for n in PRIVATE):
                return address
    except (OSError, ValueError):
        pass
    return None


def trusted(settings, links, home=None):
    """Bind only the private address on the configured management interface."""
    router = settings["operating_mode"] == "router"
    primary = settings.get("lan_interface" if router else "interface", "")
    names = {primary}
    uplink = None
    if router:
        names.add("br-lan")
        wan = settings.get("wan_interface") or settings.get("interface")
        names.discard(wan)
        if home and settings.get("wan_admin_access") == "true" and wan:
            uplink = wan
            names.add(wan)
    result = []
    for link in links:
        name = link.get("ifname", "")
        if name not in names or not INTERFACE.fullmatch(name) or name == "lo":
            continue
        for addr in link.get("addr_info", []):
            if addr.get("family") != "inet" or addr.get("scope") != "global":
                continue
            ip = ipaddress.IPv4Interface(f"{addr['local']}/{addr['prefixlen']}")
            if name == uplink and ip != home:
                continue
            if any(ip.network.subnet_of(net) for net in PRIVATE):
                result.append((name, str(ip.ip), str(ip.network)))
    return sorted(set(result))


def network():
    cache = STATE / "interfaces.json"
    try:
        settings = read_settings()
    except (OSError, sqlite3.Error, ValueError):
        if not cache.is_file():
            return []
        settings = json.loads(cache.read_bytes())
    else:
        raw = json.dumps(settings, sort_keys=True).encode()
        if not cache.exists() or cache.read_bytes() != raw:
            atomic(cache, raw)
    links = json.loads(cmd("ip", "-j", "-4", "addr", "show", timeout=2))
    return trusted(settings, links, upstream_address())


class NetworkLease:
    """Keep one link query in flight, separate from the repair worker and HTTPS."""

    def __init__(self, executor):
        self.executor = executor
        self.pending = None
        self.addresses = []
        self.expiry = self.next_check = 0

    def poll(self):
        """Return (permitted bindings, freshly verified). Never extend a stale grant."""
        now = time.monotonic()
        if self.pending is None and now >= self.next_check:
            self.started = now
            self.pending = self.executor.submit(network)
        if self.pending is not None and self.pending.done():
            query, self.pending = self.pending, None
            try:
                addresses = query.result()
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                LOG.warning("Address check unavailable (%s)", type(exc).__name__)
                self.next_check = now + 2
            except (ValueError, KeyError, TypeError, AttributeError):
                # Malformed configuration is not evidence of a trusted LAN.
                self.addresses = []
                self.next_check = now + 5
            else:
                # Discard late results, including a query stalled inside the kernel.
                if now < self.started + 20:
                    self.addresses = addresses
                    self.expiry = self.started + 20
                    self.next_check = now + (10 if addresses else 2)
                    return addresses, True
        if now >= self.expiry:
            self.addresses = []
        return self.addresses, False


def refresh_home_access(addresses):
    """Keep a short-lived LAN exception across atomic router firewall reloads."""
    home = upstream_address()
    if not home:
        return
    for dev, ip, cidr in addresses:
        if str(home.ip) != ip or str(home.network) != cidr:
            continue
        # A rule that survives a service crash cannot admit new connections
        # once the address lease expires. Never change the FORWARD chain.
        try:
            chain = cmd("nft", "list", "chain", "inet", "pitun_router", "input", timeout=1)
            rules = [
                'add set inet pitun_router rescue_home { type ipv4_addr; flags timeout; timeout 30s; }',
                'flush set inet pitun_router rescue_home',
                f'add element inet pitun_router rescue_home {{ {ip} }}',
            ]
            if "@rescue_home" not in chain:
                rules.append(f'insert rule inet pitun_router input iifname "{dev}" ip saddr {cidr} '
                             f'ip daddr @rescue_home tcp dport {PORT} ct state new accept')
            cmd("nft", "-f", "-", data="\n".join(rules) + "\n", timeout=1)
            # A home gateway may forward the private panel zone to this box.
            # Authorizing Recovery alone must never expose a DNS resolver.
            if upstream_address("home-dns") == home:
                scope = hashlib.sha256(f"{dev}/{home}".encode()).hexdigest()[:12]
                lease = "home_dns_" + scope
                dns = [
                    f'add set inet pitun_router {lease} {{ type ipv4_addr; flags timeout; timeout 30s; }}',
                    f'flush set inet pitun_router {lease}',
                    f'add element inet pitun_router {lease} {{ {ip} }}',
                ]
                if f"@{lease} " not in chain:
                    dns.append(f'insert rule inet pitun_router input iifname "{dev}" ip saddr {cidr} '
                               f'ip daddr @{lease} meta l4proto {{ tcp, udp }} th dport 53 ct state new counter accept')
                cmd("nft", "-f", "-", data="\n".join(dns) + "\n", timeout=1)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            # Docker can be down without a router table. The listener still
            # enforces the interface, destination and client subnet itself.
            pass


def certificate(addresses):
    """Use a separate leaf so a broken nginx key pair cannot disable recovery."""
    names = sorted({ip for _, ip, _ in addresses})
    cert, key = STATE / "tls.crt", STATE / "tls.key"
    ca = CERTS / "pitun-ca.crt"
    fingerprint = hashlib.sha256(ca.read_bytes()).hexdigest() if ca.is_file() else ""
    manifest = STATE / "tls.json"
    expected = json.dumps([names, fingerprint]).encode()
    if cert.is_file() and key.is_file() and manifest.is_file():
        if manifest.read_bytes() == expected:
            try:
                cmd("openssl", "x509", "-in", cert, "-noout", "-checkend", "604800")
                return False
            except RuntimeError:
                pass  # Renew before expiry, even without an interface change.
        if not fingerprint or not (CERTS / "pitun-ca.key").is_file():
            return False
    with tempfile.TemporaryDirectory(dir=STATE) as folder:
        d = Path(folder)
        san = "DNS:pitun,DNS:pitun.local," + ",".join("IP:" + x for x in names)
        (d / "ext").write_text("subjectAltName=" + san + "\nbasicConstraints=critical,CA:FALSE\n"
                               "keyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n")
        cmd("openssl", "req", "-new", "-nodes", "-newkey", "rsa:2048", "-keyout", d / "tls.key",
            "-out", d / "csr", "-subj", "/CN=PiTun Recovery")
        cmd("openssl", "x509", "-req", "-in", d / "csr", "-CA", ca, "-CAkey", CERTS / "pitun-ca.key",
            "-set_serial", "0x" + secrets.token_hex(16), "-days", "825", "-sha256",
            "-extfile", d / "ext", "-out", d / "tls.crt")
        for path in (cert, key):
            os.replace(d / path.name, path)
        atomic(manifest, expected)
    return True


def fallback_script(addresses):
    # Expiring set: a dead watchdog cannot permanently intercept management.
    # Run after PiTun mangle and before Docker destination NAT.
    ips = ", ".join(sorted({ip for _, ip, _ in addresses}))
    rules = "\n".join(
        f' iifname "{dev}" ip saddr {cidr} ip daddr {ip} ip daddr @live tcp dport {{ 80, 443 }} redirect to :{PORT}'
        for dev, ip, cidr in addresses)
    return f"""add table ip pitun_rescue
delete table ip pitun_rescue
table ip pitun_rescue {{
 set live {{ type ipv4_addr; flags timeout; timeout 20s; elements = {{ {ips} }} }}
 chain rescue {{
  type nat hook prerouting priority -105; policy accept;
{rules}
 }}
}}
"""


def withdraw():
    # The redirect also expires in the kernel if nft is temporarily blocked.
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(["nft", "delete", "table", "ip", "pitun_rescue"],
                       capture_output=True, timeout=1)


def probe(port, path, *, ui=False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        conn.request("GET", path, headers={"Connection": "close"})
        r = conn.getresponse()
        body = r.read(65536)
        if r.status != 200:
            return False
        if ui:
            return b'id="root"' in body and b"/assets/" in body
        return json.loads(body).get("status") == "ok"
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def health():
    # Probing the engine socket would start Docker via socket activation.
    try:
        docker = cmd("systemctl", "is-active", "docker.service", timeout=2) == "active"
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        docker = False
    backend = probe(8000, "/health/ready")
    ui = probe(80, "/", ui=True)
    edge = ui and probe(80, "/health/ready")
    return {"docker": docker, "backend": backend, "ui": ui, "edge": edge,
            "ready": backend and edge}


class Failover:
    def __init__(self):
        self.failures = self.successes = 0
        self.active = False

    def observe(self, ready):
        self.failures = 0 if ready else self.failures + 1
        self.successes = self.successes + 1 if ready else 0
        if self.failures >= 2:
            self.active = True
        if self.successes >= 2:
            self.active = False
        return self.active


def ensure_engine():
    if not health()["docker"]:
        cmd("systemctl", "start", "docker.service", timeout=45)

    # systemd can report active while the daemon still initializes its socket.
    def available():
        try:
            return bool(cmd("docker", "info", "--format", "{{.ServerVersion}}", timeout=4))
        except (RuntimeError, subprocess.TimeoutExpired):
            return False

    if not wait_for(available, 30):
        raise RuntimeError("Docker did not become ready")


def trusted_file(path):
    st = path.lstat()
    return not path.is_symlink() and st.st_uid == 0 and not st.st_mode & 0o022


def service(name):
    if name not in {"backend", "frontend", "nginx"}:
        raise ValueError("unknown service")
    unit = "pitun-" + name
    # A missing container can be recreated from local images only.
    existing = cmd("docker", "ps", "-a", "--filter", "name=^/" + unit + "$", "--format", "{{.Names}}")
    if existing != unit:
        compose = ROOT / "docker-compose.yml"
        for path in (ROOT, compose, ROOT / ".env"):
            if not trusted_file(path):
                raise RuntimeError("untrusted compose project")
        cmd("docker", "compose", "--project-directory", ROOT, "-f", compose, "up", "-d",
            "--no-deps", "--no-build", "--pull", "never", name, timeout=55)
    else:
        running = cmd("docker", "inspect", "-f", "{{.State.Running}}", unit)
        cmd("docker", "restart" if running == "true" else "start", unit, timeout=45)


def wait_for(predicate, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(1)
    return False


def repair():
    ensure_engine()
    if not probe(8000, "/health/ready"):
        service("backend")
        wait_for(lambda: probe(8000, "/health/ready"), 30)
    current = health()
    if not current["ui"]:
        service("frontend")
        wait_for(lambda: probe(80, "/", ui=True), 4)
    if not health()["edge"]:
        service("nginx")
    return wait_for(lambda: health()["ready"], 25)


def latest_backup():
    paths = [p for p in ROOT.glob("data-backup-pre-*.db")
             if re.fullmatch(r"data-backup-pre-[A-Za-z0-9._-]+\.db", p.name)
             and p.is_file() and trusted_file(p)]
    return max(paths, default=None, key=lambda x: x.stat().st_mtime_ns)


def verify_backup(path):
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("invalid backup")
        for table in ("user", "settings"):
            if not db.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone():
                raise ValueError("empty backup")


def restore_database(snapshot):
    """Explicit last resort. Preserve the DB and its WAL together while stopped."""
    candidate = latest_backup()
    if not candidate or snapshot != candidate.name or probe(8000, "/health/ready"):
        return False
    verify_backup(candidate)
    ensure_engine()
    data = ROOT / "data"
    if not trusted_file(data):
        return False
    original = data / "pitun.db"
    if original.is_symlink() or probe(8000, "/health/ready"):
        return False
    preserved = Path(tempfile.mkdtemp(prefix=".rescue-", dir=data))
    staged = preserved / "candidate.db"
    shutil.copyfile(candidate, staged)
    verify_backup(staged)
    cmd("docker", "stop", "pitun-backend", timeout=45)
    files = [data / ("pitun.db" + ext) for ext in ("", "-wal", "-shm", "-journal")]
    moved = []
    published = False
    try:
        for path in files:
            if path.exists():
                os.replace(path, preserved / path.name)
                moved.append(path)
        os.replace(staged, original)
        published = True
        service("backend")
        if wait_for(lambda: probe(8000, "/health/ready"), 45):
            return True
    except Exception:
        LOG.warning("Database restore interrupted")
    cmd("docker", "stop", "pitun-backend", timeout=45)
    for path in files:
        if published and path.exists():
            os.replace(path, preserved / ("failed-" + path.name))
    for path in moved:
        os.replace(preserved / path.name, path)
    service("backend")
    return False


def execute(action, snapshot):
    import fcntl
    with LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "updating"
        try:
            if action == "repair":
                ok = repair()
            elif action == "database":
                ok = restore_database(snapshot) and repair()
            else:
                return "denied"
            return "ok" if ok else "failed"
        except Exception as exc:
            LOG.error("Action %s failed (%s)", action, type(exc).__name__)
            return "failed"


def home_lans(addresses):
    """Only the local LAN. Even a trusted upstream or Group cannot opt in."""
    try:
        settings = json.loads((STATE / "interfaces.json").read_bytes())
        router = settings["operating_mode"] == "router"
        allowed = {settings["lan_interface"] if router else settings["interface"]}
        if router:
            allowed.add("br-lan")
            allowed.discard(settings.get("wan_interface") or settings.get("interface"))
        return [(dev, ip, net) for dev, ip, net in addresses if dev in allowed
                and (dev == "br-lan" or (Path("/sys/class/net") / dev / "device").exists())]
    except (OSError, ValueError, TypeError, KeyError):
        return []


def home_choice(lans):
    path = STATE / "home-repair.json"
    try:
        if trusted_file(path):
            pinned = json.loads(path.read_bytes())
            return next((row for row in lans if list(row) == pinned), None)
    except (OSError, ValueError):
        pass
    return None


def home_settings(request, addresses):
    lans = home_lans(addresses)
    path = STATE / "home-repair.json"
    if request == b"home-off":
        path.unlink(missing_ok=True)
    elif request.startswith(b"home-on:"):
        matches = [row for row in lans if row[1].encode() == request[8:]]
        if len(matches) != 1:
            return {"error": "lan"}
        atomic(path, json.dumps(matches[0]).encode())
    selected = home_choice(lans)
    return {"options": [{"ip": ip, "cidr": net} for _, ip, net in lans],
            "selected": selected[1] if selected else None, "configured": path.exists()}


def home_peer(peer, addresses):
    """Check the actual accepted TCP socket. Never trust a forwarded IP or worker flag."""
    try:
        if peer.family != socket.AF_INET or peer.type != socket.SOCK_STREAM:
            return False
        ip, port = peer.getsockname()
        dev = peer.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 16).rstrip(b"\0").decode()
        selected = home_choice(home_lans(addresses))
        return bool(selected and port == PORT and selected[:2] == (dev, ip)
                    and ipaddress.IPv4Address(peer.getpeername()[0]) in ipaddress.IPv4Network(selected[2]))
    except (OSError, ValueError, AttributeError):
        return False


def receive_control(parent, addresses):
    if not hasattr(socket, "recv_fds"):
        return parent.recv(2048), False
    data, fds, flags, _ = socket.recv_fds(parent, 2048, 1)
    allowed = False
    for fd in fds:
        try:
            with socket.socket(fileno=fd) as peer:
                if len(fds) == 1 and not flags & socket.MSG_CTRUNC:
                    allowed = home_peer(peer, addresses)
        except OSError:
            with contextlib.suppress(OSError):
                os.close(fd)
    return data, allowed


class Control:
    def __init__(self, secret, pool):
        self.secret = secret
        self.pool = pool
        self.job = None
        self.result = None
        self.failures = collections.deque(maxlen=12)
        self.next_home = 0

    def handle(self, packet, state, *, home=False):
        if self.job and self.job.done():
            self.result = self.job.result()
            self.job = None
        state = dict(state, busy=bool(self.job), result=self.result)
        if packet == b"status":
            return dict(state, home_repair=home)
        try:
            data = json.loads(packet)
            if not isinstance(data, dict):
                return {"error": "bad"}
            key = data.get("key")
            action = data.get("action")
            if action not in ("repair", "database") or not isinstance(key, str):
                return {"error": "bad"}
            now = time.monotonic()
            local = home and not key and action == "repair" and state.get("ready") is False
            if local and now < self.next_home:
                return {"error": "cooldown"}
            if not local and len(self.failures) == 12 and now - self.failures[0] < 60:
                return {"error": "rate"}
            if not local and not hmac.compare_digest(self.secret, key.encode()):
                self.failures.append(now)
                return {"error": "denied"}
            if self.job:
                return {"error": "busy"}
            if action == "database" and (state["backend"] or not state.get("snapshot")
                                          or data.get("snapshot") != state["snapshot"]
                                          or data.get("confirm") != "RESTORE" or self.result != "failed"):
                return {"error": "bad"}
            self.job = self.pool.submit(execute, action, state.get("snapshot"))
            if local:
                self.next_home = now + 300
            self.result = None
            return {"busy": True}
        except (ValueError, RecursionError):
            return {"error": "bad"}


def export_to_panel(conn, addresses, secret):
    """Private host ↔ backend channel. The public web worker has a different UID."""
    conn.settimeout(0.5)
    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != 0:
        return
    request = conn.recv(32)
    if request in (b"home", b"home-off") or request.startswith(b"home-on:"):
        conn.send(json.dumps(home_settings(request, addresses)).encode())
        return
    if request not in (b"addresses", b"key"):
        return
    reply = {"addresses": [ip for _, ip, _ in addresses]}
    if request == b"key":
        reply["key"] = secret.decode("ascii")
    conn.send(json.dumps(reply).encode())


def serve(addresses, control, lease):
    certificate(addresses)
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with parent, child, socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as panel:
        sources = [parent]
        try:
            panel.bind(EXPORT_SOCKET)
            panel.listen(4)
            sources.append(panel)
        except OSError:
            LOG.warning("Settings export unavailable")
        proc = subprocess.Popen([sys.executable, "-I", "-B", HERE / "web.py", str(child.fileno()),
                                 json.dumps(addresses)], pass_fds=(child.fileno(),))
        child.close()
        try:
            parent.settimeout(10)
            if parent.recv(16) != b"ready":
                raise RuntimeError("HTTPS listener failed")
            parent.settimeout(0.5)
            rule = Failover()
            next_probe = retry_route = 0
            status = {}
            renew = time.monotonic() + 86400
            routed = False
            while proc.poll() is None:
                now = time.monotonic()
                current, verified = lease.poll()
                if current != addresses:
                    return
                if verified:
                    refresh_home_access(addresses)
                if now >= renew:
                    renew = now + 86400
                    if certificate(addresses):
                        return
                if not status or now >= next_probe:
                    status = health()
                    source = None
                    if not status["backend"]:
                        with contextlib.suppress(OSError):
                            source = latest_backup()
                    status["snapshot"] = source.name if source else None
                    if rule.observe(status["ready"]):
                        if now >= retry_route:
                            try:
                                cmd("nft", "-f", "-", data=fallback_script(addresses), timeout=1)
                                routed = True
                            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                                LOG.warning("Automatic redirect unavailable, HTTPS 911 remains active")
                            retry_route = now + 6
                    elif routed:
                        withdraw()
                        routed = False
                        retry_route = 0
                    status["fallback"] = rule.active
                    next_probe = time.monotonic() + 3
                readable, _, _ = select.select(sources, [], [], 0.5)
                if panel in readable:
                    with contextlib.suppress(OSError):
                        conn, _ = panel.accept()
                        with conn:
                            export_to_panel(conn, addresses, control.secret)
                if parent not in readable:
                    continue
                packet, home = receive_control(parent, addresses)
                if not packet:
                    break
                parent.send(json.dumps(control.handle(packet, status, home=home)).encode())
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            withdraw()
        raise RuntimeError("listener exited")


def main():
    global ROOT
    ROOT = Path((STATE / "install-dir").read_text().strip())
    if not ROOT.is_absolute() or ROOT.resolve() != ROOT:
        raise SystemExit("Invalid installation directory")
    secret = (STATE / "access.key").read_bytes().strip()
    if not re.fullmatch(rb"[A-Za-z0-9_-]{32,64}", secret):
        raise SystemExit("Invalid recovery key")
    withdraw()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool, \
            concurrent.futures.ThreadPoolExecutor(max_workers=1) as links:
        control = Control(secret, pool)
        lease = NetworkLease(links)
        while True:
            addresses, verified = lease.poll()
            if not addresses or not verified:
                time.sleep(0.5)
                continue
            refresh_home_access(addresses)
            try:
                serve(addresses, control, lease)
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                LOG.warning("Recovery listener retry (%s)", type(exc).__name__)
                time.sleep(2)
            lease.next_check = 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
