"""Confidential assistant state. Only pending plans need the original inputs."""
from __future__ import annotations

import json
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.assistant.redact import mask_fields, scrub_credentials
from app.assistant.settings import encrypt, decrypt
from app.models import AssistantConversation, AssistantMessage, AssistantPlan, McpToken, Settings

_PREFIX = "sealed:v1:"
_REQUIRED = object()


class ProtectedStateError(ValueError):
    """The record cannot safely be used to execute a plan."""


def seal(value) -> str:
    return _PREFIX + encrypt(json.dumps(value, ensure_ascii=False, default=str))


def unpack(raw: str, *, fallback: Any = _REQUIRED) -> Any:
    """Support records created before encryption. Never execute undecipherable steps."""
    if raw.startswith(_PREFIX):
        raw = decrypt(raw[len(_PREFIX):])
    try:
        return json.loads(raw)
    except ValueError as exc:
        if fallback is not _REQUIRED:
            return fallback
        raise ProtectedStateError("Cannot read protected assistant data. Check SECRET_KEY.") from exc


def new_plan(cid: int, title: str, summary: str, steps: list, before: list) -> AssistantPlan:
    return AssistantPlan(conversation_id=cid, title=scrub_credentials(title),
                         summary=scrub_credentials(summary), steps=seal(steps),
                         before=seal(mask_fields(before)))


def active_mcp_conversations():
    return select(AssistantConversation.id).where(
        AssistantConversation.source == "mcp",
        col(AssistantConversation.mcp_token_id).in_(select(McpToken.id).where(
            col(McpToken.revoked).is_(False), McpToken.scope == "plan")),
    )


async def protect_history() -> None:
    """One transactional upgrade of pre-encryption history, before serving requests."""
    from app.database import get_async_engine
    marker = "assistant_history_protected_v1"
    async with AsyncSession(get_async_engine()) as session:
        if (await session.exec(select(Settings.id).where(Settings.key == marker))).first() is not None:
            return
        for c in (await session.exec(select(AssistantConversation))).all():
            c.title = scrub_credentials(c.title)
            c.summary = scrub_credentials(c.summary)
            if c.redaction_map and c.redaction_map != "{}" and not c.redaction_map.startswith(_PREFIX):
                # Preserve even a damaged legacy value without letting it
                # prevent the rest of the appliance from starting.
                c.redaction_map = _PREFIX + encrypt(c.redaction_map)
        revoked = set((await session.exec(select(AssistantConversation.id).where(
            AssistantConversation.source == "mcp",
            col(AssistantConversation.id).not_in(active_mcp_conversations())))).all())
        for p in (await session.exec(select(AssistantPlan))).all():
            if p.status == "pending" and p.conversation_id in revoked:
                p.status = "rejected"
            p.title, p.summary = scrub_credentials(p.title), scrub_credentials(p.summary)
            for field in ("steps", "before", "results", "undo"):
                raw = getattr(p, field)
                if raw and raw != "[]" and not raw.startswith(_PREFIX):
                    try:
                        value = unpack(raw)
                    except ProtectedStateError:
                        if p.status == "pending":
                            p.status = "rejected"
                        setattr(p, field, _PREFIX + encrypt(raw))
                        continue
                    if field in ("before", "results") or (field == "steps" and p.status != "pending"):
                        value = mask_fields(value)
                    setattr(p, field, seal(value))
        # Page through messages, including installations with many screenshots.
        last = 0
        while True:
            rows = (await session.exec(select(AssistantMessage).where(
                col(AssistantMessage.id) > last, AssistantMessage.role == "user")
                .order_by(AssistantMessage.id).limit(16))).all()
            if not rows:
                break
            for row in rows:
                assert row.id is not None
                last = row.id
                msg = unpack(row.content, fallback=None)
                if not isinstance(msg, dict):
                    continue
                content = msg.get("content")
                if isinstance(content, str) and (clean := scrub_credentials(content)) != content:
                    msg["content"] = clean
                    row.content = json.dumps(msg, ensure_ascii=False)
            await session.flush()
        session.add(Settings(key=marker, value="1"))
        await session.commit()
