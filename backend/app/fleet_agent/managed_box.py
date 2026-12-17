"""Install one isolated data-plane container for this membership."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import docker
import httpx

from .browsers import controller_connection
from .groups import membership
from . import local_dns
from .identity import DeviceIdentity
from app.fleet_common.wireguard import address, key

LOCK = asyncio.Lock()


def panel_credentials(directory, name):
    """The panel authority and leaf never leave this box."""
    dest = directory / "panel"
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name[:64])])
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PiTun " + name[:48])])
    def builder(subject_name, pub):
        return (x509.CertificateBuilder().subject_name(subject_name).issuer_name(ca_name)
                .public_key(pub).serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5)))
    def issue(ca, leaf):
        return (builder(subject, leaf.public_key()).not_valid_after(now + timedelta(days=365))
                .add_extension(x509.BasicConstraints(False, None), True)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False).sign(ca, hashes.SHA256()))
    if dest.exists():
        cert = x509.load_pem_x509_certificate((dest / "server.crt").read_bytes())
        if name not in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName):
            raise ValueError("Panel name changed")
        if cert.not_valid_after_utc < now + timedelta(days=30):
            ca = ser.load_pem_private_key((dest / "ca.key").read_bytes(), None)
            leaf = ser.load_pem_private_key((dest / "server.key").read_bytes(), None)
            fresh = dest / "server.crt.new"
            fresh.write_bytes(issue(ca, leaf).public_bytes(ser.Encoding.PEM))
            fresh.replace(dest / "server.crt")
        return
    ca = ec.generate_private_key(ec.SECP256R1())
    leaf = ec.generate_private_key(ec.SECP256R1())
    root = (builder(ca_name, ca.public_key()).not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(True, 0), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca.public_key()), False)
            .add_extension(x509.NameConstraints([x509.DNSName(name)], None), True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
            .sign(ca, hashes.SHA256()))
    cert = issue(ca, leaf)
    tmp = Path(tempfile.mkdtemp(dir=directory))
    try:
        (tmp / "ca.key").write_bytes(ca.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
        (tmp / "ca.crt").write_bytes(root.public_bytes(ser.Encoding.PEM))
        (tmp / "server.crt").write_bytes(cert.public_bytes(ser.Encoding.PEM))
        (tmp / "server.key").write_bytes(leaf.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
        tmp.rename(dest)
    finally:
        if tmp.exists():
            for child in tmp.iterdir():
                child.unlink()
            tmp.rmdir()


def install(directory, origin, profile):
    import re
    device = json.loads((directory / "registration.json").read_text())["device_id"]
    name = profile["panel_name"]
    if (profile["device_id"] != device or not name.startswith(device + ".") or len(name) > 253
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in name.split("."))):
        raise ValueError("Invalid box profile")
    for field in ("address", "hub"):
        address(profile[field] + "/32")
    key(profile["hub_key"])
    for field in ("wg_port", "panel_port"):
        if not 1024 <= profile[field] <= 65535:
            raise ValueError("Invalid port")
    panel_credentials(directory, name)
    tmp = directory / "profile.new"
    tmp.write_text(json.dumps(profile))
    os.replace(tmp, directory / "profile.json")
    suffix = hashlib.sha256(origin.encode()).hexdigest()[:16]
    container_name = "pitun-group-box-" + suffix
    with closing(docker.from_env()) as client:
        parent = client.containers.get("pitun-backend")
        mounts = {m["Destination"]: m["Source"] for m in parent.attrs["Mounts"]}
        network = next(iter(client.containers.get("pitun-nginx").attrs["NetworkSettings"]["Networks"]))
        host_dir = Path(mounts["/app/data"]) / directory.relative_to("data")
        try:
            existing = client.containers.get(container_name)
        except docker.errors.NotFound:
            existing = None
        def wait_ready(container):
            for _ in range(25):
                try:
                    if container.exec_run(["test", "-e", "/dev/shm/panel-ready"]).exit_code == 0:
                        return
                except docker.errors.APIError:
                    pass
                time.sleep(1)
            raise RuntimeError("The group panel endpoint did not become ready")
        if existing:
            if existing.labels.get("pitun.group") != origin:
                raise ValueError("Container belongs to another group")
        version = parent.image.id.split(":")[-1][:16]
        image = "pitun-group-box:" + version
        try:
            client.images.get(image)
        except docker.errors.ImageNotFound:
            parent.image.tag("pitun-group-base", version)
            recipe = (f"FROM pitun-group-base:{version}\nRUN apt-get update && apt-get install -y --no-install-recommends "
                      "wireguard-tools nginx-light && rm -rf /var/lib/apt/lists/*\n")
            client.images.build(fileobj=io.BytesIO(recipe.encode()), tag=image, rm=True)
        if existing:
            # Atomic profile and certificate replacements require fresh file bind mounts.
            existing.remove(force=True)
        worker = client.containers.run(image, name=container_name, detach=True, restart_policy={"Name": "unless-stopped"},
                              entrypoint=["python", "-m", "app.fleet_agent.box_service"], working_dir="/app",
                              network=network, cap_add=["NET_ADMIN"], labels={"pitun.group": origin},
                              sysctls={"net.ipv4.ip_forward": "0"}, volumes={
                                  mounts["/app/app"]: {"bind": "/app/app", "mode": "ro"},
                                  "/etc/pitun/rescue-web": {"bind": "/run/pitun-rescue", "mode": "ro"},
                                  **{str(host_dir / filename): {"bind": "/membership/" + filename, "mode": "ro"}
                                     for filename in ("identity.json", "registration.json", "profile.json", "group.crt",
                                                      "panel/server.crt", "panel/server.key")}})
        wait_ready(worker)


async def connect_box(origin, background_tasks=None, expected_zone=None):
    origin, directory = membership(origin)
    _, context = await asyncio.to_thread(controller_connection, origin)
    async with httpx.AsyncClient(verify=context, trust_env=False, timeout=15) as client:
        response = await client.get(origin + "/agent/profile")
        response.raise_for_status()
    async with LOCK:
        profile = response.json()
        zone = profile["panel_name"].partition(".")[2]
        if expected_zone is not None and zone != expected_zone:
            raise local_dns.ZoneConflict("Panel DNS zone differs from the accepted configuration")
        await local_dns.preflight(origin, zone)
        addresses = await local_dns.relay_addresses(origin)
        await asyncio.to_thread(install, directory, origin, profile)
        await local_dns.configure(origin, zone, addresses, background_tasks)
