"""One uncached DNS probe using the installed Xray and the current config."""
import ipaddress
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from app.config import settings
from app.core.dns_policy import resolver_host

_lock = threading.Lock()


def domain_name(raw: str) -> str:
    name = raw.strip().removesuffix(".").encode("idna").decode("ascii").lower()
    if not name or len(name) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in name.split(".")
    ):
        raise ValueError("Invalid domain")
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return name
    raise ValueError("A domain is required")


def probe_config(live: dict, port: int) -> dict:
    inbound = next(i for i in live["inbounds"] if i["tag"] == "dns-in")
    routing = live["routing"]
    return {
        "dns": live["dns"], "outbounds": live["outbounds"],
        # NodeCircle's fallback needs this dependency. Never probe real nodes in the background.
        **({"observatory": {"subjectSelector": ["dns-trace-unused"], "probeInterval": "1h"}}
           if "observatory" in live else {}),
        "log": {"loglevel": "info", "dnsLog": True},
        "inbounds": [{**inbound, "listen": "127.0.0.1", "port": port,
                      "settings": {**inbound["settings"], "network": "udp"}}],
        "routing": {**routing, "rules": [
            r for r in routing["rules"] if r.get("outboundTag") != "api"
        ]},
    }


def evidence(lines: str, domain: str, *, negative: bool = False) -> dict:
    """Correlate A answers with resolver dials. Ignore failed fallback attempts."""
    dials = {}
    result = {"server": None, "transport": None, "outbound": None}
    for line in lines.splitlines():
        dial = re.search(r"taking detour \[([\w.-]+)] for \[(?:tcp|udp):([^ ]+):\d+]", line)
        if dial:
            dials[dial[2].strip("[]").lower()] = dial[1]
        answer = re.search(
            r"\b(DOH//|DOHL//|UDP:|TCP:|DOQ//)([^ ]+) got answer: ([^ ]+) TypeA -> \[([^\]]*)]", line
        )
        if not answer or answer[3].rstrip(".").lower() != domain:
            continue
        if not answer[4] and not negative:
            continue
        server = resolver_host(answer[2])
        protocol = answer[1].rstrip(":/")
        result = {"server": server, "transport": protocol.lower(),
                  "outbound": "direct" if protocol == "DOHL" else dials.get(server)}
    return result


def _varint(n: int) -> bytes:
    return bytes([n]) if n < 128 else bytes([128 | (n & 127)]) + _varint(n >> 7)


def _field(key: int, data: bytes) -> bytes:
    return bytes([key * 8 + 2]) + _varint(len(data)) + data


def site_route(domain: str) -> str | None:
    """Read-only RoutingService.TestRoute, TCP/443 on the default LAN inbound."""
    # RoutingContext fields 1/2/6/7/8: inbound, TCP, port, domain, TLS.
    ctx = _field(1, b"tproxy-tcp") + b"\x10\x02\x30\xbb\x03" + _field(7, domain.encode()) + _field(8, b"tls")
    msg = _field(1, ctx) + _field(2, b"outbound")
    try:
        resp = subprocess.run([
            "curl", "--disable", "--silent", "--noproxy", "*", "--max-time", "3",
            "--http2-prior-knowledge", "-H", "Content-Type: application/grpc", "-H", "TE: trailers",
            "--data-binary", "@-", f"http://127.0.0.1:{settings.xray_api_port}/xray.app.router.command.RoutingService/TestRoute",
        ], input=b"\0" + len(msg).to_bytes(4, "big") + msg, capture_output=True, timeout=4, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    # Field 12 is the chosen outbound. Never interpret a partial or error frame.
    data = resp.stdout
    if len(data) < 8 or data[0] or int.from_bytes(data[1:5], "big") != len(data) - 5:
        return None
    # Walk the length-delimited group tags (11) and final outbound (12)
    # once. Both field keys are also legal characters inside tag names.
    pos = 5
    while pos < len(data):
        key = data[pos]
        pos += 1
        if key not in (0x5A, 0x62):
            return None
        size = 0
        for shift in range(0, 35, 7):
            if pos == len(data):
                return None
            byte = data[pos]
            pos += 1
            size |= (byte & 127) << shift
            if byte < 128:
                break
        else:
            return None
        end = pos + size
        if end > len(data) or not re.fullmatch(rb"[\w.-]+", data[pos:end]):
            return None
        if key == 0x62:
            return data[pos:end].decode("ascii") if size <= 100 and end == len(data) else None
        pos = end
    return None


def trace(domain: str) -> dict:
    """No writes to live config, no changes to logging or the running process."""
    from app.api.dns import _build_dns_a_query, _parse_dns_a_records

    if not _lock.acquire(blocking=False):
        raise BlockingIOError
    try:
        live = json.loads(Path(settings.xray_config_path).read_text())
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cfg = probe_config(live, port)
        with tempfile.TemporaryFile() as logs, subprocess.Popen(
            [settings.xray_binary, "run", "-c", "stdin:"], stdin=subprocess.PIPE,
            stdout=logs, stderr=subprocess.STDOUT,
        ) as process:
            try:
                assert process.stdin is not None
                process.stdin.write(json.dumps(cfg).encode())
                process.stdin.close()
                # Large routing lists can take over 10s to load on ARM.
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and process.poll() is None:
                    time.sleep(.05)
                    if b" started" in getattr(os, "pread")(logs.fileno(), 65536, 0):
                        break
                else:
                    raise RuntimeError("Probe unavailable")
                started = time.monotonic()
                txid = os.urandom(2)
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                    client.settimeout(14)
                    client.connect(("127.0.0.1", port))
                    client.send(_build_dns_a_query(domain, txid))
                    reply = client.recv(65535)
                    if len(reply) < 12 or reply[:2] != txid or not reply[2] & 0x80:
                        raise RuntimeError("Invalid probe response")
                    rcode = reply[3] & 15
                    ips = [] if rcode else _parse_dns_a_records(reply, txid)
                latency = round((time.monotonic() - started) * 1000)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            logs.seek(0)
            details = evidence(logs.read(262144).decode(errors="replace"), domain, negative=rcode == 3)
        return {"domain": domain, "resolved_ips": ips, "latency_ms": latency, "rcode": rcode,
                "site_outbound": site_route(domain), **details}
    finally:
        _lock.release()
