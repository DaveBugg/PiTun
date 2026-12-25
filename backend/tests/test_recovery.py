"""Recovery must survive a failed proxy without changing unrelated policy."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.api import recovery as api
from app.config import settings
from app.core import config_gen, geo, nftables, recovery
from app.core.xray import xray_manager
from app.models import Settings

URL = "/api/recovery"


@pytest.fixture
def assets(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, "ROOT", tmp_path / "recovery")
    for key, name in (("xray_binary", "xray"), ("xray_config_path", "config.json"),
                      ("xray_geoip_path", "geoip.dat"), ("xray_geosite_path", "geosite.dat")):
        monkeypatch.setattr(settings, key, str(tmp_path / name))
        (tmp_path / name).write_bytes(b"old")
    (tmp_path / "config.json").write_text('{"token": "private-value"}')
    monkeypatch.setattr(geo, "parse_geoip_tags", lambda *a: {"test"})
    monkeypatch.setattr(geo, "parse_geosite_tags", lambda *a: {"test"})
    monkeypatch.setattr(geo, "refresh_tag_cache", lambda: None)
    monkeypatch.setattr(config_gen, "test_file", AsyncMock(return_value=None))
    return tmp_path


@pytest.fixture
def active(client, session, default_settings, sample_node, monkeypatch, assets):
    for key, value in (("active_node_id", str(sample_node.id)), ("kill_switch", "true")):
        row = session.query(Settings).filter(Settings.key == key).one()
        row.value = value
        session.add(row)
    session.commit()
    monkeypatch.setattr(api, "_guard", AsyncMock(return_value=True))
    monkeypatch.setattr(api, "apply_dataplane", AsyncMock())
    monkeypatch.setattr(recovery, "_confirm", AsyncMock())


def test_auth_and_split_health(client, active, auth_headers):
    for path in ("/health/live", "/health/ready"):
        assert client.get(path).status_code == 200
    for path in ("/health", "/health/proxy"):
        assert client.get(path).status_code == 503
    assert client.get(URL).status_code in (401, 403)
    assert client.post(URL, json={"action": "retry"}).status_code in (401, 403)
    state = client.get(URL, headers=auth_headers).json()
    assert state["reason"] == "down" and state["guarded"] is True
    assert not state["backup"]


def test_manual_stop_and_check_only(client, active, auth_headers, assets, monkeypatch):
    monkeypatch.setattr(xray_manager, "user_stopped", True)
    assert client.get(URL, headers=auth_headers).json()["reason"] == "stopped"
    original = (assets / "config.json").read_bytes()
    assert client.post(URL, json={"action": "check"}, headers=auth_headers).status_code == 200
    assert (assets / "config.json").read_bytes() == original
    api.apply_dataplane.assert_not_called()
    assert client.post(URL, json={"action": "retry"}, headers=auth_headers).status_code == 200
    api.apply_dataplane.assert_awaited_once_with("start")


@pytest.mark.parametrize("kind,value", [("dst_ip", "video.example.test"), ("domain", "192.0.2.10")])
def test_bad_imported_rule(client, active, session, sample_rule, auth_headers, kind, value, assets):
    sample_rule.rule_type, sample_rule.match_value = kind, value
    session.add(sample_rule)
    session.commit()
    rid = sample_rule.id

    def post(action, rules=()):
        return client.post(URL, headers=auth_headers, json=dict(action=action, rules=rules))

    assert post("retry").status_code == 422
    state = client.get(URL, headers=auth_headers).json()
    assert state["reason"] == "rules" and state["invalid"] == [{"id": rid, "type": kind}]
    assert post("disable", [rid + 1]).status_code == 409
    config_gen.test_file.return_value = "bad secret-value"
    resp = post("disable", [rid])
    assert resp.status_code == 422 and "secret-value" not in resp.text
    session.refresh(sample_rule)
    assert sample_rule.enabled
    assert "private-value" in (assets / "config.json").read_text()
    api.apply_dataplane.assert_not_called()
    config_gen.test_file.return_value = None
    assert post("disable", [rid]).status_code == 200
    session.refresh(sample_rule)
    assert not sample_rule.enabled
    api.apply_dataplane.assert_awaited_once_with("start")


def test_busy_or_missing_backup(client, active, auth_headers, monkeypatch):
    from app.main import app
    assert client.post(URL, headers=auth_headers, json={"action": "restore"}).status_code == 409
    monkeypatch.setattr(app.state, "network_booting", True)
    assert client.post(URL, headers=auth_headers, json={"action": "retry"}).status_code == 409
    api.apply_dataplane.assert_not_called()


@pytest.mark.asyncio
async def test_boot_failure_is_contained(monkeypatch):
    from app import main
    monkeypatch.setattr("app.core.healthcheck.health_checker.start", lambda: None)
    from types import SimpleNamespace
    app = SimpleNamespace(state=SimpleNamespace(network_booting=True))
    monkeypatch.setattr(main, "_boot_network", AsyncMock(side_effect=RuntimeError("test")))
    await main._start_network(app)
    assert not app.state.network_booting and app.state.network_failed


def test_encrypted_copy_and_damage_detection(assets):
    recovery._save(recovery.stamp())
    assert b"private-value" not in (recovery.ROOT / "working.enc").read_bytes()
    config, folder = recovery._verified()
    assert config["token"] == "private-value"
    (folder / "geosite.dat").write_bytes(b"damaged")
    with pytest.raises(ValueError):
        recovery._verified()


@pytest.mark.asyncio
async def test_candidate_rejected_before_publication(assets):
    folder = assets / "download"
    folder.mkdir()
    (folder / "geoip.dat").write_bytes(b"next")
    config_gen.test_file.return_value = "missing geoip tag"
    with pytest.raises(config_gen.ConfigRejected):
        await recovery.install_downloads(folder, {"geoip.dat"})
    assert (folder / "geosite.dat").read_bytes() == b"old"
    assert (assets / "geoip.dat").read_bytes() == b"old"
    assert config_gen.test_file.await_args.args == (assets / "config.json", folder)


@pytest.mark.asyncio
async def test_pair_rolls_back_on_failed_restart_and_reboot(assets):
    folder = assets / "download"
    folder.mkdir()
    for name in recovery.FILES:
        (folder / name).write_bytes(b"candidate")
    with pytest.raises(RuntimeError):
        await recovery._install_pair(folder, assets / "config.json", AsyncMock(side_effect=RuntimeError()))
    assert all((assets / name).read_bytes() == b"old" for name in recovery.FILES)
    recovery._record_before()
    (assets / "geoip.dat").unlink()
    recovery.recover_interrupted_update()
    assert all((assets / name).read_bytes() == b"old" for name in recovery.FILES)
    assert not (recovery.ROOT / "pending.json").exists()


@pytest.mark.asyncio
async def test_timeout_keeps_current_file(assets, monkeypatch):
    monkeypatch.setattr(config_gen, "_persist_validation_error", AsyncMock())
    config_gen.test_file.side_effect = asyncio.TimeoutError()
    with pytest.raises(config_gen.ConfigRejected):
        await config_gen.write_config({"new": 1})
    assert json.loads((assets / "config.json").read_bytes()) == {"token": "private-value"}
    assert list(assets.glob("*.json")) == [assets / "config.json"]


@pytest.mark.asyncio
async def test_guard_does_not_whitelist_forwarded_node_addresses(monkeypatch):
    apply = AsyncMock(return_value=True)
    monkeypatch.setattr(nftables, "_nft", apply)
    assert await nftables.nftables_manager.apply_kill_switch(vpn_server_ips=["192.0.2.25"])
    script = apply.await_args.args[0]
    assert script.startswith("add table inet pitun\ndelete table inet pitun\n")
    ingress, output = script.split("chain output")
    assert "fib daddr type local tcp dport { 80, 443 } return" in ingress
    assert "ip daddr @vpn_servers accept" not in ingress
    assert 'counter name "guard_drops" drop' in ingress
    assert "ip daddr @vpn_servers accept" in output


@pytest.mark.asyncio
async def test_guard_failure_cancels_manual_stop(client, monkeypatch):
    from app.core import dataplane
    from app.api import system
    monkeypatch.setattr(system, "_load_settings_map", AsyncMock(return_value={"kill_switch": "true"}))
    monkeypatch.setattr(system, "_collect_vpn_server_ips", AsyncMock(return_value=[]))
    monkeypatch.setattr(nftables.nftables_manager, "apply_kill_switch", AsyncMock(return_value=False))
    monkeypatch.setattr(xray_manager, "stop", AsyncMock())
    with pytest.raises(RuntimeError, match="Kill switch"):
        await dataplane.apply_dataplane("stop")
    xray_manager.stop.assert_not_awaited()

@pytest.mark.parametrize("action", ["restore_geo", "restore"])
def test_offline_restore_uses_verified_pair(client, active, auth_headers, assets, monkeypatch, action):
    recovery._save(recovery.stamp())
    (assets / "geosite.dat").unlink()
    (assets / "geoip.dat").write_bytes(b"incorrect")
    (assets / "config.json").write_text("{}")
    monkeypatch.setattr(xray_manager, "restart", AsyncMock())
    monkeypatch.setattr(xray_manager, "recovered", False)
    monkeypatch.setattr("app.api.system._apply_nftables", AsyncMock())
    response = client.post(URL, headers=auth_headers, json={"action": action})
    assert response.status_code == 200
    assert all((assets / name).read_bytes() == b"old" for name in recovery.FILES)
    assert xray_manager.recovered == (action == "restore")
    data = json.loads((assets / "config.json").read_bytes())
    assert ("token" in data) == (action == "restore")
    xray_manager.restart.assert_awaited_once()


@pytest.mark.asyncio
async def test_crash_eof_before_exit_arms_guard_and_attempts_restart(monkeypatch):
    from app.core import xray

    async def stream():
        for line in ():
            yield line

    manager = xray.XrayManager()
    manager.wanted = True
    from types import SimpleNamespace
    proc = SimpleNamespace(pid=11, stdout=stream(), returncode=None, wait=AsyncMock())
    def exit_child():
        proc.returncode = 0
    proc.wait.side_effect = exit_child
    manager._process = proc
    monkeypatch.setattr(xray, "_apply_kill_switch_if_enabled", AsyncMock())
    monkeypatch.setattr(xray, "_auto_restart_if_enabled", AsyncMock())
    monkeypatch.setattr(xray, "_log_policy", AsyncMock(return_value=(False, None)))
    await manager._read_logs()
    xray._apply_kill_switch_if_enabled.assert_awaited_once()
    xray._auto_restart_if_enabled.assert_awaited_once()


def test_missing_database_is_prioritized_over_generic_rule_error(client, active, auth_headers, assets):
    (assets / "geoip.dat").unlink()
    config_gen.test_file.return_value = "illegal IP rule > open geoip.dat: no such file"
    response = client.post(URL, headers=auth_headers, json={"action": "retry"})
    assert response.status_code == 422 and "GeoData" in response.json()["detail"]
    assert client.get(URL, headers=auth_headers).json()["reason"] == "geo"
    api.apply_dataplane.assert_not_called()


def test_truncated_pair_member_with_readable_first_entry_is_rejected():
    # A complete country tag followed by a truncated length-delimited entry.
    valid = b"\x0a\x04\x0a\x02US"
    assert geo._parse_top_level_country_codes(valid) == {"us"}
    for incomplete in [b"\x0a\x06\x0a\x02GB", b"\x0a\x03\x0a\x02G", b"\x0d"]:
        with pytest.raises(ValueError):
            geo._parse_top_level_country_codes(valid + incomplete)


@pytest.mark.asyncio
async def test_empty_runtime_dir_uses_saved_config_for_pair_test(assets):
    recovery._save(recovery.stamp())
    (assets / "config.json").unlink()
    folder = assets / "download"
    folder.mkdir()
    (folder / "geosite.dat").write_bytes(b"candidate")
    config_gen.test_file.return_value = "missing category"
    with pytest.raises(config_gen.ConfigRejected):
        await recovery.install_downloads(folder, {"geosite.dat"})
    config_gen.test_file.assert_awaited_once()
    assert (assets / "geosite.dat").read_bytes() == b"old"
    assert not list(assets.glob("*.json"))
