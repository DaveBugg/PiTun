"""Independent Xray session namespaces, counters, switch triggers and retention."""
import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import connection_history as ch, endpoint_manager as em, healthcheck, xray
from app.database import get_async_engine
from app.models import ConnectionBucket, EndpointConnectionBucket, ProxyEndpoint

STAMP = datetime(2026, 1, 1)


def process(pid, *lines):
    async def stream():
        for line in lines:
            await asyncio.sleep(0)
            yield (line + "\n").encode()
    return cast(asyncio.subprocess.Process, SimpleNamespace(pid=pid, stdout=stream(), returncode=None))


def extra(eid, *lines):
    proc = em.EndpointProcess(eid, f"extra-{eid}")
    proc.key = (eid, STAMP)
    proc._process = process(1000 + eid, *lines)
    proc._configure_observer()
    return proc


def route(sid):
    return (f"2026/01/01 00:01:01 [Info] [{sid}] app/dispatcher: taking detour "
            f"[node-5] for [tcp:host-{sid}.example.test:443]")


def fail(sid):
    return (f"2026/01/01 00:01:01 [Info] [{sid}] app/proxyman/outbound: "
            "failed to process outbound traffic > connection refused")


def total(data):
    return [sum(p[name] for p in data["points"]) for name in ("attempts", "errors")]


@pytest.fixture
def clock(client, monkeypatch):
    stamp = SimpleNamespace(now=1800000001)
    monkeypatch.setattr(ch, "time", SimpleNamespace(time=lambda: stamp.now))
    return stamp


@pytest.mark.asyncio
async def test_same_node_and_session_never_cross_processes_or_trigger_main_failover(clock, monkeypatch):
    state = ch.connection_history
    report, publish = Mock(), AsyncMock()
    monkeypatch.setattr(healthcheck.HealthChecker, "report_burst", report)
    monkeypatch.setattr(xray, "_push_log", publish)
    main = xray.XrayManager()
    main._process = process(100, *(route(i) for i in range(10)), fail(0))
    broken = extra(1, *(line for i in range(10) for line in (route(i), fail(i))),
                   "2026/01/01 00:01:01 [Warning] still visible")
    clean = extra(2, *(fail(i) for i in range(10)), route(0))
    reload = AsyncMock()
    monkeypatch.setattr(xray.XrayManager, "reload", reload)
    restart = AsyncMock()
    monkeypatch.setattr(em.EndpointProcess, "restart", restart)
    assert broken._process and clean._process and broken.key and clean.key
    await asyncio.gather(main._read_logs(), broken._read_logs(broken._process), clean._read_logs(clean._process))
    report.assert_not_called()
    restart.assert_not_awaited()
    reload.assert_not_awaited()
    publish.assert_awaited_once()
    assert publish.await_args and publish.await_args.args[0].startswith("[ep:extra-1] ")
    assert not state.live(100)["phase"]
    assert sum(state.live(100)["nodes"][5]["errors"]) == 1
    assert sum(state.endpoint_nodes(broken.key, clock.now)[5]["errors"]) == 10
    assert sum(state.endpoint_nodes(clean.key, clock.now)[5]["errors"]) == 0
    main._process = process(200, *(line for i in range(6) for line in (route(i), fail(i))))
    await main._read_logs()
    report.assert_called_once()
    assert report.call_args and report.call_args.args[0] == 200
    restart.assert_not_awaited()
    assert sum(state.endpoint_nodes(broken.key, clock.now)[5]["errors"]) == 10


@pytest.mark.asyncio
async def test_replaced_reader_cannot_consume_or_disable_new_observer(clock):
    ep = extra(1, route(1), fail(1))
    old = ep._process
    assert old and ep._observer and ep.key
    ep._observer.feed(route(3), 0)
    ep._process = process(2001, fail(3), route(9))
    ep._configure_observer()
    current = ep._observer
    await ep._read_logs(old)
    assert ep._observer is current
    await ep._read_logs(ep._process)
    assert ch.connection_history.endpoint_nodes(ep.key, clock.now)[5] == {"attempts": 2, "errors": [0] * 15}
    assert ch.connection_history.live(None)["nodes"] == {}


@pytest.mark.asyncio
async def test_main_and_two_endpoints_keep_separate_history_after_flush_and_id_reuse(clock, session, monkeypatch):
    state = ch.connection_history
    first, second = (1, STAMP), (2, STAMP)
    state.observe(5, False)
    state.switched(5, 6, "manual")
    state.phase(6, "checking")
    for key in (first, second):
        state.observe_endpoint(key, 5, False)
    state.observe_endpoint(first, 5, True)
    state.observe_endpoint(second, 7, False)
    async with AsyncSession(get_async_engine()) as s:
        assert total(await state.history(s, "15m", None, endpoint=first)) == [1, 1]
        assert total(await state.history(s, "15m", None)) == [1, 0]
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", AsyncMock(side_effect=RuntimeError("busy")))
        with pytest.raises(RuntimeError):
            await state.flush()
    await state.flush()
    await state.flush()
    reloaded = ch.ConnectionHistory()
    async with AsyncSession(get_async_engine()) as s:
        for period in ch.PERIODS:
            main = await reloaded.history(s, period, None)
            assert total(main) == [1, 0] and len(main["switches"]) == 1
            broken = await reloaded.history(s, period, None, endpoint=first)
            assert total(broken) == [1, 1] and broken["switches"] == []
            assert total(await reloaded.history(s, period, None, endpoint=second)) == [2, 0]
            assert total(await reloaded.history(s, period, 5, endpoint=second)) == [1, 0]
            reused = (1, STAMP + timedelta(microseconds=1))
            assert total(await reloaded.history(s, period, None, endpoint=reused)) == [0, 0]
    assert len(session.exec(select(ConnectionBucket)).all()) == 2
    assert len(session.exec(select(EndpointConnectionBucket)).all()) == 6
    clock.now += 1200
    await state.flush()
    assert len(session.exec(select(EndpointConnectionBucket)).all()) == 3
    clock.now += ch.WEEK
    await state.flush()
    assert session.exec(select(EndpointConnectionBucket)).all() == []


def test_endpoint_history_api_is_authenticated_and_works_with_main_stopped(clock, session, client, auth_headers, monkeypatch):
    state = ch.connection_history
    proc = extra(1)
    assert proc.key
    session.add(ProxyEndpoint(id=1, name="lab", socks_port=1081, created_at=STAMP))
    session.commit()
    monkeypatch.setattr(em.endpoint_manager, "_procs", {1: proc})
    state.observe_endpoint(proc.key, 5, False)
    state.observe_endpoint(proc.key, 5, True)
    state.phase(5, "reserve")
    state.switched(5, 6, "failover")
    url = "/api/endpoints/1/connections/history"
    assert client.get(url).status_code in (401, 403)
    assert client.get(url.replace("/1/", "/2/"), headers=auth_headers).status_code == 404
    assert client.get(url + "?period=12h", headers=auth_headers).status_code == 422
    live = client.get("/api/system/connections/live", headers=auth_headers).json()
    assert live["state"] == "stopped" and live["nodes"] == {}
    ep = live["endpoints"]["1"]
    assert set(ep) == {"pid", "state", "nodes"}
    assert ep["state"] == "running" and sum(ep["nodes"]["5"]["errors"]) == 1
    em.endpoint_manager.set_log_visibility("none")
    assert em.endpoint_manager.live(clock.now)[1]["state"] == "disabled"
    assert proc.pid == 1001
    em.endpoint_manager.set_log_visibility("warning")
    assert em.endpoint_manager.live(clock.now)[1]["state"] == "running"
    result = client.get(url + "?period=24h", headers=auth_headers).json()
    assert total(result) == [1, 1] and result["switches"] == []
    assert total(client.get("/api/system/connections/history", headers=auth_headers).json()) == [0, 0]
    # Do not let the teardown attempt to stop a fake OS process.
    proc._process = None


def test_manual_restart_only_targets_requested_endpoint(client, session, auth_headers, monkeypatch):
    session.add(ProxyEndpoint(id=1, name="first", socks_port=1081, created_at=STAMP))
    session.commit()
    first, second = extra(1), extra(2)
    monkeypatch.setattr(em.endpoint_manager, "_procs", {1: first, 2: second})
    for proc in (first, second):
        monkeypatch.setattr(proc, "restart", AsyncMock())
    main_reload = AsyncMock()
    monkeypatch.setattr(xray.XrayManager, "reload", main_reload)
    config = {"log": {"loglevel": "warning"}}
    monkeypatch.setattr(em, "build_endpoint_config", AsyncMock(return_value=config))
    write = AsyncMock()
    monkeypatch.setattr(em, "write_endpoint_config", write)
    response = client.post("/api/endpoints/1/restart", headers=auth_headers)
    assert response.status_code == 200
    write.assert_awaited_once_with(1, {"log": {"loglevel": "info"}})
    assert first.log_level == "warning"
    first.restart.assert_awaited_once()
    second.restart.assert_not_awaited()
    main_reload.assert_not_awaited()
    first._process = second._process = None


@pytest.mark.asyncio
async def test_errored_sensor_does_not_stop_log_reader_or_other_endpoint(clock, monkeypatch):
    warn = "2026/01/01 00:01:01 [Warning] after failure"
    ep = extra(1, route(1), warn)
    other = extra(2)
    assert ep._observer and ep._process
    publish = AsyncMock()
    monkeypatch.setattr(xray, "_push_log", publish)
    monkeypatch.setattr(ep._observer, "feed", Mock(side_effect=ValueError("test")))
    await ep._read_logs(ep._process)
    publish.assert_awaited_once_with("[ep:extra-1] " + warn)
    assert other._observer is not None
    assert ep.is_running and other.is_running


def test_041_upgrade_downgrade_keeps_main_history(tmp_path, monkeypatch):
    import alembic.command as command
    from alembic.config import Config

    path = tmp_path / "counters.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.stamp(cfg, "039")
    command.upgrade(cfg, "040")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO connectionbucket VALUES (60, 120, 1, 4, 2)")
    command.upgrade(cfg, "041")
    with closing(sqlite3.connect(path)) as db, db:
        assert [r[1] for r in db.execute("PRAGMA table_info(endpointconnectionbucket)")] == [
            "endpoint_id", "endpoint_created_at", "resolution", "ts", "node_id", "attempts", "errors",
        ]
    command.downgrade(cfg, "040")
    with closing(sqlite3.connect(path)) as db, db:
        assert not db.execute("PRAGMA table_info(endpointconnectionbucket)").fetchall()
        assert db.execute("SELECT attempts, errors FROM connectionbucket").fetchone() == (4, 2)
