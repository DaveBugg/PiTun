"""Single-use invitations. The calling admin API owns authorization and commit."""

import base64
import ipaddress
import os
import re
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from pathlib import Path
from typing import Literal
from uuid import uuid4

from sqlalchemy import update
from sqlmodel import Field, Session, col
from .storage import ControllerModel


class Enrollment(ControllerModel, table=True):
    id: str = Field(primary_key=True)
    device_id: str = Field(index=True)
    role: str
    wg_address: str | None = None
    token_hash: str
    expires_at: int
    created_by: str
    used_at: int | None = None
    revoked_at: int | None = None


def issue(session: Session, *, device_id: str, role: Literal["admin", "user"],
          actor: str, expires_at: datetime, now: datetime, wg_address: str | None = None) -> tuple[Enrollment, str]:
    if role not in ("admin", "user") or expires_at <= now:
        raise ValueError("Invalid invitation")
    token = secrets.token_urlsafe(32)
    row = Enrollment(id=uuid4().hex, device_id=device_id, role=role, created_by=actor, wg_address=wg_address,
                     expires_at=int(expires_at.timestamp()),
                     token_hash=hashlib.sha256(token.encode()).hexdigest())
    session.add(row)
    session.flush()
    return row, token


def consume(session: Session, invitation_id: str, token: str, now: datetime) -> Enrollment:
    timestamp = int(now.timestamp())
    claim = update(Enrollment).where(
        col(Enrollment.id) == invitation_id,
        col(Enrollment.token_hash) == hashlib.sha256(token.encode()).hexdigest(),
        col(Enrollment.used_at).is_(None), col(Enrollment.revoked_at).is_(None),
        col(Enrollment.expires_at) > timestamp,
    ).values(used_at=timestamp).returning(col(Enrollment.id))
    if session.execute(claim).scalar_one_or_none() is None:
        raise ValueError("Invalid or expired invitation")
    return session.get_one(Enrollment, invitation_id)


def invitation_document(session, device_id, wg_address, role, actor):
    origin = urlsplit(os.environ["FLEET_CONTROLLER_ORIGIN"])
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password or
            origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("Expected an HTTPS controller origin")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", device_id) or ipaddress.IPv4Interface(wg_address).network.prefixlen != 32:
        raise ValueError("Expected a device ID and IPv4 /32 address")
    signing_key = os.environ["FLEET_POLICY_PUBLIC_KEY"]
    if len(base64.b64decode(signing_key, validate=True)) != 32:
        raise ValueError("Expected a base64 Ed25519 public key")
    now = datetime.now(timezone.utc)
    expiry = now + timedelta(minutes=10)
    row, token = issue(session, device_id=device_id, wg_address=str(wg_address),
                       role=role, actor=actor, expires_at=expiry, now=now)
    return dict(**({"controller_ca": Path(os.environ["FLEET_CA_CERT"]).read_text(), "panel_zone": os.environ["FLEET_ZONE"]}
                   if os.getenv("FLEET_ZONE") else {}), format=1, controller_urls=["wss://" + origin.netloc + "/agent/connect"],
                controller_public_key=signing_key, enrollment_id=row.id, enrollment_token=token,
                suggested_name=device_id, device_id=device_id, role=row.role,
                wg_address=row.wg_address, expires_at=expiry.isoformat())
