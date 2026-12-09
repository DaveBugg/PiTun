"""Exercise the shipped nginx snippets and the private access socket over real TLS."""
import os
import asyncio
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
import tempfile
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization.pkcs12 import load_key_and_certificates
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlmodel import Session, create_engine

from controller.app.browser_access import BrowserCertificate, app
from controller.app.registration import RegisteredDevice, get_issuer, get_session, issue_client_certificate


@pytest.mark.skipif(os.name != "posix" or not shutil.which("nginx"), reason="requires nginx and Unix sockets")
def test_nginx_certificate_and_live_box_permissions(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root.parent / "backend"))
    from fastapi import FastAPI, WebSocket
    from fastapi.responses import PlainTextResponse
    from websockets.sync.client import connect
    from websockets.exceptions import ConnectionClosed
    from controller.app import transport, browser_access
    from app.fleet_agent import transport as agent
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.fleet_agent.browsers import router as gateway
    from app.fleet_agent.identity import DeviceIdentity
    monkeypatch.chdir(tmp_path)
    identity = DeviceIdentity.load_or_create(Path("data/fleet"))
    pem = serialization.Encoding.PEM
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
    builder = (x509.CertificateBuilder().issuer_name(ca_name).not_valid_before(now - timedelta(minutes=1))
               .not_valid_after(now + timedelta(days=2)))
    ca = (builder.subject_name(ca_name).public_key(ca_key.public_key()).serial_number(1)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), True).sign(ca_key, hashes.SHA256()))
    ca_path = tmp_path / "ca.pem"
    ca_path.write_bytes(ca.public_bytes(pem))

    def save_pair(name, cert, key):
        cert_path = tmp_path / (name + ".crt")
        key_path = tmp_path / (name + ".key")
        cert_path.write_text(cert)
        key_path.write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        return cert_path, key_path

    server_key = ec.generate_private_key(ec.SECP256R1())
    server_cert = (builder.subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
                   .public_key(server_key.public_key()).serial_number(2)
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
                   .sign(ca_key, hashes.SHA256()))
    crt, key = save_pair("server", server_cert.public_bytes(pem).decode(), server_key)
    # FLEET_TEST_DATABASE_URL must point to a fresh, disposable controller database.
    engine = create_engine(os.environ.get("FLEET_TEST_DATABASE_URL", f"sqlite:///{tmp_path}/tls.db"))
    BrowserCertificate.metadata.create_all(engine, tables=[RegisteredDevice.__table__, BrowserCertificate.__table__])
    issuer = ca, ca_key
    with Session(engine) as db:
        for box in ("admin", "office"):
            box_key = identity.tls if box == "admin" else ec.generate_private_key(ec.SECP256R1())
            box_cert = issue_client_certificate(issuer, box, box_key.public_key(), now)
            db.add(RegisteredDevice(device_id=box, role="admin" if box == "admin" else "user",
                                    certificate=box_cert, invitation_id=box, signing_public_key=box,
                                    wg_address="10.77.0.2/32" if box == "office" else "10.77.0.10/32",
                                    wg_public_key=box, tls_fingerprint=box))
            if box == "admin":
                admin_pair = save_pair("admin", box_cert, box_key)
            else:
                office_pair = save_pair("office", box_cert, box_key)
        db.commit()

    def sessions():
        with Session(engine) as db:
            yield db

    uds = tmp_path / "access.sock"
    def snippet(name):
        return ((root / "nginx" / name).read_text().replace("/etc/pitun-group/device-ca.crt", str(ca_path))
                .replace("/run/pitun-group/access.sock", str(uds)))

    def port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]
    management_port, panel_port = port(), port()
    common = f"ssl_certificate {crt}; ssl_certificate_key {key};"
    panel_app = FastAPI()
    upstream_port = port()
    @panel_app.get("/panel.txt", response_class=PlainTextResponse)
    def page():
        return "office panel"

    @panel_app.websocket("/live")
    async def live(ws: WebSocket):
        await ws.accept()
        async for message in ws.iter_text():
            await ws.send_text(message)

    healthy = True
    async def local_panel():
        return await asyncio.open_connection("127.0.0.1", upstream_port)

    async def wg(address):
        assert address == "10.77.0.2/32"
        if not healthy:
            raise OSError("test link down")
        return await local_panel()

    monkeypatch.setattr(transport, "wg_panel", wg)
    monkeypatch.setattr(browser_access, "wg_panel", wg)
    monkeypatch.setattr(agent, "open_local_panel", local_panel)
    conf = tmp_path / "nginx.conf"
    worker = "user root;" if os.getuid() == 0 else ""
    conf.write_text(f"""
{worker}
pid {tmp_path}/nginx.pid;
error_log stderr warn;
events {{}}
http {{
  {snippet('browser-http.conf')}
  access_log off;
  client_body_temp_path {tmp_path}/body;
  proxy_temp_path {tmp_path}/proxy;
  fastcgi_temp_path {tmp_path}/fastcgi;
  uwsgi_temp_path {tmp_path}/uwsgi;
  scgi_temp_path {tmp_path}/scgi;
  server {{ listen 127.0.0.1:{management_port} ssl; {common}
    {snippet('browser-management.conf')}
  }}
  server {{ listen 127.0.0.1:{panel_port} ssl; {common}
    {snippet('browser-panel.conf.example')}
  }}
}}
""")
    with ExitStack() as stack:
        monkeypatch.setenv("FLEET_SOCKET_DIR", stack.enter_context(tempfile.TemporaryDirectory()))
        stack.callback(engine.dispose)
        app.dependency_overrides.update({get_session: sessions, get_issuer: lambda: issuer})
        stack.callback(app.dependency_overrides.clear)
        server = uvicorn.Server(uvicorn.Config(app, uds=str(uds), log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(setattr, server, "should_exit", True)
        upstream = uvicorn.Server(uvicorn.Config(panel_app, host="127.0.0.1", port=upstream_port, log_level="error"))
        backend_thread = threading.Thread(target=upstream.run, daemon=True)
        backend_thread.start()
        stack.callback(backend_thread.join, 5)
        stack.callback(setattr, upstream, "should_exit", True)
        subprocess.run(["nginx", "-t", "-p", str(tmp_path), "-c", str(conf)], check=True)
        nginx = subprocess.Popen(["nginx", "-p", str(tmp_path), "-c", str(conf), "-g", "daemon off;"])
        stack.callback(nginx.wait, 5)
        stack.callback(nginx.terminate)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", management_port), .1):
                    if server.started and upstream.started:
                        break
            except OSError:
                pass
            time.sleep(.05)

        def client(pair=None):
            context = ssl.create_default_context(cafile=str(ca_path))
            if pair:
                context.load_cert_chain(*pair)
            return stack.enter_context(httpx.Client(verify=context, trust_env=False))
        admin = client(admin_pair)
        url = f"https://localhost:{management_port}/fleet/browsers"
        origin = f"https://localhost:{management_port}"
        monkeypatch.setattr(settings, "fleet_controller_origin", origin)
        monkeypatch.setenv("SSL_CERT_FILE", str(ca_path))
        Path("data/fleet/registration.json").write_text(json.dumps({
            "controller": origin, "device_id": "admin", "certificate": admin_pair[0].read_text()}))
        local_app = FastAPI()
        local_app.state.fleet_enabled = True
        local_app.include_router(gateway, prefix="/api/fleet")
        local = stack.enter_context(TestClient(local_app))
        local_url = "/api/fleet/browsers"
        panel = f"https://localhost:{panel_port}/panel.txt"
        assert client().get(url, headers={"X-Fleet-Verified-Cert": "untrusted"}).status_code == 403
        assert admin.get(url).status_code == 200
        laptop = ec.generate_private_key(ec.SECP256R1())
        csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(laptop, hashes.SHA256())
        issued = local.post(local_url, json={"label": "Laptop", "csr": csr.public_bytes(pem).decode(), "devices": ["office"]})
        assert issued.status_code == 201
        row = issued.json()
        pair = save_pair("browser", row["certificate"], laptop)
        bundle = tmp_path / "browser.p12"
        subprocess.run(["openssl", "pkcs12", "-export", "-inkey", str(pair[1]), "-in", str(pair[0]),
                        "-out", str(bundle), "-passout", "stdin"], input=b"fixture-password\n", check=True)
        imported_key, imported_cert, _ = load_key_and_certificates(bundle.read_bytes(), b"fixture-password")
        assert imported_cert.public_key() == imported_key.public_key() == laptop.public_key()
        browser = client(save_pair("imported", imported_cert.public_bytes(pem).decode(), imported_key))
        assert browser.get(url).status_code == 403
        assert browser.get(panel).text == "office panel"
        def context_for(files):
            context = ssl.create_default_context(cafile=str(ca_path))
            context.load_cert_chain(*files)
            return context

        def stream(files=pair):
            return connect(f"wss://localhost:{panel_port}/live", ssl=context_for(files), proxy=None, close_timeout=1)

        other_key = ec.generate_private_key(ec.SECP256R1())
        other_csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(other_key, hashes.SHA256())
        other = local.post(local_url, json={"label": "Second laptop", "csr": other_csr.public_bytes(pem).decode(),
                                           "devices": ["office"]})
        assert other.status_code == 201
        other_pair = save_pair("second", other.json()["certificate"], other_key)
        with stream(other_pair) as unaffected, stream() as ws:
            ws.send("primary")
            assert ws.recv(timeout=2) == "primary"
            assert local.put(local_url + "/" + row["id"], json={"devices": [], "revision": 1}).status_code == 200
            with pytest.raises(ConnectionClosed):
                ws.recv(timeout=4)
            unaffected.send("other browser still authorized")
            assert unaffected.recv(timeout=2) == "other browser still authorized"
        assert browser.get(panel).status_code == 403
        assert admin.put(url + "/" + row["id"], json={"devices": ["office"], "revision": 2}).status_code == 200
        office = client(office_pair)
        state_url = origin + "/agent/transport"
        assert office.get(state_url).json() == {"wg": True}
        assert browser.get(state_url).status_code == 403
        with asyncio.Runner() as runner:
            async def through_backup():
                nonlocal healthy
                async def probe():
                    response = await asyncio.to_thread(office.get, state_url)
                    return response.json()["wg"]

                async def standby():
                    await agent.standby(f"wss://localhost:{management_port}/agent/connect", context_for(office_pair))

                task = asyncio.create_task(agent.manage(probe, standby, interval=.1))
                def check():
                    nonlocal healthy
                    with stream() as ws:
                        ws.send("before primary failure")
                        assert ws.recv(timeout=2) == "before primary failure"
                        healthy = False
                        with pytest.raises(ConnectionClosed):
                            ws.recv(timeout=4)
                    assert browser.get(panel).text == "office panel"
                    with stream() as ws:
                        ws.send("before recovery")
                        assert ws.recv(timeout=2) == "before recovery"
                        healthy = True
                        with pytest.raises(ConnectionClosed):
                            ws.recv(timeout=4)
                    assert browser.get(panel).text == "office panel"
                    # Previously enrolled boxes can have no overlay assignment yet.
                    with Session(engine) as db:
                        db.get(RegisteredDevice, "office").wg_address = None
                        db.commit()
                    with stream() as ws:
                        ws.send("backup")
                        assert ws.recv(timeout=2) == "backup"
                        assert local.delete(local_url + "/" + row["id"]).status_code == 204
                        with pytest.raises(ConnectionClosed):
                            ws.recv(timeout=4)
                try:
                    await asyncio.to_thread(check)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            runner.run(through_backup())
        assert browser.get(panel).status_code == 403
