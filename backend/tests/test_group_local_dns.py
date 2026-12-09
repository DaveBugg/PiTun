import json
import base64
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config_gen import _build_dns_section
from app.fleet_agent import local_dns, managed_box


def test_install_closes_docker_client_on_lookup_failure(tmp_path):
    profile = dict(device_id="office", panel_name="office.panels.example.test", address="10.77.0.2",
                   hub="10.77.0.1", hub_key=base64.b64encode(bytes(range(32))).decode(),
                   wg_port=51820, panel_port=19443)
    (tmp_path / "registration.json").write_text(json.dumps({"device_id": "office"}))
    client = MagicMock(spec=managed_box.docker.DockerClient)
    client.containers.get.side_effect = managed_box.docker.errors.NotFound("missing parent")
    with patch.object(managed_box.docker, "from_env", return_value=client):
        with pytest.raises(managed_box.docker.errors.NotFound, match="missing parent"):
            managed_box.install(tmp_path, "https://group.example.test", profile)
    client.close.assert_called_once_with()


@pytest.mark.asyncio
async def test_conflicting_creation_stops_before_vps_install(engine, monkeypatch, tmp_path):
    from app.fleet_agent.deployment import DeployGroup, deploy
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(local_dns, "get_async_engine", lambda: engine[1])
    with patch("app.core.xray.xray_manager") as manager:
        manager.is_running = False
        await local_dns.configure("https://192.0.2.1", "panels.home.arpa", ["192.0.2.1"])
    plan = DeployGroup(action="deploy-group", fingerprint="SHA256:" + "A" * 43, hostname="192.0.2.2",
                       zone="panels.home.arpa", owner="office")
    ssh = AsyncMock()
    with pytest.raises(local_dns.ZoneConflict):
        await deploy(ssh, plan, MagicMock(), AsyncMock())
    ssh.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_dns_saved_before_running_config_is_rebuilt_and_reloaded(engine, monkeypatch):
    from app.api.system import _load_settings_map
    from fastapi import BackgroundTasks
    monkeypatch.setattr(local_dns, "get_async_engine", lambda: engine[1])
    tasks = BackgroundTasks()
    async def verify_snapshot(session):
        config = _build_dns_section(await _load_settings_map(session))
        assert config["hosts"]["domain:box.home.arpa"] == ["192.0.2.3"]
    with patch("app.core.xray.xray_manager") as manager, \
            patch("app.api.system._regenerate_and_write", side_effect=verify_snapshot) as rebuild, \
            patch("app.core.dataplane.dispatch_dataplane", new_callable=AsyncMock) as reload:
        manager.is_running = True
        await local_dns.configure("https://192.0.2.3", "box.home.arpa", ["192.0.2.3"], tasks)
        rebuild.assert_awaited_once()
        reload.assert_awaited_once_with(tasks, "reload", delay=1.5)


@pytest.mark.asyncio
async def test_connected_box_persists_zones_for_all_config_rebuilds(tmp_path, monkeypatch, engine):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(local_dns, "get_async_engine", lambda: engine[1])
    origin = "https://192.0.2.1:9443"
    monkeypatch.setattr(managed_box, "membership", lambda value: (value, tmp_path))
    monkeypatch.setattr(managed_box, "controller_connection", lambda value: (value, True))
    install = MagicMock()
    monkeypatch.setattr(managed_box, "install", install)
    response = MagicMock()
    response.json.return_value = {"panel_name": "office.panels.home.arpa"}
    with patch.object(managed_box.httpx, "AsyncClient") as http, patch("app.core.xray.xray_manager") as manager:
        manager.is_running = False
        http.return_value.__aenter__.return_value.get = AsyncMock(return_value=response)
        await managed_box.connect_box(origin, expected_zone="panels.home.arpa")
        await managed_box.connect_box(origin)
        for colliding in ("panels.home.arpa", "other.panels.home.arpa", "home.arpa"):
            response.json.return_value = {"panel_name": "lab." + colliding}
            with pytest.raises(local_dns.ZoneConflict):
                await managed_box.connect_box("https://192.0.2.2")
        assert install.call_count == 2
        response.json.return_value = {"panel_name": "lab.other.home.arpa"}
        await managed_box.connect_box("https://192.0.2.2")
    async with AsyncSession(engine[1]) as session:
        _, entries = await local_dns.registry(session)
    hosts = _build_dns_section({local_dns.SETTING: json.dumps(entries), "fakedns_enabled": "true"})["hosts"]
    assert hosts["domain:panels.home.arpa"] == ["192.0.2.1"]
    assert hosts["domain:other.home.arpa"] == ["192.0.2.2"]
    defaults = _build_dns_section({"fakedns_enabled": "true"})["hosts"]
    assert defaults and defaults.items() <= hosts.items()


def test_invitation_conflict_is_reported_before_consuming_it(client, auth_headers, tmp_path, monkeypatch):
    from app.fleet_agent.groups import add_controller
    from app.main import app
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app.state, "fleet_enabled", True)
    origin = add_controller("https://192.0.2.1")
    body = {"controller": origin, "device_id": "lab", "enrollment_id": "invite",
            "enrollment_token": "fixture", "controller_ca": "fixture", "panel_zone": "panel.home.arpa"}
    with patch.object(local_dns, "preflight", side_effect=local_dns.ZoneConflict("DNS zone already used")), \
            patch("app.fleet_agent.api.register", new_callable=AsyncMock) as register:
        result = client.post("/api/fleet/enrollment/complete", headers=auth_headers, json=body)
        assert result.status_code == 409
        register.assert_not_awaited()
    with patch("app.fleet_agent.api.register", new_callable=AsyncMock), patch("app.fleet_agent.api.pin_ca"), \
            patch("app.fleet_agent.api.connect_box", new_callable=AsyncMock) as connect:
        result = client.post("/api/fleet/enrollment/complete", headers=auth_headers, json=body)
        assert result.json() == {"enrolled": True, "connected": True}
        assert connect.await_args.args[0::2] == (origin, body["panel_zone"])
