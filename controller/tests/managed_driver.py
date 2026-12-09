"""Runs inside the isolated managed-group test network."""
import asyncio
import json
from pathlib import Path
import ssl
import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from app.fleet_agent.identity import DeviceIdentity
from app.fleet_agent.registration import register

ORIGIN = "https://group.example.test:9443"


def client(box):
    directory = Path(box)
    context = ssl.create_default_context(cafile=str(directory / "group.crt"))
    identity = DeviceIdentity.load(directory)
    pem = Path("client.pem")
    pem.write_bytes(json.loads((directory / "registration.json").read_text())["certificate"].encode()
                    + identity.tls.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    context.load_cert_chain(pem)
    return httpx.AsyncClient(base_url=ORIGIN, verify=context, trust_env=False, timeout=8)


async def enroll_boxes():
    setup = json.loads(Path("initial.json").read_text())
    for name in ("office", "lab"):
        directory = Path(name)
        ca = directory / "group.crt"
        ca.write_text(setup["ca"])
        if name == "office":
            doc = setup["enrollment"]
        else:
            async with client("office") as api:
                invitation = {"device_id": name, "role": "user"}
                res = await api.post("/fleet/members/invitations", json=invitation)
                res.raise_for_status()
                doc = res.json()
                assert doc["wg_address"] == "10.77.0.3/32"
                assert (await api.post("/fleet/members/invitations", json=invitation)).status_code == 409
                assert doc["controller_ca"] == setup["ca"]
        async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(ca)), trust_env=False) as api:
            await register(directory, ORIGIN, name, doc["enrollment_id"], doc["enrollment_token"], api)
        async with client(name) as api:
            res = await api.get("/agent/profile")
            res.raise_for_status()
            (directory / "profile.json").write_text(json.dumps(res.json()))
    async with client("lab") as api:
        assert (await api.get("/fleet/browsers")).status_code == 403
        view = (await api.get("/fleet/members/overview")).raise_for_status().json()
        assert view["role"] == "user" and [row["device_id"] for row in view["members"]] == ["lab"]
        assert "pending" not in view
    key = ec.generate_private_key(ec.SECP256R1())
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, hashes.SHA256())
    async with client("office") as api:
        res = await api.post("/fleet/browsers", json={"label":"Laptop","devices":["office"],"csr":csr.public_bytes(ser.Encoding.PEM).decode()})
        res.raise_for_status()
        row = res.json()
        Path("browser.json").write_text(json.dumps(row))
        Path("browser.pem").write_bytes(row["certificate"].encode() + key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))


async def panel(box, path="/"):
    ctx = ssl.create_default_context(cafile=f"{box}/panel/ca.crt")
    ctx.load_cert_chain("browser.pem")
    name = box + ".panels.example.test"
    reader, writer = await asyncio.wait_for(asyncio.open_connection("group.example.test", 19443, ssl=ctx, server_hostname=name), 30)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: {name}\r\nConnection: close\r\n\r\n".encode())
    await writer.drain()
    return reader, writer


async def check_access(wg):
    async with client("office") as api:
        for _ in range(15):
            if (await api.get("/agent/transport")).json().get("wg") is wg:
                break
            await asyncio.sleep(.5)
        else:
            raise AssertionError("Unexpected transport")
        # Wait for the agent's own hysteresis and WSS standby connection,
        # without sending extra transport probes to manufacture the status.
        for _ in range(50):
            view = (await api.get("/fleet/members/overview")).raise_for_status().json()
            states = {row["device_id"]: row["transport"] for row in view["members"]}
            if states == dict.fromkeys(("office", "lab"), "wireguard" if wg else "wss"):
                break
            await asyncio.sleep(.5)
        else:
            raise AssertionError(f"Incorrect group transport indicators: {states}")
    reader, writer = await panel("office")
    try:
        reply = await asyncio.wait_for(reader.read(), 10)
        assert reply.startswith(b"HTTP/1.1 200") and b"office" in reply.partition(b"\r\n\r\n")[2], reply[:400]
    finally:
        writer.close()
    reader, writer = await panel("lab")
    try:
        assert not await asyncio.wait_for(reader.read(), 6)
    finally:
        writer.close()


async def check_revocation():
    reader, writer = await panel("office", "/stream")
    try:
        await asyncio.wait_for(reader.readuntil(b"office"), 5)
        row = json.loads(Path("browser.json").read_text())
        async with client("office") as api:
            res = await api.put("/fleet/browsers/" + row["id"], json={"devices":["lab"],"revision":row["revision"]})
            res.raise_for_status()
        assert (await asyncio.wait_for(reader.read(), 7)).strip() in (b"", b"0")
        other, conn = await panel("lab")
        try:
            reply = await asyncio.wait_for(other.read(), 10)
            assert reply.startswith(b"HTTP/1.1 200") and b"lab" in reply.partition(b"\r\n\r\n")[2], reply[:400]
        finally:
            conn.close()
    finally:
        writer.close()
