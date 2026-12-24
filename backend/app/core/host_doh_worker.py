"""Independent, loopback-only host resolver. Runs with the host's Python stdlib."""
import concurrent.futures
import http.client
import os
import selectors
import socket
import ssl
import struct
import sys
import threading

# Fixed IP endpoints avoid resolving the DoH server through the service itself.
ENDPOINTS = ("1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "77.88.8.8", "77.88.8.1")
BASE_PORT = 17530


def tls_context():
    context = ssl.create_default_context()
    # Apply the application floor, preserving any stricter system policy
    # before the context is shared with the worker threads.
    system_minimum = context.minimum_version
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if system_minimum > ssl.TLSVersion.TLSv1_2:
        context.minimum_version = system_minimum
    return context


def exchange(ip, query, context):
    if len(query) < 12 or query[2] & 0x80:
        raise ValueError("Invalid DNS query")
    conn = http.client.HTTPSConnection(ip, 443, timeout=3, context=context)
    try:
        # The box's own bootstrap DNS must never depend on transparent routing.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
            raw.settimeout(3)
            raw.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_MARK", 36), 255)
            raw.connect((ip, 443))
            conn.sock = context.wrap_socket(raw, server_hostname=ip)
            conn.request("POST", "/dns-query", query, {
                "Accept": "application/dns-message", "Content-Type": "application/dns-message",
            })
            resp = conn.getresponse()
            if resp.status != 200 or resp.headers.get_content_type() != "application/dns-message":
                raise ValueError("DoH rejected")
            data = resp.read(65536)
            if not 12 <= len(data) <= 65535 or not data[2] & 0x80 or data[:2] != query[:2]:
                raise ValueError("Invalid DNS response")
            return data
    finally:
        conn.close()


def _receive(conn, size):
    buf = bytearray()
    while len(buf) < size:
        part = conn.recv(size - len(buf))
        if not part:
            raise OSError("Incomplete query")
        buf.extend(part)
    return bytes(buf)


def serve(ips):
    context = tls_context()
    slots = threading.BoundedSemaphore(16)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=16)
    selector = selectors.DefaultSelector()
    for ip in ips:
        port = BASE_PORT + ENDPOINTS.index(ip)
        for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
            listener = socket.socket(socket.AF_INET, kind)
            if kind == socket.SOCK_STREAM:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", port))
            if kind == socket.SOCK_STREAM:
                listener.listen(16)
            selector.register(listener, selectors.EVENT_READ, ip)

    def handle(ip, sock, peer, data):
        tcp = data is None
        try:
            if tcp:
                sock.settimeout(3)
                data = _receive(sock, int.from_bytes(_receive(sock, 2), "big"))
            result = exchange(ip, data, context)
            if tcp:
                sock.sendall(struct.pack("!H", len(result)) + result)
            else:
                sock.sendto(result, peer)
        except (ValueError, OSError, http.client.HTTPException):
            # No plaintext retry and no logging of names.
            pass
        finally:
            if tcp:
                sock.close()
            slots.release()

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
        notify.connect(os.environ["NOTIFY_SOCKET"].replace("@", "\0", 1))
        notify.sendall(b"READY=1")
    while True:
        for key, _ in selector.select():
            sock = key.fileobj
            if sock.type == socket.SOCK_STREAM:
                sock, peer = sock.accept()
                data = None
            else:
                data, peer = sock.recvfrom(65535)
            if slots.acquire(False):
                pool.submit(handle, key.data, sock, peer, data)
            elif data is None:
                sock.close()


if __name__ == "__main__":
    serve(sys.argv[1:])
