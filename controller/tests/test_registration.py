import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlmodel import Session, create_engine

from backend.app.fleet_agent.registration import register
from controller.app.invitations import Enrollment, issue
from controller.app.main import app
from controller.app.registration import RegisteredDevice, get_issuer, get_session


def test_agent_enrollment_retry_conflict_and_revocation(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'controller.db'}")
    Enrollment.metadata.create_all(engine, tables=[Enrollment.__table__, RegisteredDevice.__table__])
    now = datetime.now(timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test Fleet CA")])
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(1).not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True).sign(key, hashes.SHA256()))
    with Session(engine) as session:
        row, token = issue(session, device_id="office", role="user", wg_address="10.77.0.2/32",
                           actor="admin", expires_at=now + timedelta(minutes=5), now=now)
        invitation_id = row.id
        session.commit()

    def sessions():
        with Session(engine) as db:
            yield db

    async def scenario():
        origin = "https://fleet.example.test"
        box = tmp_path / "box"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
            async def join(directory):
                await register(directory, origin, "office", invitation_id, token, client)
            await join(box)
            first = (box / "registration.json").read_text()
            cert = x509.load_pem_x509_certificate(json.loads(first)["certificate"].encode())
            cert.verify_directly_issued_by(ca)
            assert token not in first
            await join(box)
            assert first == (box / "registration.json").read_text()
            with pytest.raises(httpx.HTTPStatusError) as conflict:
                await join(tmp_path / "other")
            assert conflict.value.response.status_code == 409
            with Session(engine) as db:
                device = db.get(RegisteredDevice, "office")
                assert device.wg_address == "10.77.0.2/32"
                device.revoked = True
                db.commit()
            with pytest.raises(httpx.HTTPStatusError):
                await join(box)

    app.dependency_overrides.update({get_issuer: lambda: (ca, key), get_session: sessions})
    try:
        asyncio.run(scenario())
    finally:
        app.dependency_overrides.pop(get_session)
        app.dependency_overrides.pop(get_issuer)
        engine.dispose()
