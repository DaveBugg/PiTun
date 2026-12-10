"""Regression tests for assistant credential handling and MCP approval."""
import json

import pytest
from sqlmodel import select

from app.assistant.mcp_server import new_token
from app.assistant.redact import scrub_credentials
from app.assistant.storage import unpack
from app.models import AssistantConversation, AssistantMessage, AssistantPlan, McpToken, RoutingRule
from tests.test_assistant_b2 import _chat, _device, _enable, _events, _node, _plan, ModelTurn, FakeProvider
from tests.test_assistant_b5 import _rpc, _setup


@pytest.mark.parametrize("line", [
    "пароль: 'example only 405'", 'password="example only 405"', "пароль example-only-405",
    'Authorization: Bearer example-only-405', '{"api_key":"example-only-405"}',
    'мой пароль от VPS: example-only-405', 'токен доступа: example-only-405',
    'api_token=example-only-405', 'password is some words 405', 'password:\nexample-only-405',
    '-----BEGIN OPENSSH PRIVATE KEY-----\nexample-only-405\n-----END OPENSSH PRIVATE KEY-----',
])
def test_plaintext_credentials(line):
    assert "405" not in scrub_credentials(line)


@pytest.mark.parametrize("question", [
    "Как сменить пароль администратора?", "Где отозвать токен MCP?", "How do I reset my password?",
])
def test_help_question_is_not_a_credential(question):
    assert scrub_credentials(question) == question


def test_user_token_and_password_never_reach_provider_or_db(client, admin_user, auth_headers, session):
    _enable(client, auth_headers)
    fake = FakeProvider([ModelTurn(text="done")])
    marker = new_token()
    cid, events = _chat(client, auth_headers, fake, "MCP token: " + marker + " password=example-only-405")
    assert events[0]["type"] == "user_masked"
    conv = session.get(AssistantConversation, cid)
    messages = [r.content for r in session.exec(select(AssistantMessage)).all()]
    for text in (str(events), str(fake.seen), str(fake.systems), conv.title, conv.redaction_map, str(messages)):
        assert marker not in text and "example-only-405" not in text


def test_subscription_url_stays_local_and_reusable(client, admin_user, auth_headers, session):
    _enable(client, auth_headers)
    fake = FakeProvider([ModelTurn(text="ok")])
    url = "https://sub.example.test/feed?token=short-test-value"
    cid, _ = _chat(client, auth_headers, fake, "Add this subscription " + url)
    conv = session.get(AssistantConversation, cid)
    assert url in unpack(conv.redaction_map).values()
    assert "short-test-value" not in str(fake.seen) + conv.redaction_map + conv.title


def test_server_block_with_image_never_reaches_model(client, admin_user, auth_headers):
    _enable(client, auth_headers)
    fake = FakeProvider([])
    _, events = _chat(client, auth_headers, fake, "203.0.113.5\nfake-login-example",
                      images=[{"media_type": "image/png", "data": "AAAA"}])
    assert not fake.seen and "fake-login-example" not in str(events)
    assert any(e["type"] == "error" for e in events)


def test_rejection_discards_password(client, admin_user, auth_headers, session):
    _enable(client, auth_headers)
    fake = FakeProvider([ModelTurn(text="Check the plan.")])
    marker = "fake-audit-marker-123"
    _, evs = _chat(client, auth_headers, fake, "203.0.113.5\n" + marker + "\n2222")
    pid = _plan(evs)["id"]
    row = session.get(AssistantPlan, pid)
    assert marker not in row.steps and marker in str(unpack(row.steps))
    reply = _events(client.post(f"/api/assistant/plans/{pid}/reject", headers=auth_headers))
    assert reply[0]["plan"]["status"] == "rejected"
    session.refresh(row)
    assert marker not in str(unpack(row.steps))


@pytest.mark.parametrize("method", ["revoke", "stale", "disable"])
def test_mcp_stale_approval_cannot_apply_changes(client, admin_user, auth_headers, session, method):
    t = _setup(client, auth_headers)
    _device(session)
    _node(session, name="🇩🇪 de-1")
    req = {"name": "route_device", "arguments": {"device": "tv", "country": "DE"}}
    assert not _rpc(client, t["token"], "tools/call", req).json()["result"]["isError"]
    pid = client.get("/api/assistant/plans", headers=auth_headers).json()[0]["id"]
    if method == "revoke":
        assert client.delete(f"/api/assistant/mcp/tokens/{t['id']}", headers=auth_headers).status_code == 204
        assert _rpc(client, t["token"], "ping").status_code == 401
        assert client.get("/api/assistant/plans", headers=auth_headers).json() == []
        assert session.get(AssistantPlan, pid).status == "rejected"
    elif method == "disable":
        _enable(client, auth_headers)
        client.patch("/api/assistant/settings", json={"mcp_enabled": False}, headers=auth_headers)
    else:
        token = session.get(McpToken, t["id"])
        token.revoked = True
        session.commit()
    assert client.post(f"/api/assistant/plans/{pid}/approve", headers=auth_headers).status_code == 409
    assert session.exec(select(RoutingRule)).all() == []


def test_upgrade_protects_legacy_records(client, session):
    import asyncio
    from app.assistant.storage import protect_history
    from app.models import Settings
    flag = session.exec(select(Settings).where(Settings.key == "assistant_history_protected_v1")).first()
    if flag:
        session.delete(flag)
    marker = new_token()
    conv = AssistantConversation(title=marker, redaction_map=json.dumps({"key": marker}))
    session.add(conv)
    session.flush()
    msg = AssistantMessage(conversation_id=conv.id, role="user", content=json.dumps({"content": marker}))
    pending = AssistantPlan(conversation_id=conv.id, steps=json.dumps([{"password": marker}]))
    rejected = AssistantPlan(conversation_id=conv.id, steps=pending.steps, status="rejected")
    session.add_all([msg, pending, rejected])
    session.commit()
    asyncio.run(protect_history())
    asyncio.run(protect_history())
    session.expire_all()
    assert marker not in str([conv.title, conv.redaction_map, msg.content, pending.steps, rejected.steps])
    assert marker in str(unpack(pending.steps)) and marker not in str(unpack(rejected.steps))


def test_damaged_plan_cannot_execute_and_can_be_rejected(client, admin_user, auth_headers, session):
    _enable(client, auth_headers)
    conversation = AssistantConversation()
    session.add(conversation)
    session.flush()
    plan = AssistantPlan(conversation_id=conversation.id, steps="sealed:v1:corrupt")
    session.add(plan)
    session.commit()
    assert client.get("/api/assistant/plans", headers=auth_headers).status_code == 200
    assert client.post(f"/api/assistant/plans/{plan.id}/approve", headers=auth_headers).status_code == 409
    assert client.post(f"/api/assistant/plans/{plan.id}/reject", headers=auth_headers).status_code == 200
    session.refresh(plan)
    assert plan.status == "rejected"
