"""Exercise the actual auth dependency and shared password lockout."""
from unittest.mock import Mock

import pytest

from app.api import recovery as api

URL = "/api/recovery/key"
KEY = "K" * 32
PERSONAL = "local-test-new-password"


@pytest.fixture
def access(auth_headers, monkeypatch):
    monkeypatch.setattr(api, "_panel_proxy", lambda _: True)
    source = Mock(return_value={"key": KEY, "addresses": ["10.1.1.2", "10.42.0.1"]})
    monkeypatch.setattr(api, "_host_request", source)
    return {**auth_headers, "X-PiTun-Key-Transport": "https"}, source


def test_key_requires_local_https_login_and_non_factory_password(client, access, monkeypatch):
    headers, source = access
    credentials = {"password": "password"}
    assert client.post(URL, json=credentials).status_code == 401
    assert client.get(URL, headers=headers).status_code == 405
    assert client.post(URL, headers=headers, json=credentials).status_code == 409
    assert client.post(URL, headers={**headers, "X-PiTun-Group": "1"}, json=credentials).status_code == 403
    assert client.post(URL, headers={**headers, "X-PiTun-Key-Transport": "http"}, json=credentials).status_code == 403
    monkeypatch.setattr(api, "_panel_proxy", lambda _: False)
    assert client.post(URL, headers=headers, json=credentials).status_code == 403
    source.assert_not_called()


def test_key_download_requires_reauth_and_never_appears_in_metadata(client, access):
    headers, source = access
    meta = client.get("/api/recovery/host", headers=headers)
    assert meta.json()["change_password"] and KEY not in meta.text
    source.assert_called_once_with(b"addresses")
    assert client.post("/api/auth/change-password", headers=headers, json={
        "current_password": "password", "new_password": PERSONAL}).status_code == 204
    assert client.post(URL, headers=headers, json={"password": "wrong"}).status_code == 403
    response = client.post(URL, headers=headers, json={"password": PERSONAL})
    assert response.status_code == 200 and KEY in response.text
    assert PERSONAL not in response.text and "https://10.42.0.1:911/" in response.text
    assert "attachment" in response.headers["Content-Disposition"]
    assert "no-store" in response.headers["Cache-Control"]
    source.assert_called_with(b"key")
    source.return_value = {"key": "malformed", "addresses": ["10.1.1.2"]}
    response = client.post(URL, headers=headers, json={"password": PERSONAL})
    assert response.status_code == 503 and "malformed" not in response.text


def test_home_requires_local_https_owner_and_reauth(client, access):
    headers, source = access
    url = "/api/recovery/home"
    req = dict(password="password", address="10.42.0.1")
    assert client.post(url, headers=headers, json=req).status_code == 409
    assert client.post(url, headers={**headers, "X-PiTun-Group": "1"}, json=req).status_code == 403
    assert client.post(url, headers={**headers, "X-PiTun-Key-Transport": "http"}, json=req).status_code == 403
    source.assert_not_called()
    assert client.post("/api/auth/change-password", headers=headers, json={
        "current_password": "password", "new_password": PERSONAL}).status_code == 204
    source.return_value.update(options=[], configured=True, selected=req["address"])
    req["password"] = PERSONAL
    response = client.post(url, headers=headers, json=req)
    assert response.status_code == 200 and KEY not in response.text and PERSONAL not in response.text
    source.assert_called_once_with(b"home-on:10.42.0.1")
    req["address"] = None
    assert client.post(url, headers=headers, json=req).status_code == 200
    source.assert_called_with(b"home-off")


def test_failed_key_attempts_share_the_login_lockout(client, access):
    headers, source = access
    for _ in range(5):
        assert client.post(URL, headers=headers, json={"password": "wrong"}).status_code == 403
    assert client.post(URL, headers=headers, json={"password": "password"}).status_code == 429
    assert client.post("/api/auth/login", json={"username": "admin", "password": "password"}).status_code == 429
    source.assert_not_called()
