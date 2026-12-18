"""Independent DoH pool selection, hysteresis, scope and API."""
from datetime import datetime, timezone
import json

import pytest

from app.core import dns_switch as switch
from app.core.dns_candidates import Exit, Plan, rank, servers
from app.core.dns_policy import SWITCH_TAG
from app.core.dns_tunnel import tunnel_config
from app.models import NodeCircle, Subscription
from tests.test_config_gen import _make_node
from tests.test_dns_outbound import _cfg, _dns_rule

OPTS = dict(dns_mode="doh", dns_outbound="node-1", dns_failover_pool="circle-2",
            dns_upstream="https://dns.example.test/dns-query", dns_fallback="")


def test_dedicated_tag_even_if_preferred_node_disappears():
    for path in ["node-999", "circle-2", "subscription-3"]:
        cfg = _cfg(**{**OPTS, "dns_outbound": path})
        assert _dns_rule(cfg)[0]["outboundTag"] == SWITCH_TAG
        target = next(o for o in cfg["outbounds"] if o["tag"] == SWITCH_TAG)
        assert target["protocol"] == "socks"
        assert target["settings"]["servers"][0]["address"] == "127.0.0.1"
        assert all(s["address"].startswith("https://") for s in cfg["dns"]["servers"])


def test_rank_applies_scope_filters_health_and_chain_checks():
    nodes = [_make_node(id=i, subscription_id=3, name=f"n{i}", address=f"192.0.2.{i}",
                        speed_mbps=i * 10, speed_tested_at=datetime.now(timezone.utc)) for i in range(1, 15)]
    nodes[2].name = "skip-me"
    nodes[3].country = "ZZ"
    nodes[4].enabled = False
    nodes[5].protocol = "wireguard"
    nodes[6].address = "recursive.example.test"
    nodes[7].chain_node_id = 7
    nodes[8].chain_node_id = 9
    nodes[9].subscription_id = 4
    nodes[10].latency_ms = 9999
    circle = NodeCircle(id=2, enabled=True, mode="speed", name="c", subscription_ids="[3]",
                        node_ids=json.dumps(list(range(1, 14))), max_latency_ms=1500,
                        excluded_name_parts='["skip"]', excluded_countries='["ZZ"]')
    plan = rank(OPTS, nodes, {3, 4}, {12}, circle)
    assert [n.id for n in plan.candidates] == [1, 13, 2]
    circle.excluded_node_ids = "[13]"
    assert [n.id for n in rank(OPTS, nodes, {3}, set(), circle).candidates] == [1, 12, 2]
    circle.enabled = False
    assert [n.id for n in rank(OPTS, nodes, {3}, set(), circle).candidates] == [1]
    pool = {**OPTS, "dns_outbound": "subscription-3"}
    assert rank(pool, nodes, {3}, set(), None).candidates[0].id == 14
    assert not rank(pool, nodes, {4}, set(), None).candidates


@pytest.mark.parametrize("extra", [{"dns_mode": "plain"}, {"dns_upstream": "127.0.0.1"},
                                  {"dns_fallback": "tcp://192.0.2.1:53"}, {"dns_upstream": "10.0.0.1"}])
def test_no_unsafe_pool_upstreams(extra):
    with pytest.raises(ValueError):
        servers({**OPTS, **extra})


def test_worker_limits_destinations_and_never_uses_direct():
    node = Exit(1, "n", [{"tag": "node-1", "protocol": "vless"}])
    cfg = tunnel_config(node, ("https://dns.example.test/dns-query", "https://192.0.2.1:8443/path"), 12345)
    assert cfg["inbounds"][0]["listen"] == "127.0.0.1"
    assert cfg["outbounds"][0]["protocol"] == "blackhole"
    name, ip = cfg["routing"]["rules"]
    assert name["domain"] == ["full:dns.example.test"] and name["port"] == "443"
    assert ip["ip"] == ["192.0.2.1"] and ip["port"] == "8443"
    assert "direct" not in json.dumps(cfg)


@pytest.fixture()
def dns_engine(monkeypatch):
    outcomes, calls, live = {}, [], []

    class Hop:
        def __init__(self, node, servers):
            self.node, self.servers = node, servers
            self.alive = False

        async def open(self):
            self.alive = True
            live.append(self.node.id)

        async def check(self, domain):
            calls.append(self.node.id)
            return outcomes.get(self.node.id, False)

        async def close(self):
            self.alive = False
            live.remove(self.node.id)

    monkeypatch.setattr(switch, "Tunnel", Hop)
    return switch.DnsSwitch(), outcomes, calls, live


def plan(*ids, primary=1):
    return Plan("circle-2", primary, servers(OPTS), [Exit(i, str(i), []) for i in ids])


@pytest.mark.asyncio
async def test_two_strikes_skip_bad_fast_nodes_and_confirm_failback(dns_engine):
    sw, ok, calls, live = dns_engine
    p = plan(1, 2, 3)
    ok[1] = ok[3] = True
    await sw.step(p)
    assert live == [1]
    ok[1] = False
    assert await sw.step(p) == switch.RETRY
    assert live == [1]
    await sw.step(p)
    assert live == [3] and calls[-2:] == [2, 3] and sw.reason == "fallback"
    ok[1] = True
    await sw.step(p)
    assert live == [3] and sw.reason == "recovering"
    ok[1] = False
    await sw.step(p)
    ok[1] = True
    await sw.step(p)
    assert live == [3]
    await sw.step(p)
    assert live == [1] and sw.reason == "restored"
    await sw.stop()
    assert not live


@pytest.mark.asyncio
async def test_revocation_outage_and_new_subscription_ids(dns_engine):
    sw, ok, calls, live = dns_engine
    ok[3] = True
    await sw.step(plan(3, primary=None))
    assert live == [3]
    await sw.step(plan(4, primary=None))
    assert not live and sw.tag is None and sw.reason == "unavailable"
    ok[7] = True
    await sw.step(plan(4, 7, primary=None))
    assert live == [7] and calls == [3, 4, 7]
    await sw.stop()


@pytest.mark.asyncio
async def test_bounded_batches_continue_after_five_failures(dns_engine):
    sw, ok, calls, live = dns_engine
    p = plan(*range(1, 9), primary=None)
    ok[7] = True
    await sw.step(p)
    assert calls == list(range(1, 6)) and live == []
    await sw.step(p)
    assert live == [7]
    await sw.stop()


def test_api_accepts_valid_pool_only_and_clears_backup(client, session, admin_user, auth_headers):
    sub = Subscription(id=3, name="Test", url="https://example.test/sub")
    session.add(sub)
    session.add(NodeCircle(id=2, name="c", enabled=True, node_ids="[1,2]"))
    session.commit()
    for i in (1, 2):
        session.add(_make_node(id=i, subscription_id=3, address=f"192.0.2.{i}"))
    session.commit()

    def save(data):
        return client.patch("/api/dns/settings", json=data, headers=auth_headers)

    assert client.get("/api/dns/switch").status_code in (401, 403)
    assert save({**OPTS, "dns_mode": "plain"}).status_code == 400
    assert save({**OPTS, "dns_failover_pool": "circle-99"}).status_code == 400
    assert save(OPTS).status_code == 200
    status = client.get("/api/dns/switch", headers=auth_headers).json()
    assert status["pool"] == "circle-2" and "url" not in json.dumps(status)
    assert save({"dns_mode": "plain"}).status_code == 400
    assert save({"dns_outbound": "direct"}).json()["dns_failover_pool"] == ""
    assert save({"dns_outbound": "subscription-3"}).status_code == 200
    assert save({"dns_outbound": "circle-2"}).status_code == 200
    assert save({"dns_outbound": ""}).status_code == 200
