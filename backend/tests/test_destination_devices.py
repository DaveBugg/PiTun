"""Client identities must not be inferred from current IPs or adjacent log lines."""
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from alembic import command
from alembic.config import Config
from sqlmodel import select

from app.core import destination_stats as stats, destination_sources as src
from app.models import DestinationBucket, Device
from tests.test_destinations import URL, enable, event, read
from tests.test_xray_failures import failure, log

A, B = "02:00:00:00:00:01", "02:00:00:00:00:02"
HOST = "site.example.test"
FIRST, SECOND = "192.0.2.10", "192.0.2.20"


def marker(sid, ip):
    return log(sid, f"proxy/dokodemo: received request for {ip}:49152")


def access(ip, tag="socks-in", route="node-5", host=HOST):
    return f"2026/12/16 12:34:56.100112 from tcp:{ip}:49152 accepted tcp:{host}:443 [{tag} -> {route}]"


def setup_devices(client, headers):
    result = client.put(URL, headers=headers, json={"enabled": True, "by_device": True})
    assert result.status_code == 200


@pytest.fixture
def sources(monkeypatch, session):
    session.add(Device(id=1, name="Phone", ip=FIRST, mac=A))
    session.add(Device(id=2, hostname="computer", ip=SECOND, mac=B))
    session.commit()
    hosts = {FIRST: src._device_key(A), SECOND: src._device_key(B)}
    monkeypatch.setattr(stats, "read_owners", lambda: dict(hosts))
    return hosts


def test_same_site_distinct_clients_and_late_error(client, session, auth_headers, sources):
    setup_devices(client, auth_headers)
    obs = stats.DestinationObserver()
    obs.feed(marker(1, FIRST), 1)
    obs.feed(marker(2, SECOND), 1)
    obs.feed(event(2, HOST, "node-2"), 2)
    obs.feed(event(1, HOST, "node-1"), 2)
    obs.feed(access(FIRST, "tproxy-tcp", "node-1"), 3)
    data = read(client, auth_headers)
    assert data["by_device"] and data["attempts"] == 2 and data["total"] == 1
    assert data["devices"]["1"]["mac"] == A
    assert {p["device"]: p["route"] for p in data["items"][0]["paths"]} == {"1": "node-1", "2": "node-2"}
    obs.feed(failure(2), 3)
    obs.feed(failure(2), 4)
    one = read(client, auth_headers, device="1")
    two = read(client, auth_headers, device="2", route="node-2")
    assert (one["attempts"], one["errors"]) == (1, 0)
    assert (two["attempts"], two["errors"]) == (1, 1)
    assert read(client, auth_headers, device="1", route="node-2")["total"] == 0
    assert all(r.client not in (A, B, FIRST, SECOND) for r in session.exec(select(DestinationBucket)))


def test_dhcp_reuse_does_not_move_history(client, auth_headers, session, sources):
    setup_devices(client, auth_headers)
    obs = stats.DestinationObserver()
    obs.feed(marker(1, FIRST), 1)
    obs.feed(event(1, "old.example.test"), 1)
    read(client, auth_headers)
    obs.feed(marker(2, FIRST), 2)
    obs.feed(event(2, "uncertain.example.test"), 2)
    sources[FIRST] = src._device_key(B)
    for did, ip in [(1, None), (2, FIRST)]:
        row = session.get(Device, did)
        row.ip = ip
        session.add(row)
    session.commit()
    page = read(client, auth_headers)
    uncertain = next(r for r in page["items"] if r["host"] == "uncertain.example.test")
    assert uncertain["paths"][0]["device"] == "ip:" + FIRST
    obs.feed(marker(3, FIRST), 3)
    obs.feed(event(3, "new.example.test"), 3)
    for did, expected in [("1", "old"), ("2", "new")]:
        result = read(client, auth_headers, device=did)
        assert [r["host"] for r in result["items"]] == [expected + ".example.test"]


def test_unregistered_neighbor_shows_ip_and_stays_separate(client, auth_headers, session, sources):
    mac, ip = "02:00:00:00:00:03", "192.0.2.30"
    sources[ip] = src._device_key(mac)
    setup_devices(client, auth_headers)
    obs = stats.DestinationObserver()
    obs.feed(access(ip), 1)
    obs.feed(event(1, HOST, "node-5"), 1)
    page = read(client, auth_headers)
    assert page["devices"]["ip:" + ip] == {"ip": ip, "attempts": 1}
    session.add(Device(id=3, ip=ip, mac=mac))
    session.commit()
    obs.feed(failure(1), 2)
    obs.feed(marker(2, ip), 3)
    obs.feed(event(2, HOST, "node-5"), 3)
    prior = read(client, auth_headers, device="ip:" + ip)
    assert (prior["attempts"], prior["errors"]) == (1, 1)
    after = read(client, auth_headers, device="3")
    assert (after["attempts"], after["errors"]) == (1, 0)


def test_access_exact_and_ambiguous_pairs_are_isolated(client, auth_headers, sources):
    setup_devices(client, auth_headers)
    obs = stats.DestinationObserver()
    ep = stats.DestinationObserver((1, datetime(2026, 1, 1)))
    obs.feed(access(FIRST), 0)
    obs.feed(event(1, HOST, "node-5"), 1)
    ep.feed(event(1, HOST, "node-5"), 2)
    ep.feed(access(SECOND, "ep-in"), 2)
    ep.feed(failure(1), 2)
    assert read(client, auth_headers, device="1")["attempts"] == 1
    assert read(client, auth_headers, device="2", scope=ep.scope)["errors"] == 1
    obs.feed(event(2, HOST, "node-5"), 3)
    obs.feed(event(3, HOST, "node-5"), 3)
    obs.feed(access(SECOND), 4)
    obs.feed(access(FIRST), 4)
    obs.feed(access(FIRST, "http-in", host="unrelated.example.test"), 5)
    obs.feed(event(4, "different.example.test", "node-5"), 5)
    assert read(client, auth_headers, device="unknown")["attempts"] == 3
    assert read(client, auth_headers)["attempts"] == 4


def test_http_connect_and_plain_url_only_match_authority(client, auth_headers, sources):
    setup_devices(client, auth_headers)
    obs = stats.DestinationObserver()
    prefix = f"2026/12/16 22:03:51.238462 from {FIRST}:52124 accepted "
    obs.feed(prefix + f"//{HOST}:443 [http-in -> node-5]", 1)
    obs.feed(event(1, HOST, "node-5"), 1)
    obs.feed(event(2, HOST, port=80), 2)
    obs.feed(prefix + f"http://{HOST}/path?private=123 [http-in -> direct]", 2)
    obs.feed(prefix + f"http://{HOST}:8080/other [http-in -> direct]", 3)
    obs.feed(event(3, HOST, port=8080), 3)
    obs.feed(prefix + f"http://{HOST}.invalid/ [http-in -> direct]", 4)
    obs.feed(event(4, HOST, port=81), 4)
    page = read(client, auth_headers, device="1")
    assert page["attempts"] == 3 and page["total"] == 1
    assert "private" not in str(page) and "path?" not in str(page)
    assert {p["port"] for p in page["items"][0]["paths"]} == {443, 80, 8080}
    assert read(client, auth_headers, device="unknown")["attempts"] == 1


def test_opt_in_off_reset_and_local(client, auth_headers, sources):
    assert not read(client, auth_headers)["by_device"]
    assert client.put(URL, headers=auth_headers, json={"enabled": False, "by_device": True}).status_code == 422
    enable(client, auth_headers)
    obs = stats.DestinationObserver()
    obs.feed(marker(1, FIRST), 0)
    obs.feed(event(1, HOST), 0)
    assert not obs.sources.sessions
    setup_devices(client, auth_headers)
    obs.feed(marker(2, "[::ffff:127.0.0.1]"), 1)
    obs.feed(event(2, HOST, proto="udp"), 1)
    obs.feed(marker(3, FIRST), 2)
    enable(client, auth_headers, False)
    assert not obs.sources.sessions and not stats.destination_stats.owners
    assert not read(client, auth_headers)["by_device"]
    enable(client, auth_headers)
    obs.feed(event(3, HOST), 2)
    assert read(client, auth_headers, device="off")["attempts"] == 2
    assert read(client, auth_headers, device="local")["attempts"] == 1
    assert not read(client, auth_headers, device="1")["items"]
    setup_devices(client, auth_headers)
    backup = client.get("/api/system/backup?include_secrets=true", headers=auth_headers).json()
    assert src.DEVICE_SETTING not in {r["key"] for r in backup["sections"]["settings"]}
    obs.feed(marker(5, FIRST), 3)
    client.delete(URL, headers=auth_headers).raise_for_status()
    assert not obs.sources.sessions
    assert not read(client, auth_headers)["total"]


def test_passive_neighbors_and_box(monkeypatch):
    monkeypatch.setattr(src.subprocess, "run", Mock(return_value=SimpleNamespace(stdout=f"""[
        {{"dst":"{FIRST}","lladdr":"{A}","state":["REACHABLE"]}},
        {{"dst":"{SECOND}","lladdr":"{B}","state":["FAILED"]}},
        {{"dst":"2001:db8::1","lladdr":"{B}","state":["STALE"]}}
    ]""")))
    monkeypatch.setattr(src.psutil, "net_if_addrs", lambda: {"lan": [
        SimpleNamespace(family=src.socket.AF_INET, address="192.0.2.1")
    ]})
    owners = src.read_owners()
    assert owners == {FIRST: src._device_key(A), "2001:db8::1": src._device_key(B), "192.0.2.1": "local"}


def test_migration_preserves_anonymous_history_and_downgrade_totals(tmp_path, monkeypatch):
    path = tmp_path / "sources.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    command.stamp(cfg, "041")
    command.upgrade(cfg, "042")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO destinationbucket VALUES(0, 'example.test', 'main', 'direct', 'tcp', 443, 5, 1, 60)")
    command.upgrade(cfg, "043")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT client FROM destinationbucket").fetchone() == ("off",)
        db.execute("INSERT INTO destinationbucket VALUES(0, 'example.test', 'main', 'direct', 'tcp', 443, 'local', 3, 1, 80)")
    command.downgrade(cfg, "042")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT attempts, errors, last_seen FROM destinationbucket").fetchall() == [(8, 2, 80)]
