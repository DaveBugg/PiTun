"""Ethernet matches must stay local to the intended device across both layers."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, patch

import pytest

from app.api.routing import _match_device_rule
from app.core import nftables as nft
from app.core.config_gen import generate_config, generate_endpoint_config, _routing_rule_to_xray
from app.core.mac_routing import MacRouting
from app.core.route_explain import explain_routing
from app.core.route_explain_probe import build_probe_config
from app.models import BalancerGroup, Node, RoutingRule, RoutingSet
from app.schemas import ArpDevice

FIRST = "02:00:00:00:aa:01"
SECOND = "02:00:00:00:aa:02"
HYPHENS = "02-00-00-00-AA-01"


def rule(action="node:2", mac=HYPHENS, **kw):
    return RoutingRule(name="laptop", rule_type="mac", match_value=mac, action=action, **kw)


def config(rules, members=None, **options):
    nodes = [Node(id=i, name=str(i), protocol="socks", address="192.0.2.1", port=1080+i)
             for i in (1, 2)]
    return generate_config(nodes[0], nodes, rules, "rules", options,
                           routing_sets=[RoutingSet(id=7, name="group", tproxy_port=65500)],
                           device_set_macs=members)


def test_mac_node_matches_only_its_transparent_inbound():
    laptop = rule(mac=f"{HYPHENS}, {FIRST}, {SECOND}")
    cfg = config([laptop])
    paths = [i for i in cfg["inbounds"] if i["tag"].startswith("tproxy-mac-")]
    assert len(paths) == 1
    assert paths[0]["settings"]["network"] == "tcp,udp"
    assert paths[0]["streamSettings"]["sockopt"]["tproxy"] == "tproxy"
    assert [r for r in cfg["routing"]["rules"] if r.get("outboundTag") == "node-2"] == [
        {"type": "field", "outboundTag": "node-2", "inboundTag": [paths[0]["tag"]]}
    ]
    assert _routing_rule_to_xray(laptop, 1) is None  # standalone SOCKS
    assert not any(i["tag"].startswith("tproxy-mac-")
                   for i in config([laptop], inbound_mode="tun")["inbounds"])


def test_mac_balancer_skips_custom_main_ports():
    group = BalancerGroup(id=4, name="exits", node_ids="[1]")
    node = Node(id=1, name="one", protocol="socks", address="192.0.2.1", port=1081)
    cfg = generate_config(node, [node], [rule("balancer:4")], "rules",
                          {"http_port": "65499", "tproxy_port_udp": "65498"}, balancer_groups=[group])
    assert {"type": "field", "inboundTag": ["tproxy-mac-65497"], "balancerTag": "balancer-4"} in cfg["routing"]["rules"]


def test_set_priority_and_global_fallback_do_not_cross_devices():
    rules = [rule(mac=f"{FIRST},{SECOND}", order=1),
             RoutingRule(name="set", rule_type="port", match_value="80", action="block",
                         routing_set_id=7, order=100)]
    members = {7: [FIRST]}
    cfg = config(rules, members)
    plan = MacRouting(rules, members)
    a, b = plan.tag_for(FIRST, 7), plan.tag_for(SECOND, None)
    assert a and b and a != b
    matches = [r for r in cfg["routing"]["rules"] if a in r.get("inboundTag", [])]
    assert [r["outboundTag"] for r in matches] == ["block", "node-2"]
    assert matches[0]["inboundTag"] == ["tproxy-set-7", a]
    assert b in matches[1]["inboundTag"]
    probe = build_probe_config(cfg, probe_port=1234, log_path="", inbound_tag=b)
    assert probe["inbounds"][0]["tag"] == b
    assert matches[1] in probe["routing"]["rules"] and matches[0] not in probe["routing"]["rules"]


def test_scoped_bypass_does_not_exclude_another_device_or_override_earlier_node():
    rules = [rule("direct", f"{HYPHENS}, {SECOND}", routing_set_id=7),
             rule("direct", SECOND, order=5), rule("node:2", SECOND, order=1),
             rule("block", SECOND, order=0, enabled=False)]
    plan = MacRouting(rules, {7: [FIRST]})
    assert list(plan.bypass) == [FIRST]
    assert len(plan.paths) == 1 and plan.paths[0].macs == [SECOND]
    assert plan.paths[0].rule.action == "node:2"
    assert not MacRouting(rules, {}).bypass
    assert _match_device_rule(ArpDevice(ip="192.0.2.1", mac=SECOND), rules) == "node:2"


@pytest.mark.parametrize("action,tag", [
    ("block", "block"), ("proxy", "node-1"), ("node:2", "node-2"), ("node:999", "block"),
])
def test_mac_actions_and_unavailable_target(action, tag):
    rules = [rule(action)]
    cfg = config(rules)
    selected = MacRouting(rules, {}).tag_for(FIRST, None)
    assert [r["outboundTag"] for r in cfg["routing"]["rules"]
            if selected in r.get("inboundTag", [])] == [tag]


@pytest.mark.parametrize("action", ["node:2", "direct"])
def test_explain_mac(action):
    result = explain_routing(target="example.com", is_ip=False, resolved_ip=None,
                             port=443, protocol="tcp", mode="rules", bypass_private=True,
                             rules=[rule(action)], active_node_id=1, from_mac=FIRST)
    assert result.action == action and result.matched_rule_type == "mac"


def test_explain_mac_uses_the_same_private_ranges_as_xray():
    def route(ip):
        return explain_routing(target=ip, is_ip=True, resolved_ip=ip, port=27015,
                               protocol="udp", mode="rules", bypass_private=True,
                               rules=[rule()], active_node_id=1, from_mac=FIRST)

    assert route("198.51.100.5").outbound == "node-2"
    assert route("100.64.0.1").outbound == "direct"


def test_explain_mac_respects_exclusion_and_missing_node(client, session, auth_headers, sample_device):
    from app.models import Settings
    session.add(Settings(key="bypass_private", value="false"))
    session.add(Settings(key="device_routing_mode", value="exclude_list"))
    session.add(rule("node:999", sample_device.mac))
    session.commit()

    def explain():
        response = client.post("/api/diagnostics/explain", headers=auth_headers,
                               json={"target": "192.0.2.1", "from_mac": sample_device.mac})
        assert response.status_code == 200, response.text
        return response.json()["routing"]

    result = explain()
    assert result["matched_rule_type"] == "mac" and result["outbound"] == "block"
    sample_device.routing_policy = "exclude"
    session.commit()
    result = explain()
    assert result["matched_rule_type"] is None and result["outbound"] == "direct"


async def gateway_fixture():
    rules = [rule(), rule("direct", SECOND)]
    plan = MacRouting(rules, {})
    cfg = config(rules, dns_sniffing="false")
    selected = next(o for o in cfg["outbounds"] if o["tag"] == "node-2")
    selected.update(protocol="freedom", settings={"redirect": "127.0.0.1:38002"})
    node = Node(id=3, name="game", protocol="socks", address="192.0.2.1", port=10003)
    endpoint = generate_endpoint_config(socks_port=1081, node=node, balancer=None,
                                        all_nodes=[node], set_rules=[], balancer_groups=[], settings_map={})
    endpoint["outbounds"][0].update(protocol="freedom", settings={})
    specs = [nft.RoutingSetSpec(p.port, tuple(p.macs), p.port, mac_rule=True) for p in plan.paths]
    with patch.object(nft, "_nft", AsyncMock(return_value=True)) as capture, \
            patch.object(nft, "_run_exec", AsyncMock()):
        await nft.NftablesManager().apply(bypass_macs=list(plan.bypass), routing_set_specs=specs,
                                           kill_switch=True, bypass_dst_cidrs=["192.0.2.0/24"])
    assert capture.await_args is not None
    return cfg, endpoint, capture.await_args.args[0], FIRST, SECOND


@pytest.mark.skipif(os.getenv("PITUN_NETNS_TEST") != "1" or not os.getenv("FLEET_XRAY_BINARY"),
                    reason="requires root, Linux network namespaces and Xray")
@pytest.mark.asyncio
async def test_live_udp_across_xray_restart():
    subprocess.run(
        ["unshare", "-n", sys.executable, str(Path(__file__).with_name("netns_mac_routing.py"))],
        input=json.dumps(await gateway_fixture()), text=True, timeout=40, check=True,
    )
