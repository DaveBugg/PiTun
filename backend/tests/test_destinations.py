"""The destination dashboard must never drive failover or infer hosts from DNS."""
import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from alembic import command
from alembic.config import Config
from sqlmodel import select

from app.core import destination_stats as stats, xray, healthcheck
from app.models import DestinationBucket, Node, RoutingRule, Settings
from tests.test_endpoint_connection_history import extra, process, STAMP
from tests.test_xray_failures import dispatch, failure, log

URL = "/api/domain-stats/destinations"


def event(sid, host, route="direct", proto="tcp", port=443):
    return log(sid, f"app/dispatcher: taking detour [{route}] for [{proto}:{host}:{port}]")


def enable(client, headers, on=True):
    assert client.put(URL, headers=headers, json={"enabled": on}).json() == {"enabled": on}


def read(client, headers, **params):
    client.portal.call(stats.destination_stats.flush)
    resp = client.get(URL, headers=headers, params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_opt_in_sources_and_concurrent_sessions(client, session, auth_headers, monkeypatch):
    assert client.get(URL).status_code in (401, 403)
    assert not read(client, auth_headers)["enabled"]
    observer = stats.DestinationObserver()
    observer.feed(dispatch(1), 0)
    assert not observer.pending
    enable(client, auth_headers)
    publish, burst = AsyncMock(), Mock()
    monkeypatch.setattr(xray, "_push_log", publish)
    monkeypatch.setattr(healthcheck.HealthChecker, "report_burst", burst)
    main = xray.XrayManager()
    access = "from tcp:192.0.2.3:1234 accepted tcp:192.0.2.4:443 [in -> node-5]"
    main._process = process(32, dispatch(1, 5, "A.example.test."), access,
                            dispatch(2, 6, "a.example.test"), failure(2), failure(2))
    broken = extra(1, dispatch(1, 5, "b.example.test"), failure(1))
    other = extra(2, failure(1))
    async def pump():
        await asyncio.gather(main._read_logs(), broken._read_logs(broken._process), other._read_logs(other._process))
    client.portal.call(pump)
    data = read(client, auth_headers)
    assert data["log_level_ok"] and (data["total"], data["attempts"], data["errors"]) == (1, 2, 1)
    item = data["items"][0]
    assert item["host"] == "a.example.test"
    assert [(p["route"], p["errors"]) for p in item["paths"]] == [("node-5", 0), ("node-6", 1)]
    assert read(client, auth_headers, route="node-5")["errors"] == 0
    ep = read(client, auth_headers, scope=stats.scope_id((1, STAMP)))
    assert ep["items"][0]["host"] == "b.example.test" and ep["errors"] == 1
    assert not read(client, auth_headers, scope=stats.scope_id((1, datetime(2026, 2, 1))))["items"]
    assert not read(client, auth_headers, scope=stats.scope_id((2, STAMP)))["items"]
    burst.assert_not_called()
    publish.assert_awaited_once_with(access)


def test_exact_filters_late_errors_search_and_rules_without_dns(client, session, auth_headers):
    session.add(Node(name="One", protocol="vless", address="edge.example.test", port=443))
    session.add(Node(name="Two", protocol="vless", address="192.0.2.7", port=443))
    session.commit()
    enable(client, auth_headers)
    observer = stats.DestinationObserver()
    for i, host in enumerate(["edge.example.test", "192.0.2.7", "site.edge.example.test"]):
        observer.feed(dispatch(i, 1, host), 1)
    observer.feed(event(3, "[2001:db8::1]", proto="udp"), 2)
    observer.feed(event(4, "deny.example.test", route="block"), 2)
    data = read(client, auth_headers)
    assert data["total"] == 3 and data["attempts"] == 3
    assert next(r for r in data["routes"] if r["tag"] == "node-1")["name"] == "One"
    observer.feed(failure(2), 3)
    observer.feed(failure(4), 3)
    observer.feed(event(5, "[2001:db8::1]", proto="udp"), 3)
    result = read(client, auth_headers, q="EDGE", sort="errors")
    assert result["total"] == 1 and result["errors"] == 1
    assert result["items"][0]["host"] == "site.edge.example.test"
    ip = read(client, auth_headers, limit=1)
    assert ip["items"][0]["host"] == "2001:db8::1"
    assert ip["items"][0]["attempts"] == 2 and ip["items"][0]["is_ip"]
    assert ip["items"][0]["paths"][0]["network"] == "udp"
    assert read(client, auth_headers, offset=1, limit=1, sort="errors")["items"][0]["errors"] == 0
    assert read(client, auth_headers, q="%")["total"] == 0
    for target, use, status in [("edge.example.test", "domains", 422), ("unknown.example.test", "domains", 422),
                                ("2001:db8::1", "domains", 422), ("2001:db8::1", "ips", 200),
                                ("site.edge.example.test", "domains", 200)]:
        res = client.post("/api/domain-stats/rules", headers=auth_headers, json={
            "destination": target, "action": "direct", "use": use,
        })
        assert res.status_code == status, res.text
    assert {r.match_value for r in session.exec(select(RoutingRule))} == {"2001:db8::1", "site.edge.example.test"}


def test_disable_clear_and_untrusted_log_lines(client, session, auth_headers):
    enable(client, auth_headers)
    observer = stats.DestinationObserver()
    for bad in ["from " + dispatch(4), event(1, "bad.example.test/secret"), event(1, "a..example.test"),
                event(1, "127.0.0.1"), event(1, "192.0.2.1", port=53), event(1, "198.18.0.12"),
                event(2, "x.example.test", "dns-out"), event(3, "user@host.example.test")]:
        observer.feed(bad, 1)
    observer.feed(dispatch(5), 1)
    observer.feed(failure(5, "context canceled, failed to dial"), 2)
    observer.feed(dispatch(6), 1)
    observer.feed(failure(6), 100)
    observer.feed(dispatch(7), 101)
    enable(client, auth_headers, False)
    observer.feed(dispatch(8), 102)
    enable(client, auth_headers)
    observer.feed(failure(7), 103)
    data = read(client, auth_headers)
    assert data["attempts"] == 3 and data["errors"] == 0
    observer.feed(dispatch(9), 104)
    assert client.delete(URL, headers=auth_headers).status_code == 200
    observer.feed(failure(9), 105)
    assert not read(client, auth_headers)["total"] and not observer.pending
    assert not session.exec(select(DestinationBucket)).all()
    session.add(Settings(key="log_level", value="none"))
    session.commit()
    assert not read(client, auth_headers)["log_level_ok"]


def test_pruning_cap_and_errors_do_not_block_the_reader(client, auth_headers, monkeypatch):
    enable(client, auth_headers)
    observer = stats.DestinationObserver()
    monkeypatch.setattr(stats, "MAX_ROWS", 2)
    monkeypatch.setattr(stats, "MAX_PENDING", 4)
    now = int(time.time())
    for i in range(5):
        ts = now - (8 * 86400 if not i else 5 - i)
        stats.destination_stats.record((ts // 3600 * 3600, f"{i}.example.test", "main", "direct", "tcp", 80, "off"), ts)
    data = read(client, auth_headers)
    assert data["dropped"] == 1
    assert {r["host"] for r in data["items"]} == {"2.example.test", "3.example.test"}
    monkeypatch.setattr(observer, "_parse", Mock(side_effect=RuntimeError()))
    observer.feed(dispatch(1), 1)
    assert read(client, auth_headers)["degraded"]


def test_hidden_ignored_and_restarted_collection(client, auth_headers):
    enable(client, auth_headers)
    state = stats.destination_stats
    observer = stats.DestinationObserver()
    observer.feed(dispatch(1, 1, "service.example.test"), 1)
    client.portal.call(state.stop)
    client.portal.call(state.start)
    assert state.enabled
    for mode in ("hide", "ignore", "show"):
        response = client.put("/api/domain-stats/filter", headers=auth_headers,
                              json={"domain": "service.example.test", "mode": mode})
        assert response.status_code == 200
        if mode != "show":
            observer.feed(dispatch(2, 1, "service.example.test"), 2)
            assert read(client, auth_headers)["total"] == 0
    assert read(client, auth_headers)["attempts"] == 2
    enable(client, auth_headers, False)
    client.portal.call(state.stop)
    client.portal.call(state.start)
    assert not state.enabled
    assert read(client, auth_headers)["attempts"] == 2


def test_failed_write_preserves_counts_during_flush(client, auth_headers, monkeypatch):
    enable(client, auth_headers)
    state = stats.destination_stats
    observer = stats.DestinationObserver()
    observer.feed(dispatch(1), 1)

    async def broken(*args):
        observer.feed(dispatch(1), 2)
        raise OSError("test")

    with monkeypatch.context() as patch:
        patch.setattr(state, "_write", broken)
        with pytest.raises(OSError):
            client.portal.call(state.flush)
    assert read(client, auth_headers)["attempts"] == 2
    assert read(client, auth_headers)["attempts"] == 2


def test_upgrade_downgrade(tmp_path, monkeypatch):
    path = tmp_path / "stats.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.stamp(cfg, "041")
    command.upgrade(cfg, "042")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM destinationbucket").fetchone() == (0,)
    command.downgrade(cfg, "041")
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("PRAGMA table_info(destinationbucket)").fetchall()
