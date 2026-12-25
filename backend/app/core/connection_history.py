"""TCP activity in independent Xray processes. All observations originate on the event loop."""
import asyncio
import logging
import time
from collections import Counter, deque
from datetime import datetime
from typing import NamedTuple, Optional

from sqlalchemy import delete, func, or_
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.database import get_async_engine
from app.models import ConnectionBucket, ConnectionCheckFailure, ConnectionSwitch, EndpointConnectionBucket

logger = logging.getLogger(__name__)
# (width of a displayed bin, number of bins). Fine history is deliberately short.
PERIODS = {"15m": (5, 180), "1h": (60, 60), "24h": (300, 288), "7d": (3600, 168)}
WEEK = 7 * 86400
LIVE_SECONDS = 15


# created_at remains stable across renames and restarts. IDs alone can be reused.
EndpointKey = tuple[int, datetime]
Snapshot = dict[tuple[int, int], tuple[int, int]]


class _Counters:
    """One traffic stream. No settings, process controls or failover state."""

    def __init__(self) -> None:
        self._live: dict[int, dict[int, list[int]]] = {}
        self._pending: dict[tuple[int, int], list[int]] = {}

    def observe(self, node_id: int, error: bool) -> None:
        now = int(time.time())
        if now not in self._live:
            self._live = {t: rows for t, rows in self._live.items() if now - LIVE_SECONDS < t <= now}
            self._live[now] = {}
        index = 1 if error else 0
        self._live[now].setdefault(node_id, [0, 0])[index] += 1
        key = (now - now % 5, node_id)
        # Bound the retry buffer even during a persistent disk failure.
        if len(self._pending) < 20000 or key in self._pending:
            self._pending.setdefault(key, [0, 0])[index] += 1

    def error_count(self, node_id: int, now: int) -> int:
        return sum(rows[node_id][1] for t, rows in self._live.items()
                   if now - LIVE_SECONDS < t <= now and node_id in rows)

    def live_nodes(self, now: int) -> dict:
        rows: dict[int, dict] = {}
        for ts, traffic in self._live.items():
            pos = ts - now + LIVE_SECONDS - 1
            if not 0 <= pos < LIVE_SECONDS:
                continue
            for nid, (attempts, errors) in traffic.items():
                if nid not in rows:
                    rows[nid] = {"attempts": 0, "errors": [0] * LIVE_SECONDS}
                rows[nid]["attempts"] += attempts
                rows[nid]["errors"][pos] = errors
        return rows

    def snapshot(self) -> Snapshot:
        return {key: (value[0], value[1]) for key, value in self._pending.items()}

    def acknowledge(self, snapshot: Snapshot) -> None:
        for key, (attempts, errors) in snapshot.items():
            pair = self._pending[key]
            pair[0] -= attempts
            pair[1] -= errors
            if pair == [0, 0]:
                del self._pending[key]

    def idle(self, now: int) -> bool:
        return not self._pending and not any(ts > now - LIVE_SECONDS for ts in self._live)

    def merge_pending(self, start: int, now: int, node_id: Optional[int], step: int,
                      attempts: Counter[int], errors: Counter[int]) -> None:
        for (ts, nid), (a, e) in self._pending.items():
            if start <= ts <= now and node_id in (None, nid):
                attempts[ts - ts % step] += a
                errors[ts - ts % step] += e


async def _write_counts(session: AsyncSession, snapshot: Snapshot, endpoint: Optional[EndpointKey]) -> None:
    if not snapshot:
        return
    totals: dict[tuple[int, int, int], list[int]] = {}
    for (ts, node_id), (attempts, errors) in snapshot.items():
        for step in (5, 60):
            bucket = totals.setdefault((step, ts - ts % step, node_id), [0, 0])
            bucket[0] += attempts
            bucket[1] += errors
    table = ConnectionBucket.__table__ if endpoint is None else EndpointConnectionBucket.__table__
    scope = {} if endpoint is None else {"endpoint_id": endpoint[0], "endpoint_created_at": endpoint[1]}
    statement = insert(table)
    upsert = statement.on_conflict_do_update(
        index_elements=list(table.primary_key.columns),
        set_={"attempts": table.c.attempts + statement.excluded.attempts,
              "errors": table.c.errors + statement.excluded.errors},
    )
    await session.execute(upsert, [
        dict(**scope, resolution=step, ts=ts, node_id=nid, attempts=a, errors=e)
        for (step, ts, nid), (a, e) in totals.items()
    ])


class _Phase(NamedTuple):
    node_id: int
    state: str
    until: int
    errors: int
    cause: Optional[str]
    failed_checks: Optional[int]


class ConnectionHistory:
    """One batching loop. Only the main stream has phases and switch markers."""

    def __init__(self) -> None:
        self._main = _Counters()
        self._endpoints: dict[EndpointKey, _Counters] = {}
        self._changes: deque[dict] = deque(maxlen=256)
        self._checks: deque[dict] = deque(maxlen=512)
        self._lock = asyncio.Lock()
        self._last_trim = 0
        self._task: Optional[asyncio.Task] = None
        self._wake = asyncio.Event()
        self._stopping = False
        self._phase: Optional[_Phase] = None
        self._last_switch: Optional[dict] = None
        self.monitor_pid: Optional[int] = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping = False
            self._wake = asyncio.Event()
            self._task = asyncio.create_task(self._loop(), name="connection-history")

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        if self._task:
            await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            stopping = self._stopping
            try:
                await self.flush()
            except Exception as exc:
                logger.warning("Connection history write failed (%s)", type(exc).__name__)
            if stopping:
                return
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass

    def observe(self, node_id: int, error: bool) -> None:
        self._main.observe(node_id, error)

    def observe_endpoint(self, key: EndpointKey, node_id: int, error: bool) -> None:
        if key not in self._endpoints:
            self._endpoints[key] = _Counters()
        self._endpoints[key].observe(node_id, error)

    def endpoint_nodes(self, key: EndpointKey, now: int) -> dict:
        stream = self._endpoints.get(key)
        return stream.live_nodes(now) if stream else {}

    def failed_check(self, node_id: int, cause: str, failures: int = 1) -> None:
        self._checks.append(dict(ts=int(time.time()), node_id=node_id, cause=cause, failures=failures))
        self._wake.set()

    def phase(self, node_id: int, state: str, *, duration: int = 120, errors: int = 0,
              cause: Optional[str] = None, failed_checks: Optional[int] = None) -> None:
        now = int(time.time())
        self._phase = _Phase(node_id, state, now + duration, errors or self._main.error_count(node_id, now),
                             cause, failed_checks)

    def clear_phase(self, node_id: int) -> None:
        if self._phase and self._phase.node_id == node_id:
            self._phase = None

    async def after_reload(self, old_pid: Optional[int], previous_id: int, next_id: int, reason: str) -> None:
        """A DB change alone is not proof of a manual or fallback switch."""
        import json
        from pathlib import Path
        from app.config import settings
        from app.core import xray_api
        from app.core.xray import xray_manager

        pid = xray_manager.pid
        if not old_pid or not pid or old_pid == pid or previous_id == next_id:
            return
        try:
            config = json.loads(Path(settings.xray_config_path).read_bytes())
            rule = next(r for r in config["routing"]["rules"] if "speed-probe" in r.get("inboundTag", []))
            target = f"node-{next_id}"
            if rule.get("balancerTag"):
                confirmed = await xray_api.balancer_is_pinned(rule["balancerTag"], target)
            else:
                confirmed = rule.get("outboundTag") == target and any(o.get("tag") == target for o in config["outbounds"])
            if confirmed and xray_manager.pid == pid:
                self.switched(previous_id, next_id, reason)
        except Exception as exc:
            logger.debug("Switch marker unavailable (%s)", type(exc).__name__)

    def switched(self, previous_id: int, next_id: int, reason: str) -> None:
        if previous_id == next_id:
            return
        now = int(time.time())
        errors = self._main.error_count(previous_id, now)
        phase = self._phase
        details = {}
        if phase and phase.node_id == previous_id and phase.until > now:
            if phase.state == "reserve" and reason == "rotation":
                reason = "failover"
            if reason == "failover":
                errors = max(errors, phase.errors)
                if phase.cause:
                    details = dict(cause=phase.cause, failed_checks=phase.failed_checks)
        self._phase = None
        self._last_switch = dict(ts=now, previous_id=previous_id, next_id=next_id, reason=reason, errors=errors, **details)
        self._changes.append(self._last_switch)
        self._wake.set()

    def live(self, pid: Optional[int]) -> dict:
        now = int(time.time())
        phase = self._phase
        return {
            "ts": now, "nodes": self._main.live_nodes(now),
            "state": "stopped" if not pid else "running" if self.monitor_pid == pid else "disabled",
            "phase": {"node_id": phase.node_id, "state": phase.state} if phase and phase.until > now else None,
            "last_switch": self._last_switch,
        }

    async def flush(self) -> None:
        async with self._lock:
            now = int(time.time())
            trim = now - self._last_trim >= 300
            # Keep each stream visible until the transaction has committed.
            snapshot = self._main.snapshot()
            endpoints = {key: c.snapshot() for key, c in self._endpoints.items()}
            changes = list(self._changes)
            checks = list(self._checks)
            if not snapshot and not any(endpoints.values()) and not changes and not checks and not trim:
                return
            async with AsyncSession(get_async_engine()) as session:
                await _write_counts(session, snapshot, None)
                for key, counts in endpoints.items():
                    await _write_counts(session, counts, key)
                for marker in changes:
                    session.add(ConnectionSwitch(**marker))
                for check in checks:
                    session.add(ConnectionCheckFailure(**check))
                if trim:
                    for resolution, age in ((5, 900), (60, WEEK)):
                        for model in (ConnectionBucket, EndpointConnectionBucket):
                            await session.execute(delete(model).where(
                                col(model.resolution) == resolution,
                                col(model.ts) < now - age,
                            ))
                    await session.execute(delete(ConnectionSwitch).where(col(ConnectionSwitch.ts) < now - WEEK))
                    await session.execute(delete(ConnectionCheckFailure).where(col(ConnectionCheckFailure.ts) < now - WEEK))
                await session.commit()
            if trim:
                self._last_trim = now
            self._main.acknowledge(snapshot)
            for key, counts in endpoints.items():
                stream = self._endpoints[key]
                stream.acknowledge(counts)
                if stream.idle(now):
                    del self._endpoints[key]
            for marker in changes:
                if self._changes and self._changes[0] is marker:
                    self._changes.popleft()
            for check in checks:
                if self._checks and self._checks[0] is check:
                    self._checks.popleft()

    async def history(self, session: AsyncSession, period: str, node_id: Optional[int], *,
                      endpoint: Optional[EndpointKey] = None) -> dict:
        step, count = PERIODS[period]
        now = int(time.time())
        start = now - now % step - (count - 1) * step
        resolution = 5 if step == 5 else 60
        attempts: Counter[int] = Counter()
        errors: Counter[int] = Counter()
        model = ConnectionBucket if endpoint is None else EndpointConnectionBucket
        stamp = col(model.ts)
        group = stamp - stamp % step
        buckets = select(group, func.sum(model.attempts), func.sum(model.errors)).where(
            col(model.resolution) == resolution, stamp >= start, stamp <= now,
        ).group_by(group)
        if endpoint is not None:
            buckets = buckets.where(col(EndpointConnectionBucket.endpoint_id) == endpoint[0],
                                    col(EndpointConnectionBucket.endpoint_created_at) == endpoint[1])
        if node_id is not None:
            buckets = buckets.where(col(model.node_id) == node_id)
        async with self._lock:
            for ts, a, e in (await session.exec(buckets)).all():
                attempts[ts] += a
                errors[ts] += e
            markers = []
            checks = []
            if endpoint is None:
                markers = await self._markers(session, start, now, node_id)
                checks = await self._failed_checks(session, start, now, node_id, step)
            stream = self._main if endpoint is None else self._endpoints.get(endpoint)
            if stream:
                stream.merge_pending(start, now, node_id, step, attempts, errors)
        return {
            "start": start, "step": step, "until": now, "switches": markers[:500],
            "checks": checks,
            "points": [{"attempts": attempts[t], "errors": errors[t]}
                       for t in range(start, start + step * count, step)],
        }

    async def _failed_checks(self, session: AsyncSession, start: int, now: int,
                             node_id: Optional[int], step: int) -> list:
        model = ConnectionCheckFailure
        stamp = col(model.ts)
        group = stamp - stamp % step
        rows = select(group, model.node_id, model.cause, func.sum(model.failures)).where(
            stamp >= start, stamp <= now,
        ).group_by(group, model.node_id, model.cause)
        if node_id is not None:
            rows = rows.where(col(model.node_id) == node_id)
        counts = Counter({(ts, nid, cause): n for ts, nid, cause, n in (await session.exec(rows)).all()})
        for check in self._checks:
            ts, nid = check["ts"], check["node_id"]
            if start <= ts <= now and node_id in (None, nid):
                counts[ts - ts % step, nid, check["cause"]] += check["failures"]
        return [dict(ts=ts, node_id=nid, cause=cause, failures=n)
                for (ts, nid, cause), n in sorted(counts.items())]

    async def _markers(self, session: AsyncSession, start: int, now: int, node_id: Optional[int]) -> list:
        switches = select(ConnectionSwitch).where(
            col(ConnectionSwitch.ts) >= start, col(ConnectionSwitch.ts) <= now,
        ).order_by(col(ConnectionSwitch.ts).desc(), col(ConnectionSwitch.id).desc())
        if node_id is not None:
            switches = switches.where(or_(col(ConnectionSwitch.previous_id) == node_id,
                                          col(ConnectionSwitch.next_id) == node_id))
        recent = (await session.exec(switches.limit(500))).all()
        markers = [m for m in reversed(self._changes)
                   if start <= m["ts"] <= now and node_id in (None, m["previous_id"], m["next_id"])]
        markers.extend(r.model_dump(exclude={"id"}, exclude_none=True) for r in recent)
        return markers


connection_history = ConnectionHistory()
