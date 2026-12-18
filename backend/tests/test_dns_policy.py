import json
from unittest.mock import patch

import pytest

from app.core.config_gen import _build_dns_section, generate_config
from app.core import dns_trace, leak_guard
from app.core.route_explain import explain_dns
from app.models import DNSRule


def config(**kwargs):
    return dict(dns_mode="doh", dns_upstream="192.0.2.1",
                dns_upstream_secondary="192.0.2.2", dns_fallback="192.0.2.3",
                bypass_ru_dns="true", **kwargs)


@pytest.mark.parametrize("strict", [True, False])
def test_exception_isolation_and_fallback_order(strict):
    opts = config(dns_disable_fallback=str(strict).lower(), bypass_cn_dns="true")
    rules = [DNSRule(domain_match="domain:example.org", dns_server="192.0.2.4", dns_type="plain")]
    cfg = generate_config(None, [], [], "rules", opts, rules)
    dns = cfg["dns"]
    assert dns["disableFallback"] is False
    assert dns["disableFallbackIfMatch"] is strict
    assert [s["address"] for s in dns["servers"][:3]] == [
        f"https://192.0.2.{i}/dns-query" for i in (1, 2, 3)
    ]
    scoped = dns["servers"][3:]
    assert len(scoped) == 3
    assert all(s["skipFallback"] and s["domains"] for s in scoped)
    assert all(s["finalQuery"] is strict for s in scoped)
    assert scoped[-1]["address"].startswith("https://")
    assert any("ru-dns" in r.get("inboundTag", []) and r["outboundTag"] == "direct"
               for r in cfg["routing"]["rules"])


def test_local_match_does_not_spill_and_uses_original_order():
    opts = config(dns_disable_fallback="false", fakedns_enabled="true")
    rules = [DNSRule(domain_match="domain:example.test", dns_server="10.0.0.1", dns_type="plain")]
    servers = _build_dns_section(opts, rules)["servers"]
    assert servers[0] == "fakedns"
    assert servers[-2]["finalQuery"] and servers[-2]["skipFallback"]
    assert servers[-2]["address"] == "10.0.0.1"


def test_duplicate_uses_formatted_address_and_enforced_node():
    opts = config(dns_outbound="node-1")
    opts.update(dns_fallback="https+local://192.0.2.1/dns-query")
    assert len(_build_dns_section(opts, [])["servers"]) == 3


def test_audit_omits_url_secrets_and_flags_just_plain_rules():
    opts = config(ru_dns_doh="false")
    opts["dns_fallback"] = "https://example.test/secret?token=hidden"
    rules = [DNSRule(domain_match="domain:example.test", dns_server="10.0.0.1", dns_type="plain")]
    paths = leak_guard._dns_paths(opts, rules)
    assert "secret" not in json.dumps(paths)
    assert [s["role"] for s in paths if s["transport"] == "plain" and not s["local"]] == ["ru-dns"]
    assert paths[2]["host"] == "example.test"
    assert paths[-2]["local"]


def test_explain_ru_honours_explicit_rule():
    opts = config()
    assert explain_dns("example.ru", is_ip=False, settings_map=opts, dns_rules=[]).server_type == "doh"
    r = DNSRule(id=9, domain_match="domain:example.ru", dns_server="192.0.2.5", dns_type="plain")
    assert explain_dns("example.ru", is_ip=False, settings_map=opts, dns_rules=[r]).matched_rule_id == 9
    assert explain_dns("example.ru.test", is_ip=False, settings_map=opts, dns_rules=[]).uses_global_upstream


def test_api_ru_switch_and_invalid_downgrade(client, admin_user, auth_headers, default_settings):
    path = "/api/dns/settings"
    r = client.patch(path, json={"dns_mode": "doh", "ru_dns_doh": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["ru_dns_doh"] is True
    assert client.patch(path, json={"dns_fallback": "tcp://192.0.2.3:53"}, headers=auth_headers).status_code == 400


def test_trace_uses_actual_successful_resolver_and_ignores_other_queries():
    logs = """[Info] app/dispatcher: taking detour [node-4] for [tcp:192.0.2.1:443]
[Error] DOH//192.0.2.1 got answer: example.org. -> [] 4s
[Info] app/dispatcher: taking detour [node-5] for [tcp:192.0.2.2:443]
[Info] app/dns: DOH//192.0.2.2 got answer: example.org. TypeA -> [192.0.2.56], rtt: 12ms"""
    assert dns_trace.evidence(logs, "example.org") == dict(server="192.0.2.2", transport="doh", outbound="node-5")
    assert dns_trace.evidence(logs, "example.net")["server"] is None


def test_trace_isolated_and_loopback():
    cfg = generate_config(None, [], [], "rules", config())
    unchanged = json.dumps(cfg)
    probe = dns_trace.probe_config(cfg, 12345)
    assert "api" not in probe and "observatory" not in probe
    assert len(probe["inbounds"]) == 1
    assert probe["inbounds"][0]["listen"] == "127.0.0.1"
    assert probe["dns"] == cfg["dns"]
    assert json.dumps(cfg) == unchanged
    cfg["observatory"] = {"subjectSelector": ["node-1"]}
    assert dns_trace.probe_config(cfg, 12345)["observatory"]["subjectSelector"] == ["dns-trace-unused"]


def test_negative_answer_keeps_the_resolver_without_claiming_success():
    logs = """[Info] app/dispatcher: taking detour [direct] for [udp:192.0.2.10:53]
[Info] app/dns: UDP:192.0.2.10:53 got answer: example.org. TypeA -> [], rtt: 12ms"""
    assert dns_trace.evidence(logs, "example.org", negative=True) == dict(
        server="192.0.2.10", transport="udp", outbound="direct")
    assert dns_trace.evidence(logs, "example.org")["server"] is None


def test_trace_auth_and_validation(client, admin_user, auth_headers):
    path = "/api/dns/trace"
    assert client.post(path, json={"domain": "example.org"}).status_code in (401, 403)
    with patch.object(dns_trace, "trace", return_value={"domain": "example.org"}) as test:
        for value in ("https://example.org/", "1.1.1.1", "x\ny", "a" * 64 + ".com", "foo..org"):
            assert client.post(path, json={"domain": value}, headers=auth_headers).status_code == 422
        assert client.post(path, json={"domain": "EXAMPLE.org."}, headers=auth_headers).status_code == 200
        test.assert_called_once_with("example.org")
