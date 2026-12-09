"""Box-local TLS endpoint shared by the WG listener and outbound WSS worker."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import serialization as ser
from app.fleet_common.streams import pipe, tcp_io, until_first
from .identity import DeviceIdentity
from .transport import manage, standby

ROOT = Path("/membership")


async def protected_stream(reader, writer, allowed, open_panel):
    try:
        if not await allowed():
            return
        incoming, outgoing = await open_panel()
        async def watch():
            while True:
                await asyncio.sleep(1)
                if not await allowed():
                    return
        try:
            read, write = tcp_io(reader, writer)
            upstream, send = tcp_io(incoming, outgoing)
            await until_first(pipe(read, send), pipe(upstream, write), watch())
        finally:
            outgoing.close()
    except (OSError, httpx.HTTPError):
        pass
    finally:
        writer.close()


async def serve():
    record = json.loads((ROOT / "registration.json").read_text())
    profile = json.loads((ROOT / "profile.json").read_text())
    identity = DeviceIdentity.load(ROOT)
    origin = record["controller"]
    def cmd(*args, data=None):
        subprocess.run(args, input=data, check=True, stdout=subprocess.DEVNULL)
    if subprocess.run(["ip", "link", "show", "wg-fleet"], capture_output=True).returncode:
        cmd("ip", "link", "add", "wg-fleet", "type", "wireguard")
    # Apply the ingress guard before bringing up any peer.
    if subprocess.run(["nft", "list", "table", "inet", "group_box"], capture_output=True).returncode:
        cmd("nft", "-f", "-", data=(f'table inet group_box {{ chain ingress {{ type filter hook prerouting priority -175; '
            f'policy accept; iifname "wg-fleet" ip saddr {profile["hub"]} ip daddr {profile["address"]} tcp dport 8443 accept; '
            'iifname "wg-fleet" drop; }; }\n').encode())
    cmd("wg", "set", "wg-fleet", "private-key", "/dev/stdin", "peer", profile["hub_key"], "allowed-ips",
        profile["hub"] + "/32", "endpoint", f'{urlsplit(origin).hostname}:{profile["wg_port"]}', "persistent-keepalive", "25",
        data=base64.b64encode(identity.wg.private_bytes_raw()) + b"\n")
    cmd("ip", "address", "replace", profile["address"] + "/32", "dev", "wg-fleet")
    cmd("ip", "link", "set", "wg-fleet", "up")
    cmd("ip", "route", "replace", profile["hub"] + "/32", "dev", "wg-fleet")
    cmd("nginx", "-c", str(Path(__file__).with_name("box_nginx.conf")))
    client_tls = ssl.create_default_context(cafile=str(ROOT / "group.crt"))
    with tempfile.NamedTemporaryFile(dir="/dev/shm") as file:
        file.write(record["certificate"].encode() + identity.tls.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
        file.flush()
        client_tls.load_cert_chain(file.name)
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(ROOT / "panel/server.crt", ROOT / "panel/server.key")
    server_tls.verify_mode = ssl.CERT_REQUIRED
    server_tls.load_verify_locations(cafile=str(ROOT / "group.crt"))
    async with httpx.AsyncClient(verify=client_tls, trust_env=False, timeout=4) as client:
        async def accept(reader, writer):
            der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            fingerprint = hashlib.sha256(der).hexdigest()
            async def allowed():
                response = await client.get(origin + "/agent/browser/" + fingerprint)
                return response.status_code == 200 and response.json().get("allowed") is True
            await protected_stream(reader, writer, allowed, lambda: asyncio.open_connection("127.0.0.1", 8080))
        async def probe():
            try:
                response = await client.get(origin + "/agent/transport")
                return response.status_code == 200 and response.json()["wg"] is True
            except (ValueError, KeyError, httpx.HTTPError):
                return False
        async with await asyncio.start_server(accept, ["127.0.0.1", profile["address"]], 8443, ssl=server_tls):
            Path("/dev/shm/panel-ready").touch()
            await manage(probe, lambda: standby("wss" + origin[5:] + "/agent/connect", client_tls,
                         panel=lambda: asyncio.open_connection("127.0.0.1", 8443)))


if __name__ == "__main__":
    asyncio.run(serve())
