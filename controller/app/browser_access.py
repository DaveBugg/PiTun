"""Private reverse-proxy service. Only the mTLS terminator may reach this socket."""
from calendar import monthrange
from datetime import datetime, timezone
from urllib.parse import unquote
from uuid import uuid4
from anyio import from_thread

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
import asyncio
import ipaddress
import os
import re
from contextlib import asynccontextmanager
from .transport import transports, wg_panel
from backend.app.fleet_common.streams import until_first
from backend.app.fleet_common.browser import BoxId, InviteMember, IssueBrowser, RoleChange, UpdateGrants
from sqlalchemy import JSON, Column
from sqlalchemy.exc import IntegrityError
from cryptography.hazmat.primitives import serialization
from sqlmodel import Field, Session, col, select
from .storage import ControllerModel
from .invitations import Enrollment, invitation_document

from .registration import RegisteredDevice, get_issuer, get_session, issue_client_certificate

@asynccontextmanager
async def lifespan(app):
    yield
    await transports.close()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


class BrowserCertificate(ControllerModel, table=True):
    id: str = Field(primary_key=True)
    label: str
    fingerprint: str = Field(unique=True)
    key_fingerprint: str = Field(unique=True)
    certificate: str
    devices: list[str] = Field(sa_column=Column(JSON, nullable=False))
    revoked: bool = False
    revision: int = 1


def peer(x_fleet_verified_cert: str = Header(default="")):
    try:
        cert = x509.load_pem_x509_certificate(unquote(x_fleet_verified_cert).encode())
    except ValueError:
        raise HTTPException(403, "Verified client certificate required") from None
    if not cert.not_valid_before_utc <= datetime.now(timezone.utc) < cert.not_valid_after_utc:
        raise HTTPException(403, "Certificate expired or not yet valid")
    return cert


def verified_box(cert=Depends(peer), db: Session = Depends(get_session)):
    names = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    box = db.get(RegisteredDevice, names[0].value) if len(names) == 1 else None
    if not box or box.revoked or cert != x509.load_pem_x509_certificate(box.certificate.encode()):
        raise HTTPException(403, "Active box required")
    return box


def admin(cert=Depends(peer), db: Session = Depends(get_session)):
    box = verified_box(cert, db)
    if box.role != "admin":
        raise HTTPException(403, "An active group administrator is required")
    return box.device_id


def allowed_devices(db, requested):
    ids = sorted(set(requested))
    if ids:
        found = db.exec(select(RegisteredDevice.device_id).where(
            col(RegisteredDevice.device_id).in_(ids), col(RegisteredDevice.revoked).is_(False))).all()
        if set(found) != set(ids):
            raise HTTPException(422, "Unknown or revoked device")
    return ids


def public(row):
    expires_at = x509.load_pem_x509_certificate(row.certificate.encode()).not_valid_after_utc
    return {"id": row.id, "label": row.label, "devices": row.devices, "revoked": row.revoked,
            "certificate": row.certificate, "revision": row.revision, "expires_at": expires_at}


@app.get("/fleet/members", dependencies=[Depends(admin)])
def members(db: Session = Depends(get_session)):
    rows = db.exec(select(RegisteredDevice).where(col(RegisteredDevice.revoked).is_(False))
                   .order_by(RegisteredDevice.device_id)).all()
    return [member_info(row) for row in rows]


def member_info(row):
    zone = os.getenv("FLEET_ZONE")
    result = {"device_id": row.device_id, "role": row.role}
    if zone:
        result["panel_url"] = f"https://{row.device_id}.{zone}:{int(os.environ['FLEET_PANEL_PORT'])}/"
        result["transport"] = transports.panel_transport(row.device_id)
    return result


@app.get("/fleet/members/overview")
def overview(box=Depends(verified_box), db: Session = Depends(get_session)):
    # Derive the scope from the verified certificate on every poll, including
    # after a role change. Never include invitation tokens or certificate data.
    result = {"device_id": box.device_id, "role": box.role, "members": [member_info(box)]}
    if box.role == "admin":
        result["members"] = members(db)
        pending = db.exec(select(Enrollment.device_id, Enrollment.expires_at).where(
            col(Enrollment.used_at).is_(None), col(Enrollment.revoked_at).is_(None),
            col(Enrollment.expires_at) > int(datetime.now(timezone.utc).timestamp()))
            .order_by(Enrollment.expires_at)).all()
        result["pending"] = [{"device_id": name, "expires_at": expires} for name, expires in pending]
        result["has_browsers"] = db.exec(select(BrowserCertificate.id).where(
            col(BrowserCertificate.revoked).is_(False)).limit(1)).first() is not None
    return result


@app.post("/fleet/members/invitations", status_code=201)
def invite_member(body: InviteMember, response: Response, actor=Depends(admin), db: Session = Depends(get_session)):
    address = body.wg_address
    if os.getenv("FLEET_ZONE"):
        from controller.managed.runtime import peer_address
        # Serialize address reservations across administrators until commit.
        boxes = db.exec(select(RegisteredDevice).order_by(RegisteredDevice.device_id).with_for_update()).all()
        pending = db.exec(select(Enrollment).where(col(Enrollment.used_at).is_(None),
            col(Enrollment.revoked_at).is_(None), Enrollment.expires_at > int(datetime.now(timezone.utc).timestamp()))).all()
        reserved = {row.wg_address for row in [*boxes, *pending]}
        if any(row.device_id == body.device_id for row in pending) or (address and address in reserved):
            raise HTTPException(409, "Device or address already reserved")
        if address is None:
            hub = ipaddress.IPv4Interface(os.environ["FLEET_HUB"] + "/24")
            address = next((f"{ip}/32" for ip in hub.network.hosts() if ip != hub.ip and f"{ip}/32" not in reserved), None)
            if address is None:
                raise HTTPException(409, "No available WireGuard addresses")
        try:
            peer_address(address)
            if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", body.device_id):
                raise ValueError
        except ValueError:
            raise HTTPException(422, "Use a DNS label and a box address in the group subnet") from None
    if address is None:
        raise HTTPException(422, "WireGuard address required")
    if db.get(RegisteredDevice, body.device_id) or db.exec(select(RegisteredDevice).where(
            RegisteredDevice.wg_address == address)).first():
        raise HTTPException(409, "Device or address already registered")
    try:
        document = invitation_document(db, body.device_id, address, body.role, actor)
    except ValueError:
        raise HTTPException(422, "Invalid address or controller configuration") from None
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return document


@app.put("/fleet/members/{device_id}")
def change_role(device_id: BoxId, body: RoleChange, cert=Depends(peer), db: Session = Depends(get_session)):
    admin(cert, db)
    # Lock in the same order across administrators, then authorize against current membership.
    rows = db.exec(select(RegisteredDevice).where(col(RegisteredDevice.revoked).is_(False))
                   .order_by(RegisteredDevice.device_id).with_for_update().execution_options(populate_existing=True)).all()
    admin(cert, db)
    target = next((row for row in rows if row.device_id == device_id), None)
    if target is None:
        raise HTTPException(404, "Unknown group member")
    if target.role == "admin" and body.role == "user" and sum(row.role == "admin" for row in rows) == 1:
        raise HTTPException(409, "Assign another administrator first")
    target.role = body.role
    db.commit()
    return {"device_id": target.device_id, "role": target.role}


@app.get("/fleet/browsers", dependencies=[Depends(admin)])
def inventory(db: Session = Depends(get_session)):
    devices = db.exec(select(RegisteredDevice.device_id).where(RegisteredDevice.revoked == False)
                      .order_by(RegisteredDevice.device_id)).all()
    return {"devices": devices, "browsers": [public(row) for row in db.exec(select(BrowserCertificate)).all()]}


@app.post("/fleet/browsers", dependencies=[Depends(admin)], status_code=201)
def issue(body: IssueBrowser, db: Session = Depends(get_session), issuer=Depends(get_issuer)):
    devices = allowed_devices(db, body.devices)
    try:
        csr = x509.load_pem_x509_csr(body.csr.encode())
        key = csr.public_key()
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1) or not csr.is_signature_valid:
            raise ValueError
    except (ValueError, UnsupportedAlgorithm):
        raise HTTPException(422, "Supply a signed P-256 certificate request") from None
    identifier = uuid4().hex
    digest = hashes.Hash(hashes.SHA256())
    digest.update(key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
    key_id = digest.finalize().hex()
    existing = db.exec(select(BrowserCertificate).where(BrowserCertificate.key_fingerprint == key_id)).first()
    if existing:
        if existing.revoked or existing.label != body.label.strip() or existing.devices != devices:
            raise HTTPException(409, "This browser key already has a registration")
        return public(existing)
    now = datetime.now(timezone.utc)
    year = now.year + 10
    valid_until = now.replace(year=year, day=min(now.day, monthrange(year, now.month)[1]))
    pem = issue_client_certificate(issuer, "browser-" + identifier, key, now, valid_until=valid_until)
    cert = x509.load_pem_x509_certificate(pem.encode())
    row = BrowserCertificate(id=identifier, label=body.label.strip(), certificate=pem,
                             fingerprint=cert.fingerprint(hashes.SHA256()).hex(), key_fingerprint=key_id, devices=devices)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Concurrent browser registration") from None
    return public(row)


def locked(db, identifier):
    row = db.exec(select(BrowserCertificate).where(BrowserCertificate.id == identifier).with_for_update()).first()
    if not row:
        raise HTTPException(404, "Unknown browser certificate")
    return row


@app.put("/fleet/browsers/{identifier}", dependencies=[Depends(admin)])
def update(identifier: str, body: UpdateGrants, db: Session = Depends(get_session)):
    row = locked(db, identifier)
    if row.revoked:
        raise HTTPException(409, "Certificate revoked")
    if row.revision != body.revision:
        raise HTTPException(409, "Permissions have changed")
    desired = allowed_devices(db, body.devices)
    removed = set(row.devices) - set(desired)
    fingerprint = row.fingerprint
    row.devices = desired
    row.revision += 1
    db.commit()
    if removed:
        from_thread.run_sync(transports.disconnect, fingerprint, removed)
    return public(row)


@app.delete("/fleet/browsers/{identifier}", dependencies=[Depends(admin)])
def revoke(identifier: str, db: Session = Depends(get_session)):
    row = locked(db, identifier)
    fingerprint = row.fingerprint
    row.revoked = True
    db.commit()
    from_thread.run_sync(transports.disconnect, fingerprint)
    return Response(status_code=204)


@app.get("/panel-access/{device_id}")
@app.get("/panel-route/{device_id}")
async def panel_access(device_id: str, request: Request, cert=Depends(peer), db: Session = Depends(get_session)):
    fingerprint = cert.fingerprint(hashes.SHA256()).hex()
    engine = db.get_bind()
    def authorize():
        with Session(engine) as fresh:
            row = fresh.exec(select(BrowserCertificate).where(BrowserCertificate.fingerprint == fingerprint)).first()
            box = fresh.get(RegisteredDevice, device_id)
            if (row and not row.revoked and device_id in row.devices and box and not box.revoked
                    and cert.not_valid_after_utc > datetime.now(timezone.utc)):
                return box.wg_address or ""
    address = await asyncio.to_thread(authorize)
    if address is None:
        raise HTTPException(403, "Panel access denied")
    if request.url.path.startswith("/panel-access/"):
        return Response(status_code=204)
    path = await transports.endpoint(fingerprint, device_id, authorize)
    return Response(status_code=204, headers={"X-Fleet-Socket": path})


def box_identity(cert, engine):
    names = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    with Session(engine) as db:
        box = db.get(RegisteredDevice, names[0].value) if len(names) == 1 else None
        if (box and not box.revoked and cert.not_valid_after_utc > datetime.now(timezone.utc)
                and cert == x509.load_pem_x509_certificate(box.certificate.encode())):
            return box.device_id, box.wg_address
    raise HTTPException(403, "Active box required")


@app.get("/agent/transport")
async def probe(cert=Depends(peer), db: Session = Depends(get_session)):
    device, address = await asyncio.to_thread(box_identity, cert, db.get_bind())
    if not address:
        return {"wg": False}
    try:
        _, writer = await wg_panel(address, 8443) if os.getenv("FLEET_ZONE") else await wg_panel(address)
        writer.close()
        await writer.wait_closed()
        transports.wg_healthy(device)
        return {"wg": True}
    except (ValueError, OSError):
        transports.wg_unavailable(device)
        return {"wg": False}


@app.websocket("/agent/connect")
async def fallback(ws: WebSocket, db: Session = Depends(get_session)):
    try:
        cert = peer(ws.headers.get("x-fleet-verified-cert", ""))
        engine = db.get_bind()
        device, _ = await asyncio.to_thread(box_identity, cert, engine)
    except HTTPException:
        await ws.close(code=1008)
        return
    await ws.accept()
    async def watch():
        while True:
            await asyncio.sleep(1)
            await asyncio.to_thread(box_identity, cert, engine)
    try:
        await until_first(transports.offer(device, ws), watch())
    except (HTTPException, WebSocketDisconnect, OSError, RuntimeError):
        pass
    finally:
        try:
            await ws.close()
        except (RuntimeError, OSError):
            pass
