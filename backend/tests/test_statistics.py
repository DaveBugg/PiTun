"""Filter and connection boundaries of the statistics dashboard."""
import ipaddress
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import psutil
import pytest
from sqlmodel import select

from app.api.backup import _row_to_dict
from app.core import domain_stats as ds, traffic_stats as traffic
from app.models import ConnectionBucket, DomainStat, Node, RoutingRule, Settings, Subscription

URL = "/api/domain-stats"
PEER = "192.0.2.10"


@pytest.fixture(autouse=True)
def reset_buffer():
    ds._pending.clear()
    yield
    ds._pending.clear()


def node(session, address, **extras):
    n = Node(name="test", address=address, port=443, protocol="vless", **extras)
    session.add(n)
    session.commit()
    return n.id


def seed(session, name, hits):
    now = datetime.now(timezone.utc)
    session.add(DomainStat(domain=name, hits=hits, first_seen=now, last_seen=now, ips=json.dumps([PEER])))
    session.commit()


def test_filters_are_exact_deduplicated_and_rechecked_after_sync(client, session, auth_headers):
    sub = Subscription(name="test", url="https://example.test/feed")
    session.add(sub)
    session.commit()
    manual = node(session, " Edge.example.test. ")
    node(session, "edge.example.test", enabled=False)
    feed = node(session, "other.example.test", subscription_id=sub.id)
    node(session, PEER)
    seed(session, "edge.example.test", 9)
    seed(session, "other.example.test", 5)
    ds.record("edge.example.test")
    ds.record("other.example.test")
    ds.record("site.example.test", [PEER])
    ds.record("child.edge.example.test")
    page = client.get(URL + "?limit=1", headers=auth_headers).json()
    assert page["total"] == 2 and page["summary"]["total_hits"] == 16
    assert page["filters"] == dict(hidden_rows=2, hidden_hits=14, node_hits=14,
                                   manual_rows=1, subscription_rows=1)
    hidden = client.get(URL + "?hidden=true&limit=1", headers=auth_headers).json()
    assert hidden["total"] == 2 and manual in hidden["items"][0]["node_ids"]
    assert hidden["items"][0]["ignored"] and not hidden["items"][0]["subscribed"]
    changed = session.get(Node, feed)
    changed.address = "new.example.test"
    session.commit()
    ds.record("new.example.test")
    ds.record("other.example.test")
    page = client.get(URL + "?q=other", headers=auth_headers).json()
    assert page["items"][0]["hits"] == 6 and page["filters"]["hidden_rows"] == 1
    assert client.get(URL + "?q=new&hidden=true", headers=auth_headers).json()["total"] == 0
    ds.record("edge.example.test")
    client.put(URL + "/config", json={"exclude_nodes": False}, headers=auth_headers).raise_for_status()
    ds.record("edge.example.test")
    page = client.get(URL + "?exact=true&q=edge.example.test", headers=auth_headers).json()
    assert page["total"] == 1 and page["items"][0]["hits"] == 10


def test_exclusions_hide_or_stop_counting_and_never_leak_into_bulk_rules(client, session, auth_headers):
    node(session, "proxy.example.test")
    for name in ("proxy", "keep", "hidden", "ignored"):
        seed(session, name + ".example.test", 1)

    def put(domain, mode):
        return client.put(URL + "/filter", headers=auth_headers, json=dict(domain=domain, mode=mode))

    assert put("*.example.test", "ignore").status_code == 422
    assert put(PEER, "hide").status_code == 422
    put("HIDDEN.EXAMPLE.TEST.", "hide").raise_for_status()
    put("ignored.example.test", "ignore").raise_for_status()
    put("proxy.example.test", "hide").raise_for_status()
    for name in ("proxy", "keep", "hidden", "ignored"):
        ds.record(name + ".example.test")
    page = client.get(URL + "?hidden=true", headers=auth_headers).json()
    assert page["filters"]["hidden_hits"] == 4
    assert page["total"] == 3 and page["items"][0]["domain"] == "hidden.example.test"
    assert not page["items"][0]["ignored"]
    client.post(URL + "/rules", headers=auth_headers, json={"query": "example.test"}).raise_for_status()
    assert session.exec(select(RoutingRule)).one().match_value == "keep.example.test"
    put("ignored.example.test", "show").raise_for_status()
    assert client.get(URL, headers=auth_headers).json()["total"] == 2
    row = session.exec(select(Settings).where(Settings.key == ds.KEY_OVERRIDES)).one()
    assert _row_to_dict(row, "settings", False)["value"] == ""
    assert "hidden.example.test" in _row_to_dict(row, "settings", True)["value"]


def test_main_snapshot_uses_only_manager_pid_and_public_tcp(client, session, auth_headers, monkeypatch):
    # TEST-NET is reserved. Treat only the fixture as a public TCP peer.
    is_global = ipaddress.IPv4Address.is_global.fget
    monkeypatch.setattr(ipaddress.IPv4Address, "is_global",
                        property(lambda addr: str(addr) == PEER or is_global(addr)))
    address_id = node(session, PEER, password="do-not-serialize")
    name_id = node(session, "edge.example.test")
    seed(session, "edge.example.test", 10)
    session.add(ConnectionBucket(ts=int(time.time()) // 60 * 60, resolution=60,
                                 node_id=name_id, attempts=8, errors=1))
    session.commit()
    manager = SimpleNamespace(pid=73, uptime=310)
    monkeypatch.setattr(traffic, "xray_manager", manager)
    monkeypatch.setattr(traffic, "get_outbound_stats", AsyncMock(return_value={
        "node-" + str(name_id): {"uplink": 12, "downlink": 80},
        "direct": {"uplink": 8, "downlink": 22}, "idle": {"uplink": 0, "downlink": 0},
    }))

    def sock(ip, port=443, status="ESTABLISHED"):
        return SimpleNamespace(status=status, raddr=SimpleNamespace(ip=ip, port=port))

    def connections(kind):
        assert kind == "tcp"
        return [sock(PEER), sock(f"::ffff:{PEER}"), sock(PEER, 80),
                sock("127.0.0.1"), sock("10.0.0.8"), sock(PEER, status="CLOSE_WAIT")]

    def process(pid):
        assert pid == 73
        return SimpleNamespace(net_connections=connections)

    monkeypatch.setattr(traffic.psutil, "Process", process)
    result = client.get(URL + "/traffic", headers=auth_headers).json()
    assert "do-not-serialize" not in json.dumps(result)
    assert result["sockets"] == 3 and result["pairs"] == 2
    assert result["peers"][0]["count"] == 2 and not result["peers"][1]["matches"]
    assert {(m["id"], m["source"]) for m in result["peers"][0]["matches"]} == {
        (address_id, "ip"), (name_id, "dns"),
    }
    assert len(result["routes"]) == 2 and result["routes"][0]["hour"] == {"attempts": 8, "errors": 1}
    monkeypatch.setattr(traffic, "_sockets", lambda pid: setattr(manager, "pid", 74))
    stale = client.get(URL + "/traffic", headers=auth_headers).json()
    assert stale["peers"] is None and not stale["routes"]


def test_no_process_or_access_does_not_invent_zero_sockets(client, auth_headers, monkeypatch):
    def denied(pid):
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(traffic.psutil, "Process", denied)
    assert traffic._sockets(1) is None
    monkeypatch.setattr(traffic, "xray_manager", SimpleNamespace(pid=None, uptime=None))
    reply = client.get(URL + "/traffic", headers=auth_headers).json()
    assert reply["sockets"] is None and reply["routes"] == []
    assert client.get(URL + "/traffic").status_code in (401, 403)
    assert client.put(URL + "/filter", json={"domain": "example.test", "mode": "hide"}).status_code in (401, 403)
