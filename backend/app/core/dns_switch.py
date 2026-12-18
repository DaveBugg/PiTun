"""Independent DoH health checks. Never rotates the traffic node or reloads Xray."""
import asyncio
import logging
import time

from sqlmodel.ext.asyncio.session import AsyncSession

from app.config import settings
from app.core import dns_policy
from app.core.dns_candidates import Exit, Plan, plan_for
from app.core.dns_tunnel import Tunnel, bridge
from app.database import get_async_engine

logger = logging.getLogger(__name__)

INTERVAL = 15
RETRY = 3
COOLDOWN = 90
BATCH = 5


async def load_plan() -> Plan | None:
    from app.api.dns import _get_settings_map
    from app.core.xray import xray_manager
    if not xray_manager.is_running:
        return None
    async with AsyncSession(get_async_engine()) as session:
        opts = await _get_settings_map(session)
        if dns_policy.pool_key(opts):
            return await plan_for(session, opts)
    return None


class DnsSwitch:
    def __init__(self):
        self.current: Tunnel | None = None
        self.reason = "waiting"
        self.last_check: int | None = None
        self.last_change: int | None = None
        self.count = 0
        self.failures = 0
        self._returning: Exit | None = None
        self._skip: dict[int, float] = {}
        self._scope = None
        self._listener: asyncio.Server | None = None
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._seq = 0

    @property
    def tag(self) -> str | None:
        if self.current and self.current.alive:
            return f"node-{self.current.node.id}"
        return None

    def status(self) -> dict:
        return {"outbound": self.tag, "name": self.current.node.name if self.current and self.tag else None,
                "reason": self.reason, "candidates": self.count, "last_check": self.last_check,
                "last_change": self.last_change, "failures": self.failures}

    def start(self):
        if not self._task or self._task.done():
            self._wake = asyncio.Event()
            self._task = asyncio.create_task(self._loop(), name="dns-switch")

    def refresh(self):
        self._wake.set()

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self._reset()

    async def _reset(self):
        if self._listener:
            self._listener.close()
            await self._listener.wait_closed()
            self._listener = None
        await self._use(None, "waiting")
        self.count = 0
        self._scope = None
        self._skip.clear()

    async def _serve(self, reader, writer):
        await bridge(reader, writer, self.current)

    async def _loop(self):
        while True:
            self._wake.clear()
            delay = INTERVAL
            try:
                plan = await load_plan()
                if plan is None:
                    if self._listener or self.current:
                        await self._reset()
                    delay = 5
                else:
                    if not self._listener:
                        self._listener = await asyncio.start_server(
                            self._serve, "127.0.0.1", settings.dns_switch_port)
                    delay = await self.step(plan)
            except Exception as exc:
                self.reason = "error"
                logger.warning("DNS switch unavailable (%s)", type(exc).__name__)
                delay = RETRY
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except asyncio.TimeoutError:
                pass

    async def _use(self, new: Tunnel | None, reason: str):
        old, self.current = self.current, new
        self.reason = reason
        self.failures = 0
        self._returning = None
        if old is not new:
            self.last_change = int(time.time())
            logger.info("DNS switch: %s (%s)", self.tag or "no exit", reason)
            if old:
                await old.close()

    async def _check(self, hop: Tunnel) -> bool:
        self._seq += 1
        name = "example.com" if self._seq % 2 else "example.org"
        try:
            return await asyncio.wait_for(hop.check(name), timeout=min(12, 5 * len(hop.servers)))
        except Exception:
            return False
        finally:
            self.last_check = int(time.time())

    async def _try(self, node: Exit, plan: Plan, reason: str, *, returning=False) -> bool:
        hop = Tunnel(node, plan.servers)
        try:
            try:
                await hop.open()
                ok = await self._check(hop)
            except Exception:
                ok = False
            if not ok:
                if node.id == plan.primary:
                    self._returning = None
                else:
                    self._skip[node.id] = time.monotonic() + COOLDOWN
                return False
            if returning and self._returning != node:
                self._returning = node
                self.reason = "recovering"
                return False
            if self._wake.is_set():
                return False
            # A subscription or exclusion can change while a probe is running.
            if self._task:
                latest = await load_plan()
                if (not latest or latest.source != plan.source or latest.primary != plan.primary
                        or latest.servers != plan.servers or node not in latest.candidates):
                    self.refresh()
                    return False
            await self._use(hop, reason)
            return True
        finally:
            if self.current is not hop:
                await hop.close()

    async def step(self, plan: Plan) -> int:
        """One pass with two strikes, bounded retries and two independent recovery probes."""
        scope = (plan.source, plan.primary, plan.servers)
        if self._scope != scope:
            self._scope = scope
            self._skip.clear()
            self._returning = None
        self.count = len(plan.candidates)
        preferred = next((n for n in plan.candidates if n.id == plan.primary), None)
        if not preferred:
            self._returning = None
        if self.current and (self.current.node not in plan.candidates or self.current.servers != plan.servers):
            # A revoked or replaced node must never receive more traffic.
            await self._use(None, "changed")
        if self.current:
            hop = self.current
            if await self._check(hop):
                self.failures = 0
                if preferred and preferred != hop.node:
                    await self._try(preferred, plan, "restored", returning=True)
                    if self.current is hop and not self._returning:
                        self.reason = "fallback"
                elif self.reason in ("checking", "recovering", "error"):
                    self.reason = "selected" if not plan.primary else "primary" if preferred else "fallback"
                return INTERVAL
            self.failures += 1
            self.reason = "checking"
            if self.failures < 2 and hop.alive:
                return RETRY
            if hop.node.id != plan.primary:
                self._skip[hop.node.id] = time.monotonic() + COOLDOWN
            avoid = hop.node.id
            await self._use(None, "searching")
        else:
            avoid = None

        now = time.monotonic()
        self._skip = {nid: t for nid, t in self._skip.items() if t > now}
        choices = [n for n in plan.candidates if n.id != avoid and n.id not in self._skip]
        self.reason = "searching"
        for node in choices[:BATCH]:
            if self._wake.is_set():
                return RETRY
            reason = "selected" if not plan.primary else "primary" if node.id == plan.primary else "fallback"
            if await self._try(node, plan, reason):
                return INTERVAL
        self.reason = "unavailable"
        return RETRY if len(choices) > BATCH or avoid else INTERVAL


dns_switch = DnsSwitch()
