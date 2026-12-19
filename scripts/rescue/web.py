"""Independent TLS listener. Only a narrow protocol crosses the privilege boundary."""
from __future__ import annotations

import http.server
import ipaddress
import json
import os
from pathlib import Path
import selectors
import socket
import socketserver
import ssl
import sys
import threading
from typing import cast

ASSETS = Path(__file__).resolve().parent
STATE = Path("/var/lib/pitun-rescue")
GROUP_SOCKET = Path("/etc/pitun/rescue-web/panel.sock")
PORT = 911
LOCK = threading.Lock()
SLOTS = threading.BoundedSemaphore(24)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "PiTun"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def send(self, code, body=b"", mime="application/json", location=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "frame-ancestors 'none'; form-action 'none'; connect-src 'self'; base-uri 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def authority(self):
        if isinstance(self.server, GroupServer):
            return self.headers.get("Host", "")
        return self.connection.getsockname()[0] + ":" + str(PORT)

    def canonical(self):
        if isinstance(self.server, GroupServer):
            return bool(self.authority())
        return (isinstance(self.connection, ssl.SSLSocket)
                and self.headers.get("Host", "") == self.authority())

    def request_control(self, packet):
        control = cast("Server", self.server).control
        try:
            with LOCK:
                if (isinstance(self.server, Server) and isinstance(self.connection, ssl.SSLSocket)
                        and hasattr(socket, "send_fds")):
                    socket.send_fds(control, [packet], [self.connection.fileno()])
                else:
                    control.send(packet)
                raw = control.recv(4096)
            reply = json.loads(raw)
        except (ValueError, OSError):
            return self.send(503)
        self.send({"bad": 400, "rate": 429, "cooldown": 429, "denied": 403, "busy": 409}.get(reply.get("error"), 200), raw)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/.well-known/pitun-rescue":
            return self.send(200, b'{"pitun_rescue":true}')
        if not self.canonical():
            # Only redirect document navigations. A failed API call should never
            # be treated as a successful response with HTML instead of JSON.
            if path.startswith(("/api/", "/health", "/assets/")):
                return self.send(503)
            source = "https" if isinstance(self.connection, ssl.SSLSocket) else "http"
            direct = self.headers.get("Host", "").endswith(":" + str(PORT))
            suffix = "/" if direct else "/?auto=" + source
            return self.send(302, location="https://" + self.authority() + suffix)
        if path == "/status":
            return self.request_control(b"status")
        if path not in ("/", "/rescue.css", "/rescue.js"):
            return self.send(404)
        filename = "index.html" if path == "/" else path[1:]
        mime = {"/": "text/html", "/rescue.js": "text/javascript", "/rescue.css": "text/css"}[path]
        self.send(200, (ASSETS / filename).read_bytes(), mime + "; charset=utf-8")

    do_HEAD = do_GET

    def do_POST(self):
        if (not self.canonical() or self.path != "/action" or self.headers.get("Origin") !=
                "https://" + self.authority() or self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding")):
            return self.send(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send(400)
        if not 0 < size <= 1024:
            return self.send(413)
        raw = self.rfile.read(size)
        if len(raw) != size or raw == b"status":
            return self.send(400)
        self.request_control(raw)


class GroupServer(socketserver.ThreadingTCPServer):
    """Only the agent proxy connects here, after mutual TLS and the group ACL."""
    daemon_threads = True
    address_family = getattr(socket, "AF_UNIX", socket.AF_UNSPEC)

    def __init__(self, control):
        self.control = control
        GROUP_SOCKET.unlink(missing_ok=True)
        super().__init__(str(GROUP_SOCKET), Handler)
        # Debian's nginx-light workers in the group container use nogroup.
        os.chown(GROUP_SOCKET, -1, 65534)
        GROUP_SOCKET.chmod(0o660)

    def verify_request(self, request, client_address):
        request.settimeout(8)
        return SLOTS.acquire(False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            SLOTS.release()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 24

    def __init__(self, dev, ip, cidr, control, tls):
        self.network = ipaddress.IPv4Network(cidr)
        self.control, self.tls = control, tls
        super().__init__((ip, PORT), Handler, bind_and_activate=False)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, dev.encode() + b"\0")
        self.server_bind()

    def verify_request(self, request, client_address):
        return ipaddress.IPv4Address(client_address[0]) in self.network and SLOTS.acquire(False)

    def process_request_thread(self, request, client_address):
        try:
            if not isinstance(request, socket.socket):
                return
            request.settimeout(5)
            if request.recv(1, socket.MSG_PEEK) == b"\x16":
                request = self.tls.wrap_socket(request, server_side=True)
            self.finish_request(request, client_address)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)
            SLOTS.release()


def main():
    import pwd
    user = pwd.getpwnam("pitun-rescue")
    control = socket.socket(fileno=int(sys.argv[1]))
    control.settimeout(15)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(STATE / "tls.crt", STATE / "tls.key")
    servers = [Server(dev, ip, cidr, control, tls) for dev, ip, cidr in json.loads(sys.argv[2])]
    group = None
    if GROUP_SOCKET.parent.is_dir():
        try:
            group = GroupServer(control)
        except OSError:
            print("Group recovery proxy unavailable", file=sys.stderr)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    if os.getuid() == 0:
        raise SystemExit("refusing privileged HTTP")
    with selectors.DefaultSelector() as selector:
        if group is not None:
            selector.register(group, selectors.EVENT_READ, group)
        for server in servers:
            server.server_activate()
            selector.register(server, selectors.EVENT_READ, server)
        control.send(b"ready")
        while True:
            for ready, _ in selector.select():
                ready.data.handle_request()


if __name__ == "__main__":
    main()
