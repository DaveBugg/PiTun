"""Opt-in dispatch statistics. The log pumps only update bounded memory."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from collections import OrderedDict
from weakref import WeakSet

from sqlalchemy import literal_column
from sqlalchemy.dialects.sqlite import insert
from sqlmodel import col, delete, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import domain_stats as dns
from app.core.connection_history import EndpointKey, WEEK
from app.core.destination_sources import DEVICE_SETTING, Source, SourceTracker, device_directory, read_owners
from app.core.xray_failures import _ERROR, _PREFIX, XrayConnectionObserver, is_dial_failure
from app.database import get_async_engine
from app.models import DestinationBucket as Bucket, Node, ProxyEndpoint

log = logging.getLogger(__name__)
KEY_ENABLED = "collect_destinations"
MAX_ROWS = 50_000
MAX_PENDING = 10_000
INTERVAL = 10
_DISPATCH = re.compile(
    _PREFIX + r"app/dispatcher: taking detour \[(node-\d{1,18}|direct|block)\] "
    r"for \[(tcp|udp):(\[[a-fA-F0-9:.]{1,45}\]|[a-zA-Z0-9._-]{1,254}):(\d{1,5})\]$"
)
_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
Key = tuple[int, str, str, str, str, int, Source]


def scope_id(key: EndpointKey | None) -> str:
    return f"ep-{key[0]}@{key[1].replace(tzinfo=None).isoformat()}" if key else "main"


def normalize(raw: str) -> str | None:
    name = raw.strip("[]").lower().rstrip(".")
    if ":" in name or name.replace(".", "").isdecimal():
        try:
            ip = ipaddress.ip_address(name)
        except ValueError:
            return None
        if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip in dns._FAKEDNS:
            return None
        return str(ip)
    if dns.clean_domain(name) and all(_LABEL.fullmatch(part) for part in name.split(".")):
        return name
    return None


class DestinationObserver:
    """One per process lifetime. Never sends a signal to the health checker."""

    def __init__(self, endpoint: EndpointKey | None = None):
        self.scope = scope_id(endpoint)
        self.sources = SourceTracker(endpoint is not None)
        self.pending: OrderedDict[str, tuple[float, Key]] = OrderedDict()
        destination_stats.observers.add(self)

    def feed(self, line: str, now: float) -> None:
        if not destination_stats.enabled:
            return
        try:
            self._parse(line, now)
        except Exception as exc:
            # Even a broken collector must not interrupt stdout draining.
            if not destination_stats.parse_error:
                log.warning("Destination observation failed (%s)", type(exc).__name__)
                destination_stats.parse_error = True

    def _parse(self, line: str, now: float) -> None:
        if destination_stats.by_device:
            self.sources.feed(line, now, destination_stats.owners)
        if "app/dispatcher: taking detour" in line:
            match = _DISPATCH.match(line)
            if not match:
                return
            session, route, network, raw, port_str = match.groups()
            self.pending.pop(session, None)
            port = int(port_str)
            if not 0 < port <= 65535 or port == 53:
                return
            host = normalize(raw)
            if not host:
                return
            ts = int(time.time())
            client = self.sources.dispatch(session, now, (host, route, network, port)) if destination_stats.by_device else "off"
            key = (ts - ts % 3600, host, self.scope, route, network, port, client)
            if destination_stats.record(key, ts) and route != "block":
                self.pending[session] = (now, key)
                if len(self.pending) > XrayConnectionObserver.MAX_PENDING:
                    self.pending.popitem(last=False)
        elif "failed to process outbound traffic" in line:
            error = _ERROR.match(line)
            if not error:
                return
            pair = self.pending.pop(error[1], None)
            if not pair or now - pair[0] > XrayConnectionObserver.MAX_AGE:
                return
            if is_dial_failure(line, error.end()):
                destination_stats.record(pair[1], int(time.time()), error=True)


async def _filters(session: AsyncSession) -> dns.DomainFilters:
    return await dns.DomainFilters.load(session, await dns.get_config(session), include_ips=True)


class DestinationStats:
    def __init__(self):
        self.enabled = False
        self.by_device = False
        self.owners: dict[str, str] = {}
        self.parse_error = False
        self.write_error = False
        self.dropped = 0
        self.observers: WeakSet[DestinationObserver] = WeakSet()
        self.pending: dict[Key, list[int]] = {}
        self.lock = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.wake = asyncio.Event()
        self.last_prune = 0

    async def start(self) -> None:
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.enabled = False
        self.by_device = False
        try:
            async with AsyncSession(get_async_engine()) as session:
                self.enabled = await dns._get(session, KEY_ENABLED, "false") == "true"
                self.by_device = self.enabled and await dns._get(session, DEVICE_SETTING, "false") == "true"
            if self.by_device:
                self.owners = await asyncio.to_thread(read_owners)
        except Exception as exc:
            log.warning("Destination settings unavailable (%s)", type(exc).__name__)
        self.task = asyncio.create_task(self._loop(), name="destination-stats")

    async def stop(self) -> None:
        self.wake.set()
        if self.task:
            await self.task
            self.task = None
        self.enabled = False
        self.by_device = False
        self.owners.clear()
        self._reset()

    def _reset(self) -> None:
        for observer in self.observers:
            observer.pending.clear()
            observer.sources.clear()
        self.pending.clear()
        self.dropped = 0
        self.parse_error = self.write_error = False

    async def _loop(self) -> None:
        while True:
            stopping = self.wake.is_set()
            try:
                cutoff = asyncio.get_running_loop().time() - XrayConnectionObserver.MAX_AGE
                for observer in self.observers:
                    while observer.pending and next(iter(observer.pending.values()))[0] < cutoff:
                        observer.pending.popitem(last=False)
                await self.flush()
            except Exception as exc:
                self.write_error = True
                log.warning("Destination flush failed (%s)", type(exc).__name__)
            if stopping:
                return
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=INTERVAL)
            except asyncio.TimeoutError:
                pass

    def record(self, key: Key, now: int, error: bool = False) -> bool:
        if len(self.pending) >= MAX_PENDING and key not in self.pending:
            self.dropped += 1
            return False
        row = self.pending.setdefault(key, [0, 0, 0])
        row[int(error)] += 1
        if not error:
            row[2] = now
        return True

    async def configure(self, session: AsyncSession, enabled: bool, by_device: bool | None = None) -> None:
        async with self.lock:
            track = enabled and (self.by_device if by_device is None else by_device)
            if track and not self.by_device:
                self.owners = await asyncio.to_thread(read_owners)
            await dns._set(session, KEY_ENABLED, str(enabled).lower())
            await dns._set(session, DEVICE_SETTING, str(track).lower())
            await session.commit()
            self.enabled = enabled
            self.by_device = track
            if not enabled:
                for observer in self.observers:
                    observer.pending.clear()
            if not track:
                try:
                    await self._flush()
                finally:
                    self.owners.clear()
                    for observer in self.observers:
                        observer.sources.clear()

    async def clear(self, session: AsyncSession) -> None:
        async with self.lock:
            await session.exec(delete(Bucket))
            await session.commit()
            self._reset()

    async def flush(self) -> None:
        async with self.lock:
            await self._flush()

    async def _flush(self) -> None:
        now = int(time.time())
        clock = asyncio.get_running_loop().time()
        for observer in self.observers:
            observer.sources.rotate(clock)
        batch, self.pending = self.pending, {}
        try:
            if self.by_device or self.owners:
                self.owners = await asyncio.to_thread(read_owners)
            if not batch and now - self.last_prune < 600:
                return
            async with AsyncSession(get_async_engine()) as session:
                if batch:
                    filters = await _filters(session)
                    await self._write(session, batch, filters.ignored, self.owners)
                await session.exec(delete(Bucket).where(Bucket.hour <= now - WEEK))
                if batch:
                    oldest = select(literal_column("rowid")).select_from(Bucket).order_by(
                        col(Bucket.last_seen).desc()
                    ).offset(MAX_ROWS)
                    await session.exec(delete(Bucket).where(literal_column("rowid").in_(oldest))
                                       .execution_options(synchronize_session=False))
                await session.commit()
            self.last_prune = now
            self.write_error = False
        except Exception:
            for key, (attempts, errors, ts) in batch.items():
                if len(self.pending) >= MAX_PENDING and key not in self.pending:
                    self.dropped += attempts
                    continue
                row = self.pending.setdefault(key, [0, 0, 0])
                row[0] += attempts
                row[1] += errors
                row[2] = max(ts, row[2])
            raise

    @staticmethod
    async def _write(session: AsyncSession, batch: dict[Key, list[int]], ignored: set[str],
                     owners: dict[str, str]) -> None:
        # A neighbour can be visible before Devices has discovered it. In that
        # case keep the address, not an opaque key with no usable display name.
        if owners:
            known = await device_directory(session)
            owners = {ip: key for ip, key in owners.items() if key == "local" or key in known}
        rows = [
            dict(hour=hour, host=host, scope=scope, route=route, network=network, port=port,
                 client=client if isinstance(client, str) else client.resolve(owners),
                 attempts=a, errors=e, last_seen=ts)
            for (hour, host, scope, route, network, port, client), (a, e, ts) in batch.items()
            if host not in ignored
        ]
        if not rows:
            return
        table = Bucket.__table__
        stmt = insert(table)
        await session.execute(stmt.on_conflict_do_update(
            index_elements=list(table.primary_key.columns),
            set_={"attempts": table.c.attempts + stmt.excluded.attempts,
                  "errors": table.c.errors + stmt.excluded.errors,
                  "last_seen": func.max(table.c.last_seen, stmt.excluded.last_seen)},
        ), rows)
        # An error can arrive after its original bucket was pruned or ignored.
        await session.exec(delete(Bucket).where(Bucket.attempts == 0))


destination_stats = DestinationStats()


async def rule_target(session: AsyncSession, raw: str, use: str) -> str | None:
    host = normalize(raw)
    if not host or (use == "domains") != bool(dns.clean_domain(host)):
        return None
    if host in (await _filters(session)).hidden:
        return None
    return (await session.exec(select(Bucket.host).where(
        Bucket.host == host, Bucket.hour > int(time.time()) - WEEK,
    ).limit(1))).first()


async def report(session: AsyncSession, scope: str, route: str, q: str, hours: int,
                 sort: str, limit: int, offset: int, device: str = "") -> dict:
    level = await dns._get(session, "log_level", "warning")
    filters = await _filters(session)
    cutoff = int(time.time()) - hours * 3600
    base = [Bucket.hour > cutoff, Bucket.scope == scope]
    if filters.hidden:
        base.append(~dns.names_in(filters.hidden, Bucket.host))
    directory = await device_directory(session)
    devices = {str(d["id"]): d for d in directory.values()}
    for key, hits in await session.exec(select(Bucket.client, func.sum(Bucket.attempts))
                                       .where(*base).group_by(Bucket.client)):
        if key in directory:
            directory[key]["attempts"] = hits
        else:
            devices[key] = {"ip": key[3:] if key.startswith("ip:") else None, "attempts": hits}
    if device:
        selected = next((key for key, d in directory.items() if str(d["id"]) == device), device)
        base.append(Bucket.client == selected)
    scopes = {"main": ""}
    for eid, created, name in await session.exec(select(ProxyEndpoint.id, ProxyEndpoint.created_at, ProxyEndpoint.name)):
        scopes[scope_id((eid, created))] = name
    # Keep retired endpoints distinct even after SQLite reuses their numeric IDs.
    for saved in await session.exec(select(Bucket.scope).distinct().where(Bucket.hour > cutoff)):
        scopes.setdefault(saved, "")
    names = {f"node-{nid}": name for nid, name in await session.exec(select(Node.id, Node.name))}
    attempts = func.sum(Bucket.attempts)
    errors = func.sum(Bucket.errors)
    last = func.max(Bucket.last_seen)
    routes = [
        {"tag": tag, "name": names.get(tag, ""), "attempts": count}
        for tag, count in await session.exec(
            select(Bucket.route, attempts).where(*base).group_by(Bucket.route).order_by(attempts.desc(), Bucket.route)
        )
    ]
    if q.strip():
        base.append(col(Bucket.host).contains(q.strip().lower(), autoescape=True))
    if route:
        base.append(Bucket.route == route)
    total, count, failed = (await session.exec(
        select(func.count(func.distinct(Bucket.host)), attempts, errors).where(*base)
    )).one()
    order = {"attempts": attempts, "errors": errors, "last_seen": last}[sort]
    page = await session.exec(
        select(Bucket.host, attempts, errors, last).where(*base).group_by(Bucket.host)
        .order_by(order.desc(), attempts.desc(), Bucket.host).offset(offset).limit(limit)
    )
    items = {
        host: dict(host=host, is_ip=not dns.clean_domain(host), attempts=a, errors=e, last_seen=ts, paths=[])
        for host, a, e, ts in page
    }
    if items:
        paths = await session.exec(
            select(Bucket.host, Bucket.route, Bucket.network, Bucket.port, Bucket.client, attempts, errors, last)
            .where(*base, col(Bucket.host).in_(items.keys()))
            .group_by(Bucket.host, Bucket.route, Bucket.network, Bucket.port, Bucket.client)
            .order_by(attempts.desc(), Bucket.route, Bucket.network, Bucket.port)
        )
        for host, tag, network, port, client, a, e, ts in paths:
            source = str(directory[client]["id"]) if client in directory else client
            items[host]["paths"].append(dict(route=tag, network=network, port=port, device=source,
                                            attempts=a, errors=e, last_seen=ts))
    return dict(
        enabled=destination_stats.enabled, log_level_ok=level in {"warning", "info", "debug"},
        degraded=destination_stats.write_error or destination_stats.parse_error,
        dropped=destination_stats.dropped, max_rows=MAX_ROWS, interval=INTERVAL,
        by_device=destination_stats.by_device, devices=devices,
        scopes=scopes, routes=routes, total=total, attempts=count or 0, errors=failed or 0,
        items=list(items.values()), at=int(time.time()),
    )
