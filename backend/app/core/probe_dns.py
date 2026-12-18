"""IPv4 bootstrap for direct probes that must work independently of Xray."""
import asyncio
import ipaddress
import os
import socket
import threading

from app.core import host_doh

# Leave half the host worker's slots for ordinary system queries during a sweep.
_slots = threading.BoundedSemaphore(8)


def _lookup(domain: str, target: tuple[str, int]) -> str:
    from app.api.dns import _build_dns_a_query, _parse_dns_a_records

    txid = os.urandom(2)
    query = _build_dns_a_query(domain, txid)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(3)
        if target[1] == 53:
            try:
                sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_MARK"), 0xFF)
            except (OSError, AttributeError):
                pass
        sock.connect(target)
        sock.send(query)
        reply = sock.recv(65535)
    try:
        answers = _parse_dns_a_records(reply, txid)
    except RuntimeError as exc:
        raise OSError("DNS probe failed") from exc
    if not answers:
        raise OSError("No IPv4 answer for probe")
    return answers[0]


def lookup(domain: str) -> tuple[str, bool]:
    """Return the answer and whether it came from the local DoH service."""
    ports = host_doh.probe_ports()
    if not ports:
        return _lookup(domain, ("8.8.8.8", 53)), False
    with _slots:
        for port in ports:
            try:
                return _lookup(domain, ("127.0.0.1", port)), True
            except OSError:
                continue
    raise OSError("System DoH could not resolve the probe address")


async def resolve_ipv4(address: str) -> str:
    try:
        return str(ipaddress.IPv4Address(address))
    except ipaddress.AddressValueError:
        pass
    ip, _ = await asyncio.to_thread(lookup, address)
    return ip
