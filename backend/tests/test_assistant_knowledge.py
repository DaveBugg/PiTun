"""Packaged manual, end-to-end streamed citations and on-demand diagnostics."""
from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.assistant.agent import tools_for
from app.assistant.diagnose import recent_resources
from app.assistant.knowledge import lookup, manual
from app.database import get_async_engine
from app.models import AssistantConversation, AssistantPlan, SystemMetric
from tests.test_assistant_b2 import _call, _chat, _enable, FakeProvider, ModelTurn
from tests.test_assistant_b5 import _rpc, _setup


@pytest.mark.parametrize("query,expected", [
    ("Как настроить режим роутера?", "gateway-router"),
    ("Что настроить на основном роутере?", "router-setup"),
    ("PiTun IP LAN CIDR Router IP", "getting-started"),
    ("Режим шлюза с роутером", "router-setup"),
    ("Как настроить OpenWrt для PiTun?", "openwrt"),
    ("LuCI DHCP-Options", "openwrt"),
    ("Router mode PPPoE WAN", "gateway-router"),
    ("приглашение в группу", "group"),
    ("Как установить сертификат браузера?", "browser-access"),
    ("почему не открывается сайт", "diagnostics"),
    ("как добавить ноду", "nodes"), ("сбросить пароль", "security"),
    ("How do I create a circle?", "node-circles"), ("MCP", "mcp"),
    ("DNS over HTTPS", "dns"),
    ("настройка DNS", "dns"),
    ("статистика доменов", "domain-stats"),
    ("как подключить клиента WireGuard", "wireguard-server"),
])
def test_rank_manual(query, expected):
    hits = lookup({"query": query})
    assert hits[0]["id"] == expected
    assert len(hits) <= 3 and sum(len(r["text"]) for r in hits) <= 6900


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_network_onboarding_in_bundled_manual(lang):
    def article(section):
        return lookup({"query": "/kb#" + section, "lang": lang})[0]["text"]

    start = article("getting-started")
    assert all(field in start for field in ("PiTun IP", "LAN CIDR", "Router IP", "Default gateway"))
    gateway = article("router-setup")
    assert all(item in gateway for item in ("192.0.2.10", "192.0.2.1", "DHCP", "DNS", "MAC"))
    router = article("gateway-router")
    assert all(item in router for item in ("WAN", "LAN", "IPv4", "DHCP", "180"))
    assert ("Всё работает — оставить" if lang == "ru" else "Everything works — keep it") in router


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_openwrt_dhcp_guide_and_citations(lang):
    [guide] = lookup({"query": "/kb#openwrt", "lang": lang})
    assert lookup({"query": "OpenWrt IPv6 RA-Service", "lang": lang})[0]["url"] == guide["url"]
    for field in ("RA-Service", "DHCPv6-Service", "NDP-Proxy", "IPv6 only"):
        assert field in guide["text"]
    assert lookup({"query": "OpenWrt LuCI", "lang": lang})[0]["url"] == guide["url"]
    assert guide["url"] == "/kb#openwrt" and "OpenWrt" in guide["title"]
    assert "\n3,192.0.2.10\n6,192.0.2.10\n" in guide["text"]
    assert all(term in guide["text"] for term in ("MAC", "192.0.2.1", "DHCP-Options", "Router IP"))
    assert guide["next_offset"] is None


def test_read_sections_in_both_languages_and_no_arbitrary_paths():
    for section in manual():
        for lang in ("ru", "en"):
            query = {"query": "/kb#" + section["id"], "lang": lang}
            [first] = lookup(query)
            assert first["title"] == section["title"][lang]
            assert first["url"] == query["query"]
            text = first["text"]
            if first["next_offset"]:
                text += lookup({**query, "offset": first["next_offset"]})[0]["text"]
            assert text == section["text"][lang]
    for query in ("", "zzzzzzunknown", "/kb#dns-no-such-topic", "/kb#../../config"):
        assert not lookup({"query": query})
    assert "knowledge_base" in {s["name"] for s in tools_for(True)}


@pytest.mark.parametrize("scope", ["read", "plan"])
def test_mcp_manual_does_not_require_llm_or_write_history(client, admin_user, auth_headers, session, scope):
    tok = _setup(client, auth_headers, scope=scope)
    tools = _rpc(client, tok["token"], "tools/list").json()["result"]["tools"]
    tool = next(t for t in tools if t["name"] == "knowledge_base")
    assert tool["annotations"]["readOnlyHint"]
    req = {"name": "knowledge_base", "arguments": {"query": "доступ браузера"}}
    reply = _rpc(client, tok["token"], "tools/call", req).json()["result"]
    assert json.loads(reply["content"][0]["text"])[0]["url"] == "/kb#browser-access"
    assert not session.exec(select(AssistantConversation)).all()


@pytest.mark.parametrize("linked", [True, False])
def test_manual_answer_in_chat_and_history(client, admin_user, auth_headers, session, linked):
    _enable(client, auth_headers)
    query = "Как работает MCP?"
    turns = [ModelTurn(text="См. Сервер MCP и токены доступа.")]
    if linked:
        query += " (/kb#mcp)"
    else:
        turns.insert(0, ModelTurn(tool_calls=[_call("knowledge_base", {"query": query})]))
    fake = FakeProvider(turns)
    cid, events = _chat(client, auth_headers, fake, query)
    assert any("Streamable HTTP" in m["content"] for m in fake.seen[-1] if m["role"] == "tool")
    src = next(ev for ev in events if ev["type"] == "sources")
    assert src["articles"][0] == {"id": "mcp", "title": "Сервер MCP и токены доступа"}
    items = client.get(f"/api/assistant/conversations/{cid}", headers=auth_headers).json()["items"]
    assert {"kind": "sources", "articles": src["articles"]} in items
    assert not session.exec(select(AssistantPlan)).all()


@pytest.mark.asyncio
async def test_history_only_summarizes_measurements_from_the_past_hour(client):
    async with AsyncSession(get_async_engine()) as db:
        assert (await recent_resources(db))["samples"] == 0
        now = datetime.now(timezone.utc)
        for minutes, cpu in [(80, 99), (20, 10), (1, 30), (-5, 95)]:
            db.add(SystemMetric(ts=now - timedelta(minutes=minutes), cpu_percent=cpu,
                                ram_used_mb=60, ram_total_mb=100))
        await db.commit()
        stats = await recent_resources(db)
        assert stats["samples"] == 2 and stats["cpu_peak_pct"] == 30
        assert stats["cpu_avg_pct"] == 20 and stats["ram_peak_pct"] == 60
