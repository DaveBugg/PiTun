import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock, Mock

import pytest

from app.core import leak_guard as guard


PATH = "/api/diagnostics/leak-protection"
POLICY = guard.Policy(enabled=True, block_dot=True, block_doh=False)
STRICT = guard.Policy(enabled=True, block_dot=True, block_doh=True)


def test_scopes_and_does_not_target_uplink():
    assert guard.client_port({"interface": "eth0"}) == "eth0"
    cfg = {"operating_mode": "router", "wan_interface": "eth0", "lan_interface": "eth1"}
    assert guard.client_port(cfg) == "eth1"
    assert guard.client_port({**cfg, "lan_extra_interfaces": "wlan0"}) == "br-lan"
    assert guard.client_port({**cfg, "lan_extra_interfaces": "eth1, eth1"}) == "eth1"
    assert not guard.client_port({**cfg, "lan_extra_interfaces": "eth0"})
    assert not guard.client_port({**cfg, "lan_interface": "eth0.11", "wan_vlan_id": "11"})
    assert not guard.client_port({**cfg, "lan_interface": "eth0"})
    assert not guard.client_port({"interface": "lo"})
    assert not guard.client_port({"interface": 'x"; drop'})
    with pytest.raises(ValueError):
        guard.render(STRICT, 'lan0"\nflush ruleset')
    script = guard.render(STRICT, "br-lan")
    rules = [s for s in script.splitlines() if " counter " in s]
    assert len(rules) == 8 and all(s.startswith('iifname "br-lan"') for s in rules)
    assert "hook output" not in script and "hook input" not in script
    assert "redirect to :53" in script and "fib daddr type != local" in script
    assert "type filter hook prerouting priority -165" in script
    assert 'th dport 53 counter meta mark set 255 comment "dns_pre"' in script
    assert "type nat hook prerouting priority dstnat - 1" in script
    assert "meta nfproto ipv6 counter drop" in script
    assert "type filter hook prerouting priority dstnat + 1" in script
    assert 'fib daddr type != local counter drop comment "dns_miss"' in script
    assert script.count('comment "dns_miss"') == 2
    assert "flush ruleset" not in script and "inet pitun\n" not in script
    assert all("daddr {" in line for line in rules if "dport 443" in line)
    assert "dport 443" not in guard.render(POLICY, "eth0")
    assert "dport 853" not in guard.render(POLICY.model_copy(update={"block_dot": False}), "eth0")
    assert guard.render(guard.OFF, "") == "add table inet pitun_leak\ndelete table inet pitun_leak\n"


def test_reconcile_detects_missing_or_changed_table_without_resetting_counters(monkeypatch):
    script = guard.render(POLICY, "eth0")
    name = next(line.split()[1] for line in script.splitlines() if line.startswith("chain policy_"))
    table = [{"chain": {"name": name}}] + [
        {"rule": {"comment": kind, "expr": [{"counter": {"packets": 7}}]}}
        for kind in ("dns_pre", "dot", "dns", "dns_miss", "dns_miss", "ipv6")
    ]
    install = Mock()
    monkeypatch.setattr(guard, "_read_table", lambda: table)
    monkeypatch.setattr(guard, "_install", install)
    guard._ensure(POLICY, "eth0")
    install.assert_not_called()
    assert guard._counts(table)["dns"] == 7
    assert guard._counts(table)["dns_miss"] == 14
    assert not guard._matches(table, STRICT, "eth0")
    assert not guard._matches(table, POLICY, "eth1")
    table.pop()
    guard._ensure(POLICY, "eth0")
    install.assert_called_once_with(POLICY, "eth0")
    assert guard._matches([], guard.OFF, "")


def test_plain_dns_checks_generated_servers_including_overrides_and_fallback():
    cfg = {"dns_upstream": "192.0.2.1", "dns_mode": "doh", "dns_fallback": "192.0.2.1"}
    assert not guard._has_plain_dns(cfg, [])  # duplicate fallback omitted
    assert guard._has_plain_dns({**cfg, "dns_mode": "dot"}, [])  # Xray uses TCP/53
    assert not guard._has_plain_dns({**cfg, "bypass_ru_dns": "true"}, [])
    assert guard._has_plain_dns({**cfg, "bypass_ru_dns": "true", "ru_dns_doh": "false"}, [])
    assert not guard._has_plain_dns({**cfg, "dns_fallback": "192.0.2.2"}, [])
    assert not guard._has_plain_dns({**cfg, "dns_fallback": "https://example.test/dns-query"}, [])
    rule = guard.DNSRule(domain_match="example.test", dns_server="192.0.2.2")
    assert guard._has_plain_dns(cfg, [rule])
    rule.enabled = False
    assert not guard._has_plain_dns(cfg, [rule])


def test_check_before_atomic_commit(monkeypatch):
    nft = Mock(side_effect=subprocess.CalledProcessError(1, ["nft"]))
    monkeypatch.setattr(guard, "_nft", nft)
    with pytest.raises(subprocess.CalledProcessError):
        guard._install(POLICY, "eth0")
    assert nft.call_count == 1 and "-c" in nft.call_args.args


def test_monitor_does_not_equate_silence_with_loss_of_dns_advertisement():
    monitor = guard.LanMonitor()
    sample = {"interface": "eth0", "status": "observed", "routers": [
        {"dns": ["fd00::1"], "gateway": False, "dhcpv6": True, "prefixes": []},
    ]}
    monitor.record(sample, 10)
    monitor.record({**sample, "status": "quiet", "routers": []}, 130)
    assert monitor.recent("eth0", 131) == ["dhcpv6", "dns"]
    assert monitor.recent("eth1", 131) == []
    assert monitor.recent("eth0", 611) == []


def test_resolver_audit_distinguishes_host_and_container(monkeypatch):
    monkeypatch.setattr(guard, "host_run", lambda *a, **k: Mock(stdout=(
        "nameserver 127.0.0.53\nnameserver 192.0.2.1 # local\nnameserver ::1\nsearch example.test")))
    monkeypatch.setattr(guard.Path, "read_text", lambda *a, **k:
                        "nameserver fe80::1%eth0\nnameserver bad\nnameserver 192.0.2.1")
    assert guard.dns_audit() == {"host": ["192.0.2.1"], "container": ["192.0.2.1", "fe80::1"]}


@pytest.fixture
def appliance(monkeypatch, session):
    session.add(guard.Settings(key="interface", value="eth0"))
    session.commit()
    install = Mock()
    monkeypatch.setattr(guard, "_install", install)
    monkeypatch.setattr(guard, "_read_table", lambda: [])
    monkeypatch.setattr(guard, "_monitor", guard.LanMonitor())
    monkeypatch.setattr(guard.ipv6, "flags", lambda: {"eth0": "1", "default": "1"})
    monkeypatch.setattr(guard, "dns_audit", lambda: {"host": [], "container": []})
    return install


def test_protected_api_full_validation_default_off_and_rollback(client, auth_headers, appliance):
    assert client.get(PATH).status_code in (401, 403)
    body = POLICY.model_dump()
    assert client.put(PATH, json=body).status_code in (401, 403)
    for patch in ({"enabled": "true"}, {"interface": "wan0"}, {"block_dot": None}):
        assert client.put(PATH, headers=auth_headers, json={**body, **patch}).status_code == 422
    before = client.get(PATH, headers=auth_headers).json()
    assert before["policy"] == guard.OFF.model_dump() and before["applied"]
    appliance.assert_not_called()
    assert client.put(PATH, headers=auth_headers, json=body).status_code == 204
    appliance.assert_called_once_with(POLICY, "eth0")
    assert client.get(PATH, headers=auth_headers).json()["policy"] == body
    appliance.side_effect = subprocess.CalledProcessError(1, ["nft"])
    assert client.put(PATH, headers=auth_headers, json=STRICT.model_dump()).status_code == 503
    assert client.get(PATH, headers=auth_headers).json()["policy"] == body


def test_missing_lan_prevents_enable_but_not_disable(client, auth_headers, appliance, monkeypatch):
    monkeypatch.setattr(guard.ipv6, "flags", lambda: {})
    assert client.put(PATH, headers=auth_headers, json=POLICY.model_dump()).status_code == 409
    assert client.put(PATH, headers=auth_headers, json=guard.OFF.model_dump()).status_code == 204


@pytest.mark.asyncio
async def test_watcher_repairs_missing_rules_but_never_protects_the_new_wan(monkeypatch, engine, appliance):
    cfg = {"operating_mode": "router", "wan_interface": "eth1", "lan_interface": "eth0",
           guard.KEY: POLICY.model_dump_json()}
    monkeypatch.setattr(guard, "get_async_engine", lambda: engine[1])
    monkeypatch.setattr(guard, "_settings", AsyncMock(return_value=cfg))
    sample = Mock(return_value={"interface": "eth0", "status": "quiet", "routers": []})
    monkeypatch.setattr(guard.ipv6_probe, "_lan", sample)
    await guard.reconcile(probe=False)
    async with guard.ipv6.network_lock:
        await guard.reconcile()
    assert appliance.call_count == 2
    sample.assert_not_called()
    appliance.reset_mock()
    await guard.reconcile()
    await guard.reconcile()
    assert appliance.call_count == 2  # fixture simulates an empty ruleset every time
    sample.assert_called_once_with("eth0")
    cfg["wan_interface"] = "eth0"
    monkeypatch.setattr(guard, "_read_table", lambda: [{"table": {}}])
    await guard.reconcile()
    appliance.assert_called_with(guard.OFF, "")
    sample.assert_called_once()


@pytest.mark.asyncio
async def test_commit_failure_restores_old_rules(monkeypatch, engine, appliance):
    async with guard.AsyncSession(engine[1]) as session:
        async def fail():
            raise RuntimeError("disk full")
        monkeypatch.setattr(session, "commit", fail)
        with pytest.raises(RuntimeError, match="disk full"):
            await guard.save(session, POLICY)
        assert [c.args for c in appliance.call_args_list] == [(POLICY, "eth0"), (guard.OFF, "eth0")]
        assert guard.KEY not in await guard._settings(session)


@pytest.mark.skipif(os.getenv("PITUN_NETNS_TEST") != "1", reason="requires root and Linux network namespaces")
def test_real_firewall_in_three_namespaces():
    scripts = {name: guard.render(policy, "client0") for name, policy in
               (("normal", POLICY), ("strict", STRICT), ("off", guard.OFF))}
    scripts["known"] = guard._DOH4[0]
    output = subprocess.check_output(
        ["unshare", "-n", sys.executable, str(Path(__file__).with_name("netns_leak_guard.py"))],
        input=json.dumps(scripts), text=True, timeout=40)
    rules = json.loads(output)["nftables"]
    assert guard._matches(rules, STRICT, "client0")
    assert all(guard._counts(rules)[name] >= 2 for name in ("dns", "dot", "doh", "ipv6"))
