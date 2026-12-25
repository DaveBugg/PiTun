"""Main-process Xray failure correlation and accelerated speed-circle checks."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlmodel import select

from app.config import settings
from app.core import config_gen, events, speedtest, xray, xray_api
from app.core.circle_scheduler import CircleScheduler
from app.core.healthcheck import HealthChecker
from app.core.xray_failures import FailureBurst, XrayFailureWindow
from app.models import Node, NodeCircle, Settings, Subscription


def log(sid, message):
    return f"2026/12/16 12:34:56.100112 [Info] [{sid}] {message}"


def dispatch(sid, node=12, host=None):
    host = host or f"service-{sid % 3}.example.test"
    return log(sid, f"app/dispatcher: taking detour [node-{node}] for [tcp:{host}:443]")


def failure(sid, reason="common/retry: all retry attempts failed"):
    return log(sid, "app/proxyman/outbound: app/proxyman/outbound: "
               f"failed to process outbound traffic > proxy/vless/outbound: {reason}")


def test_correlates_interleaved_sessions_once_per_outbound_without_saving_addresses():
    w = XrayFailureWindow(set())
    for i in range(6):
        w.feed(dispatch(i), 0)
    assert "example.test" not in repr(vars(w))
    for i in range(5, 0, -1):
        assert w.feed(failure(i), 1) is None
        assert w.feed(failure(i), 1) is None
    assert w.feed(failure(0), 2) == FailureBurst(12, 6, 3, 2)
    for i in range(6):
        w.feed(dispatch(i), 18)
        assert w.feed(failure(i), 18) is None
    seen = None
    for i in range(6):
        w.feed(dispatch(i), 63)
        seen = w.feed(failure(i), 64)
    assert seen == FailureBurst(12, 6, 3, 64)


def test_no_single_host_diagnostic_udp_direct_cancelled_or_stale_burst():
    w = XrayFailureWindow(speedtest.diagnostic_hosts())
    for i in range(16):
        for route in (dispatch(i, host="same.example.test"),
                      dispatch(i, host="www.google.com"),
                      dispatch(i).replace("tcp:", "udp:"),
                      dispatch(i).replace("node-12", "direct"),
                      "[ep:extra] " + dispatch(i)):
            w.feed(route, 0)
            assert w.feed(failure(i), 1) is None
        for reason in ("context canceled", "EOF", "context canceled > i/o timeout", "broken pipe"):
            w.feed(dispatch(i), 2)
            assert w.feed(failure(i, reason), 3) is None
        w.feed(dispatch(i), 4)
        assert w.feed(failure(i), 60) is None
    for i in range(20):
        w.feed(dispatch(i), 70 + 5*i)
        assert w.feed(failure(i), 70 + 5*i) is None
    for i in range(10):
        w.feed(dispatch(i, node=1 if i % 2 else 12), 200)
        assert w.feed(failure(i), 201) is None
    for i in range(w.MAX_PENDING + 15):
        w.feed(dispatch(i), 210)
    assert len(w._pending) == w.MAX_PENDING


@pytest.mark.asyncio
@pytest.mark.parametrize("results,degraded", [
    ([True, True], False),
    ([False, True, False, True], False),
    ([True, False, False, False], True),
    ([False, False, False, False], True),
])
async def test_two_independent_probes_repeated(monkeypatch, results, degraded):
    probe = AsyncMock(side_effect=[(v, None, "test") for v in results])
    monkeypatch.setattr(speedtest, "_reach_one", probe)
    monkeypatch.setattr(speedtest, "_live_socks_ready", AsyncMock(return_value=True))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    failures = await speedtest.live_probe_failures(12)
    assert failures == results.count(False)
    assert (failures >= 3) is degraded
    assert probe.await_count == len(results)
    assert len({c.args[2] for c in probe.await_args_list}) == 2
    assert all(c.args[0] == speedtest.SPEED_PROBE_PORT for c in probe.await_args_list)


@pytest.fixture
def circle(client, session, monkeypatch, tmp_path):
    session.add(Subscription(id=1, name="lab", url="https://example.test/sub"))
    for nid in [12, 13, 14]:
        session.add(Node(id=nid, name=f"Lab {nid}", address="192.0.2.1",
                         protocol="vless", port=443, enabled=True, subscription_id=1))
    session.add(NodeCircle(id=7, name="lab", enabled=True, node_ids="[12,13,14]",
                           mode="speed", subscription_ids="[1]"))
    session.add(Settings(key="active_node_id", value="12"))
    session.add(Settings(key="failover_enabled", value="true"))
    session.commit()
    monkeypatch.setattr(xray.XrayManager, "pid", property(lambda self: 123))
    probes = SimpleNamespace(
        pin=AsyncMock(return_value=True), event=AsyncMock(), confirm=AsyncMock(return_value=3),
        standby=AsyncMock(side_effect=[{"ok": False}, {"ok": True}]),
    )
    monkeypatch.setattr(xray_api, "balancer_is_pinned", probes.pin)
    monkeypatch.setattr(events, "record_event", probes.event)
    monkeypatch.setattr(CircleScheduler, "_seamless_rotate", AsyncMock(return_value=True))
    monkeypatch.setattr(speedtest, "live_probe_failures", probes.confirm)
    monkeypatch.setattr(speedtest, "reachability_check", probes.standby)
    monkeypatch.setattr(settings, "xray_config_path", str(tmp_path / "test.json"))
    # The suite's /bin/false exists only on Unix. Exercise the validation
    # path on every OS, replacing only the external Xray invocation.
    binary = tmp_path / "xray"
    binary.touch()
    monkeypatch.setattr(settings, "xray_binary", str(binary))
    probes.validate = AsyncMock(return_value=None)
    monkeypatch.setattr(config_gen, "test_file", probes.validate)
    return probes


def active(session):
    session.expire_all()
    return session.exec(select(Settings).where(Settings.key == "active_node_id")).one().value


@pytest.mark.asyncio
async def test_real_log_reader_wakes_health_loop_and_skips_failed_reserve(circle, session, monkeypatch):
    from app.api import system
    from sqlmodel.ext.asyncio.session import AsyncSession
    from app.database import get_async_engine

    async with AsyncSession(get_async_engine()) as s:
        await system._regenerate_and_write(s)
    circle.validate.assert_awaited_once()
    with open(settings.xray_config_path) as f:
        assert json.load(f)["log"]["loglevel"] == "info"
    hc = HealthChecker()
    monkeypatch.setattr("app.core.healthcheck.health_checker", hc)
    first_check = asyncio.Event()
    async def regular():
        first_check.set()
    monkeypatch.setattr(hc, "_check_active_node", regular)
    monkeypatch.setattr(hc, "_full_loop", AsyncMock())
    pushed, dns = AsyncMock(), AsyncMock()
    monkeypatch.setattr(xray, "_push_log", pushed)
    monkeypatch.setattr(xray, "_maybe_process_dns", dns)
    stream = asyncio.StreamReader()
    for i in range(6):
        stream.feed_data(f"{dispatch(i)}\n{failure(i)}\n".encode())
    stream.feed_data(b"2026/12/16 12:34:56.100112 [Info] app/dns: secret.example.test\n")
    stream.feed_data(b"ordinary access line\n")
    stream.feed_eof()
    manager = xray.XrayManager()
    manager._process = Mock(pid=123, stdout=stream, returncode=0)
    hc.start()
    try:
        await asyncio.wait_for(first_check.wait(), 2)
        await manager._read_logs()
        async with asyncio.timeout(5):
            while not any(c.kwargs["category"] == "failover.via_circle" for c in circle.event.await_args_list):
                await asyncio.sleep(.02)
        assert active(session) == "14"
        circle.confirm.assert_awaited_once_with(12)
        assert circle.standby.await_count == 2
        pushed.assert_awaited_once_with("ordinary access line")
        dns.assert_awaited_once_with("ordinary access line")
        assert "example.test" not in str(circle.event.await_args_list)
    finally:
        tasks = [task for task in (hc._task, hc._full_task) if task is not None]
        hc.stop()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", [
    "disabled", "http_off", "stale", "old_process", "other_node", "wrong_pin", "best",
    "healthy", "timeout", "manual", "mode_change", "disabled_during_check",
])
async def test_burst_never_bypasses_operator_choice_or_checks(circle, session, monkeypatch, cause):
    hc = HealthChecker()
    pid = 123
    node = 12
    now = asyncio.get_running_loop().time()
    if cause == "disabled":
        session.exec(select(Settings).where(Settings.key == "failover_enabled")).one().value = "false"
    elif cause == "http_off":
        session.add(Settings(key="circle_http_probe", value="false"))
    elif cause == "stale":
        now -= 20
    elif cause == "old_process":
        pid = 100
    elif cause == "other_node":
        node = 13
    elif cause == "wrong_pin":
        circle.pin.return_value = False
    elif cause == "best":
        session.get(NodeCircle, 7).mode = "best"
    elif cause == "healthy":
        circle.confirm.return_value = 2
    elif cause == "timeout":
        circle.confirm.side_effect = asyncio.TimeoutError()
    else:
        async def change(_):
            if cause == "manual":
                session.exec(select(Settings).where(Settings.key == "active_node_id")).one().value = "13"
            elif cause == "mode_change":
                session.get(NodeCircle, 7).mode = "best"
            else:
                session.exec(select(Settings).where(Settings.key == "failover_enabled")).one().value = "false"
            session.commit()
            return 3
        circle.confirm.side_effect = change
    session.commit()
    burst = FailureBurst(node, 6, 3, now)
    await hc._check_burst(pid, burst)
    await hc._check_burst(pid, burst)
    assert active(session) == ("13" if cause == "manual" else "12")
    circle.standby.assert_not_awaited()
    assert circle.confirm.await_count == int(cause in {
        "healthy", "timeout", "manual", "mode_change", "disabled_during_check",
    })


@pytest.mark.asyncio
@pytest.mark.parametrize("level,effective,private,watch", [
    ("warning", "info", True, True), ("info", "info", False, True),
    ("debug", "debug", False, True), ("error", "error", True, False),
    ("none", "none", True, False),
])
async def test_user_log_level_and_monitor_are_independent(circle, session, level, effective, private, watch):
    from app.api import system
    from sqlmodel.ext.asyncio.session import AsyncSession
    from app.database import get_async_engine
    session.add(Settings(key="log_level", value=level))
    session.commit()
    async with AsyncSession(get_async_engine()) as s:
        await system._regenerate_and_write(s)
        assert await system._get_setting(s, "log_level") == level
    with open(settings.xray_config_path) as f:
        assert json.load(f)["log"]["loglevel"] == effective
    filtered, window = await xray._log_policy()
    assert filtered == private
    assert bool(window) == watch


def test_toggle_keeps_passive_counting_without_restarting_xray(
    circle, client, session, admin_user, auth_headers, monkeypatch,
):
    reload_xray = AsyncMock()
    monkeypatch.setattr(xray.XrayManager, "reload", reload_xray)
    monkeypatch.setattr(xray.XrayManager, "is_running", property(lambda self: True))
    def toggle(value):
        response = client.patch("/api/system/settings", headers=auth_headers, json={"failover_enabled": value})
        assert response.status_code == 204
    toggle(True)
    reload_xray.assert_not_awaited()
    toggle(False)
    reload_xray.assert_not_awaited()
    session.get(NodeCircle, 7).mode = "best"
    session.commit()
    toggle(True)
    reload_xray.assert_not_awaited()
    response = client.patch("/api/system/settings", headers=auth_headers, json={"log_level": "error"})
    assert response.status_code == 204
    reload_xray.assert_awaited_once()
    with open(settings.xray_config_path) as f:
        assert json.load(f)["log"]["loglevel"] == "error"


def test_rejected_log_level_change_preserves_live_config(circle, client, auth_headers, monkeypatch):
    live = Path(settings.xray_config_path)
    previous = b'{"log":{"loglevel":"warning"}}'
    live.write_bytes(previous)
    circle.validate.return_value = "configuration rejected"
    reload_xray = AsyncMock()
    monkeypatch.setattr(xray.XrayManager, "reload", reload_xray)
    monkeypatch.setattr(xray.XrayManager, "is_running", property(lambda self: True))

    client.patch("/api/system/settings", headers=auth_headers, json={"log_level": "error"})

    circle.validate.assert_awaited_once()
    reload_xray.assert_not_awaited()
    assert live.read_bytes() == previous
