from unittest.mock import Mock, patch

import pytest

from app.core import host_doh, host_doh_worker


def test_output_only_and_no_interception_of_xray_or_other_resolvers():
    ip = host_doh_worker.ENDPOINTS[0]
    script = host_doh.policy([ip])
    assert "hook output" in script and "hook prerouting" not in script
    assert "meta mark != 255" in script and "th dport 53" in script
    assert script.count("dnat to 127.0.0.1:") == 1
    assert host_doh_worker.ENDPOINTS[1] not in script
    assert "DynamicUser=yes" in host_doh.service([ip])
    assert "docker" not in host_doh.service([ip]).lower()
    with pytest.raises(ValueError):
        host_doh.service(["127.0.0.1"])
    with pytest.raises(ValueError):
        host_doh.policy(["1.1.1.1; drop"])


def test_service_not_claimed_if_rules_missing(monkeypatch):
    from app.core import leak_guard
    server = host_doh_worker.ENDPOINTS[0]
    monkeypatch.setattr(leak_guard, "dns_audit", lambda: {"host": [server], "container": ["192.0.2.3"]})
    monkeypatch.setattr(host_doh.host, "host_path_exists", lambda _: True)
    monkeypatch.setattr(host_doh.host, "host_systemctl_is_active", lambda _: True)
    monkeypatch.setattr(leak_guard, "_nft", lambda *args: "")
    assert host_doh.status() == {"enabled": True, "eligible": [server], "protected": [], "other": ["192.0.2.3"]}


def test_preflight_failure_makes_no_changes(monkeypatch):
    monkeypatch.setattr(host_doh.host, "_can_use_nsenter", lambda: True)
    monkeypatch.setattr(host_doh.host, "host_path_exists", lambda _: True)
    monkeypatch.setattr(host_doh, "status", lambda: {"enabled": False, "eligible": ["1.1.1.1"]})
    run = Mock()
    monkeypatch.setattr(host_doh.host, "host_run", run)
    monkeypatch.setattr(host_doh_worker, "exchange", Mock(side_effect=OSError))
    with pytest.raises(OSError):
        host_doh.apply(True)
    run.assert_not_called()


def test_start_failure_rolls_back(monkeypatch):
    from app.core import leak_guard
    monkeypatch.setattr(host_doh.host, "_can_use_nsenter", lambda: True)
    monkeypatch.setattr(host_doh.host, "host_path_exists", lambda _: True)
    monkeypatch.setattr(host_doh, "status", lambda: {"enabled": False, "eligible": ["1.1.1.1"], "protected": []})
    monkeypatch.setattr(host_doh_worker, "exchange", Mock(return_value=b""))
    monkeypatch.setattr(host_doh.host, "host_run", Mock())
    monkeypatch.setattr(leak_guard, "_nft", Mock())
    with patch("app.api.dns._parse_dns_a_records", return_value=["192.0.2.1"]), patch.object(host_doh, "_disable") as rollback:
        with pytest.raises(RuntimeError):
            host_doh.apply(True)
        rollback.assert_called_once()


def test_host_doh_api_requires_login_and_boolean(client, admin_user, auth_headers):
    path = "/api/dns/host-doh"
    with patch.object(host_doh, "apply", return_value={"enabled": True}) as apply:
        assert client.put(path, json={"enabled": True}).status_code in (401, 403)
        assert client.put(path, json={"enabled": "true"}, headers=auth_headers).status_code == 422
        assert client.put(path, json={"enabled": True}, headers=auth_headers).status_code == 200
        apply.assert_called_once_with(True)
