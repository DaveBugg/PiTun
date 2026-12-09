from datetime import datetime, timedelta, timezone
import base64
import hashlib
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine

from controller.app.main import app
from controller.app.invitations import Enrollment, issue, consume
from controller import invite


def test_health():
    response = TestClient(app).get("/fleet/health")
    assert response.status_code == 200
    assert response.json() == {"service": "pitun-group", "status": "ok"}


def test_console_invitation_bootstraps_schema_and_preserves_existing_file(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/controller.db")
    destination = tmp_path / "invite.json"
    monkeypatch.setattr(invite, "database", lambda: engine)
    monkeypatch.setattr(invite, "get_issuer", lambda: None)
    monkeypatch.setenv("FLEET_CONTROLLER_ORIGIN", "https://fleet.example.test")
    monkeypatch.setenv("FLEET_POLICY_PUBLIC_KEY", base64.b64encode(bytes(range(32))).decode())
    monkeypatch.setattr(sys, "argv", ["invite", "office", "10.77.0.2/32", str(destination), "--role", "admin"])
    invite.main()
    document = json.loads(destination.read_text())
    with Session(engine) as db:
        row = db.get(Enrollment, document["enrollment_id"])
        assert row.role == document["role"] == "admin"
        assert row.token_hash == hashlib.sha256(document["enrollment_token"].encode()).hexdigest()
    if os.name == "posix":
        assert destination.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        invite.main()
    assert json.loads(destination.read_text()) == document
    engine.dispose()


def test_invitation_claim_rolls_back_with_failed_enrollment_and_can_only_commit_once():
    engine = create_engine("sqlite://")
    Enrollment.metadata.create_all(engine)
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        row, token = issue(session, device_id="device", role="user", actor="admin",
                           now=now, expires_at=now + timedelta(minutes=5))
        invitation_id = row.id
        assert row.token_hash != token
        session.commit()
        for value, when in (("bad", now), (token, now + timedelta(minutes=5))):
            with pytest.raises(ValueError):
                consume(session, invitation_id, value, when)
        consume(session, invitation_id, token, now)
        session.rollback()
        assert consume(session, invitation_id, token, now).device_id == "device"
        session.commit()
        with pytest.raises(ValueError):
            consume(session, invitation_id, token, now)
