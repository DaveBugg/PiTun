"""Traffic counters, retention, privacy and verified switch markers."""
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.config import settings
from app.database import get_async_engine
from app.core import connection_history as history, xray, xray_api
from app.core.xray_failures import XrayFailureWindow
from app.models import ConnectionBucket, ConnectionCheckFailure, ConnectionSwitch


@pytest.fixture
def counters(client, monkeypatch):
    state = history.ConnectionHistory()
    clock = SimpleNamespace(now=1800000001)
    monkeypatch.setattr(history, "connection_history", state)
    monkeypatch.setattr(history, "time", SimpleNamespace(time=lambda: clock.now))
    monkeypatch.setattr(xray.XrayManager, "pid", property(lambda self: 123))
    state.monitor_pid = 123
    return state, clock


def test_api_is_authenticated_and_returns_one_shared_snapshot(counters, client, auth_headers):
    state, clock = counters
    state.observe(4, False)
    state.observe(5, False)
    state.observe(5, True)
    state.phase(5, "checking")
    url = "/api/system/connections/"
    for endpoint in ("live", "history"):
        assert client.get(url + endpoint).status_code in (401, 403)
    assert client.get(url + "history?period=10y", headers=auth_headers).status_code == 422
    assert client.get(url + "history?node_id=-1", headers=auth_headers).status_code == 422
    snapshot = client.get(url + "live", headers=auth_headers).json()
    assert snapshot["state"] == "running"
    assert snapshot["nodes"]["4"] == {"attempts": 1, "errors": [0] * 15}
    assert snapshot["nodes"]["5"]["errors"] == [0] * 14 + [1]
    assert snapshot["phase"] == {"node_id": 5, "state": "checking"}
    assert state.live(None)["state"] == "stopped"
    assert state.live(124)["state"] == "disabled"
    clock.now += 15
    assert state.live(123)["nodes"] == {}
    data = client.get(url + "history?node_id=5&period=15m", headers=auth_headers).json()
    assert data["points"][-4] == {"attempts": 1, "errors": 1}
    assert sum(p["errors"] for p in data["points"]) == 1


@pytest.mark.asyncio
async def test_counters_survive_restart_and_include_failures_during_cooldown(counters, session):
    state, clock = counters
    monitor = XrayFailureWindow({"probe.example.test"}, state.observe)
    alarms = []
    for i in range(13):
        host = f"host-{i}.example.test" if i < 12 else "probe.example.test"
        prefix = f"2026/12/16 12:00:11.111111 [Info] [{i}] "
        monitor.feed(prefix + f"app/dispatcher: taking detour [node-22] for [tcp:{host}:443]", i)
        alarm = monitor.feed(prefix + "app/proxyman/outbound: failed to process outbound traffic > failed to dial", i)
        if alarm:
            alarms.append(alarm)
        if i == 6:
            await state.flush()
    assert len(alarms) == 1
    assert state.live(123)["nodes"][22] == {"attempts": 12, "errors": [0] * 14 + [12]}
    state.switched(22, 23, "failover")
    state.observe(23, False)
    await state.flush()
    await state.flush()
    clock.now += 300
    restored = history.ConnectionHistory()
    async with AsyncSession(get_async_engine()) as s:
        for period, (step, size) in history.PERIODS.items():
            result = await restored.history(s, period, None)
            assert result["step"] == step
            assert len(result["points"]) == size
            assert sum(p["attempts"] for p in result["points"]) == 13
            assert sum(p["errors"] for p in result["points"]) == 12
            assert result["switches"] == [dict(ts=clock.now-300, previous_id=22, next_id=23, reason="failover", errors=12)]
            assert "example.test" not in json.dumps(result)
            single = await restored.history(s, period, 23)
            assert sum(p["errors"] for p in single["points"]) == 0
            assert single["switches"] == result["switches"]
            assert not (await restored.history(s, period, 24))["switches"]
    assert len(session.exec(select(ConnectionBucket)).all()) == 4


@pytest.mark.asyncio
async def test_retention_and_staged_writes(counters, session, monkeypatch):
    state, clock = counters
    state.observe(1, True)
    state.switched(1, 2, "manual")
    original = AsyncSession.commit
    async def concurrent_commit(s):
        state.observe(1, True)
        await original(s)
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", concurrent_commit)
        await state.flush()
    async with AsyncSession(get_async_engine()) as s:
        result = await state.history(s, "15m", 1)
        assert result["points"][-1]["errors"] == 2
    await state.flush()
    clock.now += 1200
    await state.flush()
    rows = session.exec(select(ConnectionBucket)).all()
    assert [(row.resolution, row.errors) for row in rows] == [(60, 2)]
    clock.now += history.WEEK
    await state.flush()
    assert not session.exec(select(ConnectionBucket)).all()
    assert not session.exec(select(ConnectionSwitch)).all()


@pytest.mark.asyncio
async def test_retry_after_disk_error_and_final_flush(counters, session, monkeypatch):
    state, _ = counters
    state.observe(1, False)
    state.switched(1, 2, "scheduled")
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", AsyncMock(side_effect=RuntimeError("busy")))
        with pytest.raises(RuntimeError):
            await state.flush()
    state.start()
    await state.stop()
    assert len(session.exec(select(ConnectionSwitch)).all()) == 1
    assert [b.attempts for b in session.exec(select(ConnectionBucket)).all()] == [1, 1]


@pytest.mark.asyncio
async def test_avoid_phantom_marks_and_remember_failures_before_checks(counters, tmp_path, monkeypatch):
    state, clock = counters
    config = tmp_path / "test.json"
    monkeypatch.setattr(settings, "xray_config_path", str(config))
    config.write_text(json.dumps({"routing": {"rules": [
        {"inboundTag": ["speed-probe"], "balancerTag": "circle-1"},
    ]}}))
    pin = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(xray_api, "balancer_is_pinned", pin)
    await state.after_reload(123, 1, 2, "manual")
    await state.after_reload(122, 1, 2, "manual")
    assert state.live(123)["last_switch"] is None
    await state.after_reload(122, 1, 2, "manual")
    assert state.live(123)["last_switch"]["next_id"] == 2
    state.phase(2, "reserve", errors=9)
    clock.now += 20
    state.switched(2, 3, "failover")
    assert state.live(123)["last_switch"]["errors"] == 9
    assert state.live(123)["phase"] is None


@pytest.mark.asyncio
async def test_failed_checks_are_separate_durable_and_scoped(counters, session):
    from datetime import datetime
    state, clock = counters
    state.failed_check(4, "internet")
    state.failed_check(4, "internet")
    state.failed_check(9, "burst", 3)
    state.phase(9, "reserve", cause="burst", failed_checks=3, errors=6)
    state.switched(9, 10, "failover")
    state.switched(10, 4, "scheduled")
    async with AsyncSession(get_async_engine()) as s:
        before = await state.history(s, "1h", None)
        assert [row["failures"] for row in before["checks"]] == [2, 3]
        assert all(p == {"attempts": 0, "errors": 0} for p in before["points"])
        assert "cause" not in before["switches"][0]
        assert before["switches"][1]["failed_checks"] == 3
        assert before["switches"][1]["cause"] == "burst"
    await state.flush()
    restored = history.ConnectionHistory()
    async with AsyncSession(get_async_engine()) as s:
        assert await restored.history(s, "1h", None) == before
        for period in history.PERIODS:
            data = await restored.history(s, period, 4)
            assert data["checks"] == [dict(
                ts=clock.now - clock.now % data["step"], node_id=4, cause="internet", failures=2,
            )]
            assert not (await restored.history(s, period, None, endpoint=(9, datetime.now())))["checks"]
    clock.now += history.WEEK + 1
    await restored.flush()
    assert not session.exec(select(ConnectionCheckFailure)).all()


def test_history_migration_preserves_existing_data(tmp_path, monkeypatch):
    import alembic.command as command
    from alembic.config import Config
    from contextlib import closing

    path = tmp_path / "history.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE node (id INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO node VALUES (7)")
    command.stamp(cfg, "039")
    command.upgrade(cfg, "040")
    with closing(sqlite3.connect(path)) as db, db:
        assert {r[1] for r in db.execute("PRAGMA table_info(connectionbucket)")} == {
            "resolution", "ts", "node_id", "attempts", "errors",
        }
        assert db.execute("select count(*) from connectionswitch").fetchone() == (0,)
        db.execute("insert into connectionswitch values (1, 120, 4, 5, 'failover', 0)")
    command.upgrade(cfg, "044")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("select reason,cause,failed_checks from connectionswitch").fetchone() == (
            "failover", None, None)
        assert db.execute("select count(*) from connectioncheckfailure").fetchone() == (0,)
    command.downgrade(cfg, "040")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("select * from connectionswitch").fetchone() == (1, 120, 4, 5, "failover", 0)
    command.downgrade(cfg, "039")
    with closing(sqlite3.connect(path)) as db, db:
        assert not db.execute("PRAGMA table_info(connectionbucket)").fetchall()
        assert db.execute("SELECT id FROM node").fetchone() == (7,)
