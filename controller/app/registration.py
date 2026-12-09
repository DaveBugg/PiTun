import base64
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy.exc import IntegrityError
from sqlmodel import Field, Session, create_engine, select

from .invitations import Enrollment, consume
from .storage import ControllerModel

router = APIRouter()


class RegisteredDevice(ControllerModel, table=True):
    device_id: str = Field(primary_key=True)
    invitation_id: str = Field(unique=True)
    role: str
    wg_address: str | None = Field(default=None, unique=True)
    revoked: bool = False
    wg_public_key: str = Field(unique=True)
    signing_public_key: str = Field(unique=True)
    tls_fingerprint: str = Field(unique=True)
    certificate: str


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_id: str
    enrollment_token: SecretStr
    device_id: str
    wg_public_key: str
    signing_public_key: str
    csr: str


@lru_cache
def database():
    return create_engine(os.environ["FLEET_DATABASE_URL"], hide_parameters=True)


def get_session():
    with Session(database()) as session:
        yield session


def get_issuer():
    cert = x509.load_pem_x509_certificate(Path(os.environ["FLEET_CA_CERT"]).read_bytes())
    key = serialization.load_pem_private_key(Path(os.environ["FLEET_CA_KEY"]).read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.public_key() != cert.public_key():
        raise RuntimeError("Invalid Fleet CA key pair")
    if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
        raise RuntimeError("Fleet issuer must be a CA")
    return cert, key


@router.post("/agent/enroll")
def enroll(body: Registration, session: Session = Depends(get_session), issuer=Depends(get_issuer)):
    now = datetime.now(timezone.utc)
    # Serialize retries for the same invitation on PostgreSQL.
    invitation = session.exec(select(Enrollment).where(Enrollment.id == body.enrollment_id)
                              .with_for_update()).first()
    token = body.enrollment_token.get_secret_value()
    if (not invitation or invitation.revoked_at is not None or invitation.expires_at <= now.timestamp()
            or invitation.device_id != body.device_id or not secrets.compare_digest(
                invitation.token_hash, hashlib.sha256(token.encode()).hexdigest())):
        raise HTTPException(403, "Invalid or expired invitation")
    try:
        for encoded in (body.wg_public_key, body.signing_public_key):
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) != 32 or base64.b64encode(raw).decode() != encoded or not any(raw):
                raise ValueError
        csr = x509.load_pem_x509_csr(body.csr.encode())
        pub = csr.public_key()
        if not isinstance(pub, ec.EllipticCurvePublicKey) or not isinstance(pub.curve, ec.SECP256R1):
            raise ValueError
        if not csr.is_signature_valid:
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(422, "Invalid device keys or certificate request") from None
    fingerprint = hashlib.sha256(pub.public_bytes(serialization.Encoding.DER,
                                 serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()
    device = session.get(RegisteredDevice, invitation.device_id)
    if device:
        if (device.revoked or device.invitation_id != invitation.id or device.tls_fingerprint != fingerprint
                or device.wg_public_key != body.wg_public_key or device.signing_public_key != body.signing_public_key):
            raise HTTPException(409, "Device registration conflict")
        return {"certificate": device.certificate}
    cert = issue_client_certificate(issuer, invitation.device_id, pub, now)
    try:
        consume(session, invitation.id, token, now)
        session.add(RegisteredDevice(device_id=invitation.device_id, invitation_id=invitation.id,
                                     role=invitation.role, wg_address=invitation.wg_address, wg_public_key=body.wg_public_key,
                                     signing_public_key=body.signing_public_key, tls_fingerprint=fingerprint,
                                     certificate=cert))
        session.commit()
    except (ValueError, IntegrityError):
        session.rollback()
        raise HTTPException(409, "Device registration conflict") from None
    return {"certificate": cert}


def issue_client_certificate(issuer, subject, public_key, now, *, valid_until=None):
    ca, key = issuer
    if not ca.not_valid_before_utc <= now < ca.not_valid_after_utc:
        raise HTTPException(503, "Fleet issuer unavailable")
    cert = (x509.CertificateBuilder().issuer_name(ca.subject)
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
            .public_key(public_key).serial_number(x509.random_serial_number()).not_valid_before(now)
            .not_valid_after(min(valid_until or now + timedelta(days=90), ca.not_valid_after_utc))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()
