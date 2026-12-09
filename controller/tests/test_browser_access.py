from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import sys

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine

from controller.app.browser_access import BrowserCertificate, app
from controller.app.registration import RegisteredDevice, get_issuer, get_session, issue_client_certificate
from controller import browser_admin
from controller.app.invitations import Enrollment


def headers(pem):
    return {"X-Fleet-Verified-Cert": quote(pem, safe="")}


@pytest.fixture
def fleet(tmp_path, request):
    engine = create_engine(f"sqlite:///{tmp_path}/group.db")
    BrowserCertificate.metadata.create_all(engine, tables=[Enrollment.__table__, RegisteredDevice.__table__, BrowserCertificate.__table__])
    now = datetime.now(timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=getattr(request, "param", 90)))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), True).sign(key, hashes.SHA256()))
    issuer = ca, key
    certificates = {}
    with Session(engine) as db:
        for box in ("admin", "office", "home"):
            pem = issue_client_certificate(issuer, box, ec.generate_private_key(ec.SECP256R1()).public_key(), now)
            certificates[box] = pem
            db.add(RegisteredDevice(device_id=box, invitation_id=box, role="admin" if box == "admin" else "user",
                                    wg_public_key=box, signing_public_key=box, tls_fingerprint=box, certificate=pem))
        db.commit()

    def sessions():
        with Session(engine) as db:
            yield db
    app.dependency_overrides.update({get_session: sessions, get_issuer: lambda: issuer})
    try:
        yield TestClient(app), certificates, issuer, engine
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_group_overview_is_scoped_to_the_verified_box(fleet, monkeypatch):
    from controller.app.invitations import issue
    from controller.app import browser_access
    from controller.app.transport import Transports
    api, certs, _, engine = fleet
    monkeypatch.setenv("FLEET_ZONE", "panels.example.test")
    monkeypatch.setenv("FLEET_PANEL_PORT", "19443")
    transport = Transports()
    monkeypatch.setattr(browser_access, "transports", transport)
    transport.wg_healthy("office")
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        _, token = issue(db, device_id="new", role="user", actor="admin", now=now,
                         expires_at=now + timedelta(minutes=10))
        db.commit()
    url = "/fleet/members/overview"
    assert api.get(url).status_code == 403
    summary = api.get(url, headers=headers(certs["admin"])).json()
    assert summary["role"] == "admin" and summary["has_browsers"] is False
    assert [row["device_id"] for row in summary["members"]] == ["admin", "home", "office"]
    assert [row["device_id"] for row in summary["pending"]] == ["new"]
    assert token not in str(summary) and "token_hash" not in str(summary)
    member = headers(certs["office"])
    assert api.get(url, headers=member).json() == {
        "device_id": "office", "role": "user", "members": [{
            "device_id": "office", "role": "user", "transport": "wireguard",
            "panel_url": "https://office.panels.example.test:19443/"}]}
    assert api.get("/fleet/members", headers=member).status_code == 403
    with Session(engine) as db:
        db.get(RegisteredDevice, "office").revoked = True
        db.commit()
    assert api.get(url, headers=member).status_code == 403


def test_overview_tracks_fallback_recovery_and_stale_probes(monkeypatch):
    from controller.app import transport
    now = 100
    monkeypatch.setattr(transport, "monotonic", lambda: now)
    state = transport.Transports()
    assert state.panel_transport("a") == "offline"
    state.wg_healthy("a")
    state.wg_unavailable("a")
    assert state.panel_transport("a") == "wireguard"
    state.wg_unavailable("a")
    state.waiting["a"] = [object()]
    assert state.panel_transport("a") == "wss"
    state.wg_healthy("a")
    state.wg_healthy("a")
    assert state.panel_transport("a") == "wss"
    state.wg_healthy("a")
    assert state.panel_transport("a") == "wireguard"
    state.waiting.clear()
    now += 26
    assert state.panel_transport("a") == "offline"


@pytest.mark.parametrize("fleet", [90, 4000], indirect=True)
def test_issue_edit_revoke_and_check_each_panel_request(fleet):
    api, certs, issuer, engine = fleet
    admin = headers(certs["admin"])
    assert api.get("/agent/transport", headers=headers(certs["home"])).json() == {"wg": False}
    key = ec.generate_private_key(ec.SECP256R1())
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, hashes.SHA256())
    request = dict(label="Laptop", csr=csr.public_bytes(serialization.Encoding.PEM).decode(), devices=["home"])
    for unauthorized in ({}, headers(certs["home"])):
        assert api.post("/fleet/browsers", headers=unauthorized, json=request).status_code == 403
    assert api.post("/fleet/browsers", headers=admin, json=request | {"devices": ["unknown"]}).status_code == 422
    assert api.post("/fleet/browsers", headers=admin, json=request | {"csr": "invalid"}).status_code == 422
    response = api.post("/fleet/browsers", headers=admin, json=request)
    assert response.status_code == 201
    row = response.json()
    assert api.post("/fleet/browsers", headers=admin, json=request).json()["id"] == row["id"]
    leaf = x509.load_pem_x509_certificate(row["certificate"].encode())
    leaf.verify_directly_issued_by(issuer[0])
    start = leaf.not_valid_before_utc
    try:
        ten_years = start.replace(year=start.year + 10)
    except ValueError:  # February 29
        ten_years = start.replace(year=start.year + 10, day=28)
    assert leaf.not_valid_after_utc == min(ten_years, issuer[0].not_valid_after_utc)
    admin_cert = x509.load_pem_x509_certificate(certs["admin"].encode())
    assert admin_cert.not_valid_after_utc - admin_cert.not_valid_before_utc == timedelta(days=90)
    assert leaf.public_key() == key.public_key()
    assert ExtendedKeyUsageOID.CLIENT_AUTH in leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    browser = headers(row["certificate"])
    resource = "/fleet/browsers/" + row["id"]
    assert api.get("/fleet/browsers", headers=admin).json()["devices"] == ["admin", "home", "office"]
    assert api.get("/fleet/browsers", headers=browser).status_code == 403
    assert api.get("/panel-access/home", headers=browser).status_code == 204
    assert api.get("/panel-access/office", headers=browser).status_code == 403
    assert api.put(resource, headers=admin, json={"devices": ["office"], "revision": 1}).status_code == 200
    assert api.put(resource, headers=admin, json={"devices": ["home"], "revision": 1}).status_code == 409
    assert api.get("/panel-access/home", headers=browser).status_code == 403
    assert api.get("/panel-access/office", headers=browser).status_code == 204
    with Session(engine) as db:
        db.get(RegisteredDevice, "office").revoked = True
        db.commit()
    assert api.get("/panel-access/office", headers=browser).status_code == 403
    assert api.put(resource, headers=admin, json={"devices": ["office"], "revision": 2}).status_code == 422
    assert api.put(resource, headers=admin, json={"devices": [], "revision": 2}).status_code == 200
    assert api.delete(resource, headers=admin).status_code == 204
    assert api.post("/fleet/browsers", headers=admin, json=request).status_code == 409
    assert api.put(resource, headers=admin, json={"devices": ["home"], "revision": 3}).status_code == 409
    assert api.get("/panel-access/home", headers=browser).status_code == 403


def test_console_authorizes_existing_box_without_reenrollment(fleet, monkeypatch):
    api, certs, _, engine = fleet
    identity = headers(certs["office"])
    assert api.get("/fleet/browsers", headers=identity).status_code == 403
    monkeypatch.setattr(browser_admin, "database", lambda: engine)
    monkeypatch.setattr(sys, "argv", ["browser_admin", "office"])
    browser_admin.main()
    assert api.get("/fleet/browsers", headers=identity).status_code == 200
    with Session(engine) as db:
        db.get(RegisteredDevice, "office").revoked = True
        db.commit()
    assert api.get("/fleet/browsers", headers=identity).status_code == 403
    with pytest.raises(SystemExit):
        browser_admin.main()

def test_independent_admin_certificate_cannot_manage_first_group(fleet):
    api, certs, _, _ = fleet
    # Another controller issues credentials for the same device identifiers.
    other_key = ec.generate_private_key(ec.SECP256R1())
    other_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Second group")])
    now = datetime.now(timezone.utc)
    ca = (x509.CertificateBuilder().subject_name(other_name).issuer_name(other_name)
          .public_key(other_key.public_key()).serial_number(2).not_valid_before(now - timedelta(days=1))
          .not_valid_after(now + timedelta(days=90)).sign(other_key, hashes.SHA256()))
    for device_id in ("admin", "office"):
        external = issue_client_certificate((ca, other_key), device_id,
                                            ec.generate_private_key(ec.SECP256R1()).public_key(), now)
        assert api.get("/fleet/browsers", headers=headers(external)).status_code == 403
    assert api.get("/fleet/browsers", headers=headers(certs["office"])).status_code == 403
    assert api.get("/fleet/browsers", headers=headers(certs["admin"])).status_code == 200

def test_admin_handoff_and_last_admin_guard(fleet):
    api, certs, _, _ = fleet
    manager, member = headers(certs["admin"]), headers(certs["office"])
    path = "/fleet/members/"
    assert api.put(path + "office", headers=member, json={"role": "admin"}).status_code == 403
    assert api.put(path + "admin", headers=manager, json={"role": "user"}).status_code == 409
    assert api.put(path + "office", headers=manager, json={"role": "admin"}).status_code == 200
    assert api.get("/fleet/members", headers=member).status_code == 200
    assert api.put(path + "admin", headers=member, json={"role": "user"}).status_code == 200
    assert api.get("/fleet/browsers", headers=manager).status_code == 403
    assert api.put(path + "office", headers=member, json={"role": "user"}).status_code == 409

def test_member_invitation_uses_current_group_and_requires_admin(fleet, monkeypatch):
    import base64
    api, certs, _, engine = fleet
    monkeypatch.setenv("FLEET_CONTROLLER_ORIGIN", "https://group.example")
    monkeypatch.setenv("FLEET_POLICY_PUBLIC_KEY", base64.b64encode(bytes(range(32))).decode())
    payload = {"device_id": "new-box", "wg_address": "192.0.2.19/32", "role": "user"}
    url = "/fleet/members/invitations"
    assert api.post(url, headers=headers(certs["office"]), json=payload).status_code == 403
    response = api.post(url, headers=headers(certs["admin"]), json=payload)
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    doc = response.json()
    assert doc["controller_urls"] == ["wss://group.example/agent/connect"]
    with Session(engine) as db:
        row = db.get(Enrollment, doc["enrollment_id"])
        assert row.created_by == "admin"
        assert row.token_hash != doc["enrollment_token"]
