"""Subscription ranking and emergency rotation under realistic failures."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlmodel import select

from app.core import speedtest
from app.core.circle_scheduler import circle_scheduler as scheduler
from app.core.healthcheck import HealthChecker
from app.models import Node, NodeCircle, ProxyEndpoint, Settings, Subscription


@pytest.fixture
def pool(client, session, monkeypatch):
    sub = Subscription(name="test pool", url="https://example.test/sub")
    session.add(sub)
    session.flush()
    nodes = []
    for i, speed in enumerate([111, 89, 87, 86, 75, 73, 68, 51, 40, None]):
        node = Node(
            name=f"Node {i}", address=f"192.0.2.{i+1}", protocol="vless", port=443,
            uuid="u", enabled=True, subscription_id=sub.id, is_online=True,
            speed_mbps=speed, speed_max_mbps=150+i, latency_ms=110-i,
            speed_tested_at=datetime.now(timezone.utc),
        )
        nodes.append(node)
        session.add(node)
    session.flush()
    circle = NodeCircle(
        name="Subscription circle", mode="speed", enabled=True,
        subscription_ids=json.dumps([sub.id]), node_ids=json.dumps([n.id for n in nodes]),
        min_speed_mbps=50, max_latency_ms=1500, interval_min=10, interval_max=25,
        rotate_when_healthy=True, current_index=1,  # Deliberately behind a manual switch.
    )
    session.add(circle)
    session.add(Settings(key="active_node_id", value=str(nodes[0].id)))
    session.add(Settings(key="failover_enabled", value="true"))
    session.commit()
    # Patch the class so teardown cannot leave a bound method on the
    # singleton that shadows later tests' class-level replacements.
    monkeypatch.setattr(type(scheduler), "_seamless_rotate", AsyncMock(return_value=True))
    monkeypatch.setattr(speedtest, "speedtest_node", AsyncMock(side_effect=AssertionError))
    return circle.id, [n.id for n in nodes]


def active(session):
    session.expire_all()
    return int(session.exec(select(Settings).where(Settings.key == "active_node_id")).one().value)


def test_api_requires_link_and_exposes_only_eligible_top(pool, session, client, admin_user, auth_headers):
    cid, ids = pool
    assert client.post("/api/nodecircle", headers=auth_headers, json={
        "mode": "speed", "name": "unlinked", "node_ids": ids,
    }).status_code == 422
    assert client.patch(f"/api/nodecircle/{cid}", headers=auth_headers, json={
        "subscription_ids": [],
    }).status_code == 422
    circle = session.get(NodeCircle, cid)
    circle.excluded_countries = '["GB"]'
    session.get(Node, ids[1]).country = "GB"
    session.get(Node, ids[2]).speed_tested_at = datetime.now(timezone.utc) - timedelta(days=2)
    session.get(Node, ids[3]).subscription_id = None
    session.get(Node, ids[4]).latency_ms = 2000
    session.get(Node, ids[5]).enabled = False
    session.add(ProxyEndpoint(name="busy", node_id=ids[6], socks_port=1081, mode="global"))
    session.commit()
    r = client.get("/api/nodecircle", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()[0]["speed_top"] == [[ids[7], 51], [ids[9], None], [ids[2], None]]
    circle.excluded_name_parts = '["video-cdn"]'
    session.get(Node, ids[7]).name = "NL Video-CDN-3"
    session.commit()
    r = client.get("/api/nodecircle", headers=auth_headers)
    assert r.json()[0]["speed_top"] == [[ids[9], None], [ids[2], None]]


@pytest.mark.asyncio
async def test_live_outage_uses_next_verified_node_after_three_fresh_failures(pool, session, monkeypatch):
    from app.core.connection_history import ConnectionHistory
    history = ConnectionHistory()
    monkeypatch.setattr("app.core.connection_history.connection_history", history)
    monkeypatch.setattr("app.core.healthcheck.connection_history", history)
    cid, ids = pool
    hc = HealthChecker()
    monkeypatch.setattr(hc, "_probe_node", AsyncMock(return_value={"is_online": True, "latency_ms": 80}))
    live = AsyncMock(side_effect=[False, True, False, False, False])
    monkeypatch.setattr(speedtest, "live_traffic_ok", live)
    verify = AsyncMock(side_effect=[
        {"ok": False, "detail": "google: timeout"}, {"ok": False, "detail": "xray failed"}, {"ok": True},
    ])
    monkeypatch.setattr(speedtest, "reachability_check", verify)
    intervals = [await hc._check_active_node() for _ in range(4)]
    assert intervals == [4, 6, 4, 4]
    assert active(session) == ids[0]
    await hc._check_active_node()
    assert live.await_count == 5
    marker = history.live(None)["last_switch"]
    assert marker["reason"] == "failover" and marker["cause"] == "internet"
    assert marker["failed_checks"] == 3 and marker["errors"] == 0
    assert len(history._checks) == 4
    assert [call.args[0].id for call in verify.await_args_list] == ids[1:4]
    assert all(call.kwargs == {"quick": True} for call in verify.await_args_list)
    assert active(session) == ids[3]
    assert session.get(NodeCircle, cid).current_index == 3
    assert isinstance(scheduler._seamless_rotate, AsyncMock)
    scheduler._seamless_rotate.assert_awaited_once_with(ids[0], ids[3])
    assert isinstance(speedtest.speedtest_node, AsyncMock)
    speedtest.speedtest_node.assert_not_awaited()


@pytest.mark.asyncio
async def test_all_dead_advances_next_batch_without_port_only_fallback(pool, session, monkeypatch):
    cid, ids = pool
    verify = AsyncMock(return_value={"ok": False, "detail": "cloudflare: timeout"})
    monkeypatch.setattr(speedtest, "reachability_check", verify)
    session.add(Settings(key="failover_node_ids", value=json.dumps([ids[9]])))
    session.commit()
    hc = HealthChecker()
    await hc._failover(ids[0])
    assert verify.await_count == 5
    assert active(session) == ids[0]
    assert isinstance(scheduler._seamless_rotate, AsyncMock)
    scheduler._seamless_rotate.assert_not_awaited()
    verify.return_value = {"ok": True}
    await hc._failover(ids[0])
    assert active(session) == ids[6]
    assert session.get(NodeCircle, cid).current_index == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["active", "disabled", "unlinked", "settings", "removed", "assigned", "name_rule"])
async def test_probe_does_not_override_concurrent_edits(pool, session, monkeypatch, change):
    cid, ids = pool

    async def probe(node, **kwargs):
        if change == "active":
            session.exec(select(Settings).where(Settings.key == "active_node_id")).one().value = str(ids[4])
        elif change == "disabled":
            session.get(Node, node.id).enabled = False
        elif change == "unlinked":
            session.get(NodeCircle, cid).subscription_ids = "[]"
        elif change == "settings":
            session.exec(select(Settings).where(Settings.key == "failover_enabled")).one().value = "false"
        elif change == "removed":
            session.get(NodeCircle, cid).node_ids = json.dumps(ids[2:])
        elif change == "name_rule":
            session.get(NodeCircle, cid).excluded_name_parts = '["Node 1"]'
        else:
            session.add(ProxyEndpoint(name="busy", node_id=node.id, socks_port=1081, mode="global"))
        session.commit()
        return {"ok": True}

    monkeypatch.setattr(speedtest, "reachability_check", probe)
    assert not await scheduler.rotate_circle(cid, failed_id=ids[0])
    assert active(session) == ids[4 if change == "active" else 0]
    assert isinstance(scheduler._seamless_rotate, AsyncMock)
    scheduler._seamless_rotate.assert_not_awaited()


@pytest.mark.asyncio
async def test_scheduled_rotation_and_disabled_probe(pool, session, monkeypatch):
    cid, ids = pool
    verify = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(speedtest, "reachability_check", verify)
    assert await scheduler.rotate_circle(cid, from_scheduler=True)
    assert active(session) == ids[1]
    session.add(Settings(key="circle_http_probe", value="false"))
    session.commit()
    assert not await scheduler.rotate_circle(cid)
    assert active(session) == ids[1]
    verify.assert_awaited_once()


@pytest.mark.asyncio
async def test_disabled_failover_does_not_accumulate_failures(pool, session, monkeypatch):
    _, ids = pool
    hc = HealthChecker()
    switch = AsyncMock()
    monkeypatch.setattr(hc, "_failover", switch)
    monkeypatch.setattr(hc, "_probe_node", AsyncMock(return_value={"is_online": False, "latency_ms": None}))
    check = AsyncMock(return_value=False)
    monkeypatch.setattr(speedtest, "live_traffic_ok", check)
    flag = session.exec(select(Settings).where(Settings.key == "failover_enabled")).one()
    flag.value = "false"
    session.commit()
    for _ in range(3):
        await hc._check_active_node()
    check.assert_not_awaited()
    flag.value = "true"
    session.commit()
    await hc._check_active_node()
    check.assert_awaited_once_with(ids[0])
    switch.assert_not_awaited()


@pytest.mark.asyncio
async def test_live_check_is_lightweight_and_does_not_start_a_parallel_tunnel(monkeypatch):
    ready = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(speedtest, "_live_socks_ready", ready)
    gate = AsyncMock(return_value=(True, 123, "google"))
    monkeypatch.setattr(speedtest, "_reach_one", gate)
    assert await speedtest.live_traffic_ok(1) is None
    assert await speedtest.live_traffic_ok(1) is True
    gate.assert_awaited_once_with(speedtest.SPEED_PROBE_PORT, *speedtest._REACH_TARGETS[0])


@pytest.mark.asyncio
async def test_live_check_stalled_primary_does_not_hide_working_backup(monkeypatch):
    monkeypatch.setattr(speedtest, "_live_socks_ready", AsyncMock(return_value=True))
    cancelled = asyncio.Event()

    async def reach(port, label, url):
        if label == speedtest._REACH_TARGETS[0][0]:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        return True, 50, label

    monkeypatch.setattr(speedtest, "_reach_one", reach)
    assert await asyncio.wait_for(speedtest.live_traffic_ok(1), timeout=3)
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_live_latency_timeout_cannot_overrule_successful_tunnel(pool, session, monkeypatch):
    _, ids = pool
    hc = HealthChecker()
    monkeypatch.setattr("app.core.healthcheck._LIVE_TIMEOUT", 0.1)

    async def stalled(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(hc, "_probe_node", stalled)
    monkeypatch.setattr(speedtest, "live_traffic_ok", AsyncMock(return_value=True))
    assert await asyncio.wait_for(hc._check_active_node(), 2) == 6
    session.expire_all()
    assert session.get(Node, ids[0]).is_online
    assert hc._fail_counts[ids[0]] == 0


@pytest.mark.asyncio
async def test_live_checks_run_together_and_back_off_without_reserve(pool, monkeypatch):
    _, ids = pool
    hc = HealthChecker()
    started = asyncio.Event()

    async def port(*a, **kw):
        await asyncio.wait_for(started.wait(), 1)
        return {"is_online": True, "latency_ms": 5}

    async def tunnel(node_id):
        started.set()
        return False

    monkeypatch.setattr(hc, "_probe_node", port)
    monkeypatch.setattr(speedtest, "live_traffic_ok", tunnel)
    switch = AsyncMock()
    monkeypatch.setattr(hc, "_failover", switch)
    assert [await hc._check_active_node() for _ in range(3)] == [4, 4, None]
    switch.assert_awaited_once_with(ids[0], cause="internet", failed_checks=3)


@pytest.mark.asyncio
async def test_stalled_https_over_live_tcp_requires_three_consecutive_failures(pool, session, monkeypatch):
    _, ids = pool
    hc = HealthChecker()
    monkeypatch.setattr(hc, "_probe_node", AsyncMock(side_effect=lambda *a, **k: {"is_online": True, "latency_ms": 5}))
    probe = AsyncMock(side_effect=[False, False, True, False, asyncio.TimeoutError(), False])
    monkeypatch.setattr(speedtest, "live_traffic_ok", probe)
    monkeypatch.setattr(speedtest, "reachability_check", AsyncMock(return_value={"ok": True}))
    for _ in range(5):
        await hc._check_active_node()
        assert active(session) == ids[0]
    await hc._check_active_node()
    assert active(session) == ids[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("manual", [False, True])
async def test_unconfirmed_switch_never_reports_success_or_overwrites_manual_choice(pool, session, monkeypatch, manual):
    from app.core import events
    cid, ids = pool
    monkeypatch.setattr(speedtest, "reachability_check", AsyncMock(return_value={"ok": True}))
    recorded = AsyncMock()
    monkeypatch.setattr(events, "record_event", recorded)

    async def reject(prev, target):
        if manual:
            session.exec(select(Settings).where(Settings.key == "active_node_id")).one().value = str(ids[4])
            session.commit()
        return False

    monkeypatch.setattr(type(scheduler), "_seamless_rotate", staticmethod(reject))
    assert not await scheduler.rotate_circle(cid, failed_id=ids[0])
    assert active(session) == (ids[4] if manual else ids[0])
    if not manual:
        assert session.get(NodeCircle, cid).last_rotated is None
    categories = [call.kwargs["category"] for call in recorded.await_args_list]
    assert "circle.rotated" not in categories
    assert "circle.apply_failed" in categories


def test_edits_reload_only_if_active_members_change(pool, session, client, admin_user, auth_headers, monkeypatch):
    from app.core import dataplane
    from app.core.xray import XrayManager
    from app.api import system
    cid, ids = pool
    write, dispatch = AsyncMock(), AsyncMock()
    monkeypatch.setattr(XrayManager, "is_running", property(lambda self: True))
    monkeypatch.setattr(system, "_regenerate_and_write", write)
    monkeypatch.setattr(dataplane, "dispatch_dataplane", dispatch)
    path = f"/api/nodecircle/{cid}"
    assert client.patch(path, json={"name": "new"}, headers=auth_headers).status_code == 200
    dispatch.assert_not_awaited()
    result = client.patch(path, json={"excluded_name_parts": ["Node 7"]}, headers=auth_headers)
    assert result.status_code == 200 and ids[7] not in result.json()["node_ids"]
    write.assert_awaited_once()
    dispatch.assert_awaited_once()
    assert dispatch.await_args.args[1] == "reload"
