import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .identity import DeviceIdentity


async def register(directory: Path, origin: str, device_id: str, invitation_id: str,
                   token: str, client: httpx.AsyncClient) -> None:
    target = urlsplit(origin)
    if target.scheme != "https" or not target.hostname or target.username or target.password or (
            target.query or target.fragment or target.path not in ("", "/")):
        raise ValueError("Invalid controller origin")
    path = directory / "registration.json"
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing["controller"] != origin.rstrip("/") or existing["device_id"] != device_id:
            raise ValueError("Installation already enrolled")
        identity = DeviceIdentity.load(directory)
    else:
        identity = DeviceIdentity.load_or_create(directory)
    request = identity.enrollment_request(device_id)
    response = await client.post(origin.rstrip("/") + "/agent/enroll", json={
        **request, "enrollment_id": invitation_id, "enrollment_token": token,
    })
    response.raise_for_status()
    pem = response.json()["certificate"]
    save_certificate(directory, origin, device_id, identity, pem)


def save_certificate(directory, origin, device_id, identity, pem):
    path = directory / "registration.json"
    certificate = x509.load_pem_x509_certificate(pem.encode())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, device_id)])
    try:
        client_usage = certificate.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        is_ca = certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound:
        raise ValueError("Invalid device certificate") from None
    if (certificate.subject != subject or certificate.public_key() != identity.tls.public_key() or is_ca
            or not certificate.not_valid_before_utc <= datetime.now(timezone.utc) < certificate.not_valid_after_utc
            or ExtendedKeyUsageOID.CLIENT_AUTH not in client_usage):
        raise ValueError("Invalid device certificate")
    record = {"controller": origin.rstrip("/"), "device_id": device_id, "certificate": pem}
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with temporary.open("w", encoding="utf-8") as output:
            json.dump(record, output)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if json.loads(path.read_text(encoding="utf-8")) != record:
                raise ValueError("Installation already enrolled")
    finally:
        temporary.unlink(missing_ok=True)
