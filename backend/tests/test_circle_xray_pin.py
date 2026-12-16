"""Verify Xray's actual selected tag, including after a cold start."""
import json
from unittest.mock import AsyncMock, Mock

import pytest

from app.config import settings
from app.core import xray_api
from app.core.xray import XrayManager


@pytest.mark.asyncio
@pytest.mark.parametrize("loaded, override, ok", [
    ("node-12", "node-1", False),  # A prefix does not prove node-1 exists.
    ("node-1", "node-12", False),
    ("node-1", "", False),         # Merely listed under Selects.
    ("node-1", "node-1", True),
])
async def test_pin_checks_exact_inventory_and_override(monkeypatch, loaded, override, ok):
    calls = AsyncMock(side_effect=[
        (0, json.dumps({"outbounds": [{"tag": loaded}]}), ""),
        (0, "", ""),
        (0, f"  - Selecting Override:\n  1   {override}  \n  - Selects:\n    1   node-1\n", ""),
    ])
    monkeypatch.setattr(xray_api, "_run_api", calls)
    assert await xray_api.override_balancer("circle-7", ["node-1"]) is ok
    assert calls.await_count == (3 if loaded == "node-1" else 1)


@pytest.mark.asyncio
async def test_process_start_pins_saved_circle_even_without_manual_activation(tmp_path, monkeypatch):
    config = tmp_path / "test.json"
    config.write_text(json.dumps({"routing": {"balancers": [
        {"tag": "balancer-1", "fallbackTag": "node-99"},
        {"tag": "circle-7", "fallbackTag": "node-12"},
    ]}}))
    monkeypatch.setattr(settings, "xray_config_path", str(config))
    monkeypatch.setattr(settings, "xray_binary", str(config))
    process = Mock(returncode=None, pid=111)
    monkeypatch.setattr("asyncio.create_subprocess_exec", AsyncMock(return_value=process))
    monkeypatch.setattr("app.core.resource_limits.xray_env", AsyncMock(return_value={}))
    monkeypatch.setattr(XrayManager, "_read_logs", AsyncMock())
    pin = AsyncMock(return_value=True)
    monkeypatch.setattr(xray_api, "pin_when_ready", pin)
    manager = XrayManager()
    await manager.start()
    await manager._log_task
    pin.assert_awaited_once_with("circle-7", "node-12")


@pytest.mark.asyncio
async def test_start_retries_a_rejected_override(monkeypatch):
    monkeypatch.setattr(xray_api, "is_api_available", AsyncMock(return_value=True))
    pin = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(xray_api, "override_balancer", pin)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    assert await xray_api.pin_when_ready("circle-1", "node-12")
    assert pin.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("saved,confirmed,applied", [
    ("node-1", True, False),    # Validation restored the last good file.
    ("node-12", False, False),  # A restart alone does not confirm the switch.
    ("node-12", True, True),
])
async def test_rotation_checks_disk_and_live_route_after_reload(
    client, session, tmp_path, monkeypatch, saved, confirmed, applied,
):
    from app.api import system
    from app.core.circle_scheduler import CircleScheduler
    from app.models import Node, NodeCircle, Settings

    session.add(Node(id=12, name="new", protocol="vless", address="192.0.2.12", port=443))
    session.add(NodeCircle(id=7, name="test", enabled=True, node_ids="[1,12]"))
    session.add(Settings(key="active_node_id", value="12"))
    session.commit()
    config = tmp_path / "test.json"
    config.write_text(json.dumps({"routing": {"balancers": [
        {"tag": "circle-7", "fallbackTag": saved},
    ]}}))
    monkeypatch.setattr(settings, "xray_config_path", str(config))
    monkeypatch.setattr(XrayManager, "is_running", property(lambda self: True))
    monkeypatch.setattr(system, "_regenerate_and_write", AsyncMock())
    pin = AsyncMock(return_value=False)
    reload_xray = AsyncMock()
    verify = AsyncMock(return_value=confirmed)
    monkeypatch.setattr(xray_api, "override_balancer", pin)
    monkeypatch.setattr(XrayManager, "reload", reload_xray)
    monkeypatch.setattr(xray_api, "balancer_is_pinned", verify)
    assert await CircleScheduler()._seamless_rotate(1, 12) is applied
    if saved == "node-12":
        pin.assert_awaited_once_with("circle-7", ["node-12"])
        reload_xray.assert_awaited_once()
        verify.assert_awaited_once_with("circle-7", "node-12")
    else:
        pin.assert_not_awaited()
        reload_xray.assert_not_awaited()
        verify.assert_not_awaited()
