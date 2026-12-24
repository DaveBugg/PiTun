"""Background scheduler for NodeCircle automatic rotation."""
import asyncio
import json
import logging
import random
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import circle_filters as cf
from app.core.endpoints import endpoint_assigned_node_ids
from app.database import get_async_engine
from app.models import NodeCircle, Node, Settings as DBSettings, Subscription

logger = logging.getLogger(__name__)

_CHECK_INTERVAL = 15


async def _get_active_node(session) -> Optional[Node]:
    """Resolve the system's current active node from Settings, or None.

    Used by smart-skip to check the ACTUAL active node's health rather than
    trusting the circle's `current_index`, which can drift from it.
    """
    setting = (await session.exec(
        select(DBSettings).where(DBSettings.key == "active_node_id")
    )).first()
    if not setting or not setting.value:
        return None
    try:
        return await session.get(Node, int(setting.value))
    except (ValueError, TypeError):
        return None


class CircleScheduler:
    def __init__(self) -> None:
        self._speed_tokens: dict[int, float] = {}
        # node id -> (loop time until which a node that just failed its internet
        # check is not probed again, whether its port still answered). A rotation
        # would otherwise walk the same dead nodes first every time.
        self._dead_until: dict[int, tuple[float, bool]] = {}
        self._outcome: dict[int, str] = {}
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._next_rotate: dict[int, datetime] = {}
        # Per-circle lock to serialise rotations of the same circle. The
        # scheduler tick and the API "rotate now" endpoint can both
        # invoke `rotate_circle()` concurrently — without this lock, two
        # parallel probe loops could each select a different candidate
        # and both write `active_node_id`, leaving xray with the
        # outbound from the second writer but the circle.current_index
        # of the first. Per-circle (not global) so rotations of
        # different circles don't queue behind each other.
        self._rotate_locks: dict[int, asyncio.Lock] = {}

    def _note(self, circle_id: int, text: str) -> None:
        """What this rotation attempt decided, for `last_check_result`."""
        self._outcome[circle_id] = text[:200]

    async def _save_outcome(self, circle_id: int, rotated: bool) -> None:
        text = self._outcome.pop(circle_id, None) or ("rotated" if rotated else "kept the current node")
        try:
            async with AsyncSession(get_async_engine()) as session:
                circle = await session.get(NodeCircle, circle_id)
                if circle is None:
                    return
                circle.last_checked = datetime.now(tz=timezone.utc)
                circle.last_check_result = text
                session.add(circle)
                await session.commit()
        except Exception as exc:  # noqa: BLE001 — bookkeeping only
            logger.debug("NodeCircle %d: could not store the check outcome: %s", circle_id, type(exc).__name__)

    def _get_rotate_lock(self, circle_id: int) -> asyncio.Lock:
        lock = self._rotate_locks.get(circle_id)
        if lock is None:
            lock = asyncio.Lock()
            self._rotate_locks[circle_id] = lock
        return lock

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop())
            logger.info("Circle scheduler started")

    def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except Exception as exc:
                logger.exception("Circle scheduler error: %s", exc)
            await asyncio.sleep(_CHECK_INTERVAL)

    async def _tick(self) -> None:
        async with AsyncSession(get_async_engine()) as session:
            circles = (await session.exec(
                select(NodeCircle).where(NodeCircle.enabled == True)  # noqa: E712
            )).all()
            circle_data = []
            for c in circles:
                circle_data.append({
                    "id": c.id, "name": c.name,
                    "node_ids": json.loads(c.node_ids) if isinstance(c.node_ids, str) else c.node_ids,
                    "mode": c.mode,
                    "interval_min": c.interval_min,
                    "interval_max": c.interval_max,
                    "current_index": c.current_index,
                    "last_rotated": c.last_rotated,
                })

        live_ids = {cd["id"] for cd in circle_data}
        for stale_id in list(self._next_rotate.keys()):
            if stale_id not in live_ids:
                del self._next_rotate[stale_id]
        # Same cleanup for rotation locks — parity with `_next_rotate`.
        # Locks for deleted/disabled circles aren't held (we drop them
        # while they're free), so this is just memory hygiene.
        for stale_id in list(self._rotate_locks.keys()):
            if stale_id not in live_ids:
                self._rotate_locks.pop(stale_id, None)

        now = datetime.now(tz=timezone.utc)
        for cd in circle_data:
            cid = cd["id"]
            if not cd["node_ids"] or len(cd["node_ids"]) < 2:
                continue

            if cid not in self._next_rotate:
                interval = self._calc_interval(cd)
                if cd["last_rotated"]:
                    last = cd["last_rotated"]
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    self._next_rotate[cid] = last + timedelta(minutes=interval)
                else:
                    self._next_rotate[cid] = now

            if now >= self._next_rotate[cid]:
                await self.rotate_circle(cid, from_scheduler=True)
                interval = self._calc_interval(cd)
                self._next_rotate[cid] = now + timedelta(minutes=interval)
                logger.debug("NodeCircle %d: next rotation in %.1f minutes", cid, interval)

    def _calc_interval(self, cd: dict) -> float:
        if cd["interval_min"] == cd["interval_max"]:
            return cd["interval_min"]
        return random.uniform(cd["interval_min"], cd["interval_max"])

    # Probe retry to absorb transient SYN drops / brief packet loss.
    # 0.6s delay between attempts is enough that congestion windows
    # have a chance to recover, but short enough that worst-case
    # (all candidates dead + retries) still fits the 20s deadline for
    # circles with up to ~3 candidates.
    _PROBE_MAX_ATTEMPTS = 2
    _PROBE_RETRY_DELAY_S = 0.6

    # Hard timeout for one rotation attempt. Bounds:
    #   - the API "rotate now" request — UI can't hang forever
    #   - the scheduler tick — `_loop` keeps moving even if a single
    #     rotation goes pathologically slow.
    # On timeout we abort cleanly; the next scheduler tick will retry
    # normally (no permanent broken state).
    _ROTATE_DEADLINE_S = 20.0

    # Optional second stage of the pre-ping: a real HTTP 204 round trip through
    # a throwaway xray, because a node whose TCP port answers can still have a
    # dead upstream. Bounded so a rotation (and the failover that waits on it)
    # stays short, and skipped for WireGuard, which tolerates only one session.
    _HTTP_PROBE_BUDGET_S = 8.0
    _HTTP_PROBE_MAX_CANDIDATES = 3
    # "best" mode with a speed target. Whatever intervals and target a user sets,
    # the cost stays bounded and the behaviour stays sensible:
    #  * a rotation speed-tests at most _SPEED_CHECKS_MAX nodes and stops testing
    #    after _SPEED_BUDGET_S seconds (the rest is decided on what is known);
    #  * a GOOD measurement is trusted for about one interval (clamped), so each
    #    rotation re-checks the nodes it is about to use;
    #  * a SLOW verdict is trusted far longer (a slow node seldom becomes fast), so
    #    the slow nodes with a good ping are walked past for free and the search
    #    reaches the first good one within a few rotations;
    #  * when the budget runs out before a good node is found, an untested node is
    #    preferred over a known-slow one (it may be fine, and it gets measured
    #    next time); a target nobody reaches ends on the fastest measured node.
    #  * on top of all that, a per-circle budget: every rotation earns
    #    _SPEED_REFILL tests (up to _SPEED_BURST banked), so over any stretch of time
    #    the average cost is at most that many tests per rotation, whatever the
    #    intervals, the pool or the target (a target nobody reaches cannot turn
    #    into a test storm). The first rotation after a start may spend the burst.
    _SPEED_CHECKS_MAX = 6
    _SPEED_REFILL = 2
    _SPEED_BURST = 8
    _SPEED_BUDGET_S = 120
    _SPEED_FRESH_MIN_S = 180
    _SPEED_FRESH_MAX_S = 1800
    _SPEED_SLOW_FACTOR = 8
    _SPEED_SLOW_MIN_S = 1800
    _SPEED_SLOW_MAX_S = 14400
    _HTTP_PROBE_EXTRA_DEADLINE_S = 30.0
    _DEAD_MEMORY_S = 300.0
    _TOP_SIZE = 5
    _STANDBY_TIMEOUT_S = 15
    _FRESH_SPEED = timedelta(hours=24)

    async def speed_candidates(
        self, session: AsyncSession, circle: NodeCircle, active_id: Optional[int],
    ) -> list[dict]:
        """One shortlist for the card and the rotation. Never expand a subscription
        beyond the saved circle, even during a refresh or an outage."""
        members = cf.parse_ids(circle.node_ids)
        sub_ids = cf.parse_ids(circle.subscription_ids)
        if not sub_ids and circle.subscription_id:
            sub_ids.add(circle.subscription_id)
        if not members or not sub_ids:
            return []
        excluded = cf.parse_ids(circle.excluded_node_ids) | await endpoint_assigned_node_ids(session)
        countries = set(cf.parse_list(circle.excluded_countries))
        names = cf.parse_list(circle.excluded_name_parts)
        now = datetime.now(timezone.utc)
        tick = asyncio.get_running_loop().time()
        # A failed check is remembered for a few minutes. The next batch
        # can then advance beyond five broken nodes without a test storm.
        rows = (await session.exec(
            select(Node.id, Node.name, Node.country, Node.latency_ms, Node.speed_mbps, Node.speed_tested_at)
            .join(Subscription, Subscription.id == Node.subscription_id)
            .where(col(Subscription.id).in_(sub_ids), Subscription.enabled == True,  # noqa: E712
                   Node.enabled == True, Node.protocol != "wireguard")  # noqa: E712
        )).all()
        ranked = []
        for nid, name, country, latency, speed, measured in rows:
            if nid not in members or nid == active_id or cf.excluded_here(nid, country, name, excluded, countries, names):
                continue
            if self._dead_until.get(nid, (0, False))[0] > tick:
                continue
            if circle.max_latency_ms and latency is not None and latency > circle.max_latency_ms:
                continue
            if measured and measured.tzinfo is None:
                measured = measured.replace(tzinfo=timezone.utc)
            if not measured or not timedelta(0) <= now - measured <= self._FRESH_SPEED or not speed:
                speed = None
            if speed is not None and speed < circle.min_speed_mbps:
                continue
            ranked.append({"id": nid, "name": name, "latency_ms": latency, "speed_mbps": speed})
        ranked.sort(key=lambda c: (
            -(c["speed_mbps"] or 0), c["latency_ms"] if c["latency_ms"] is not None else float("inf"), c["id"],
        ))
        return ranked[:self._TOP_SIZE]

    async def _verified_traffic(self, node_id: int) -> bool:
        """A listening port or an inconclusive probe cannot authorize a switch."""
        from app.core.speedtest import reachability_check
        try:
            async with AsyncSession(get_async_engine()) as session:
                node = await session.get(Node, node_id)
                if not node or not node.enabled or node.protocol == "wireguard":
                    return False
            result = await asyncio.wait_for(reachability_check(node, quick=True), timeout=self._STANDBY_TIMEOUT_S)
            return result.get("ok") is True
        except Exception as exc:
            logger.warning("Circle traffic check for node %d failed (%s)", node_id, type(exc).__name__)
            return False

    @staticmethod
    async def _http_probe_enabled() -> bool:
        async with AsyncSession(get_async_engine()) as session:
            row = (await session.exec(
                select(DBSettings).where(DBSettings.key == "circle_http_probe")
            )).first()
        return row is None or row.value.lower() != "false"

    async def _speed_verdict(
        self, cand: dict, target_mbps: float, fresh_s: int, slow_s: int, *, allow_test: bool,
    ) -> tuple[str, Optional[float], bool]:
        """("ok" | "slow" | "unknown" | "offline", mbps, ran_a_test) for one candidate.

        A good measurement younger than `fresh_s`, or a slow one younger than
        `slow_s`, is used as it is; an older one is replaced by a live test while
        the rotation still has tests to spend. With none left the stored
        (possibly stale) value decides, and a node never measured is "unknown"."""
        from app.core.speedtest import apply_exit, speedtest_node as _speedtest

        stored = cand.get("speed_mbps")
        at = cand.get("speed_tested_at")
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        age_s = (datetime.now(tz=timezone.utc) - at).total_seconds() if at else None
        if stored is not None and age_s is not None:
            good = stored >= target_mbps
            if age_s < (fresh_s if good else slow_s):
                return ("ok" if good else "slow", float(stored), False)
        if allow_test:
            try:
                async with AsyncSession(get_async_engine()) as s:
                    node = await s.get(Node, cand["id"])
                    if node is None:
                        return ("unknown", None, False)
                    result = await _speedtest(node)
                    mbps = result.get("download_mbps")
                    if mbps is not None:
                        node.speed_mbps = float(mbps)
                        mx = result.get("max_mbps")
                        node.speed_max_mbps = float(mx) if mx is not None else None
                        node.speed_tested_at = datetime.now(tz=timezone.utc)
                    apply_exit(node, result)
                    await s.commit()
            except Exception as exc:  # noqa: BLE001 - a failed test must not stop a rotation
                logger.warning("NodeCircle speed check of node %s failed: %s", cand.get("id"), exc)
                return ("unknown", None, True)
            if mbps is None:
                if result.get("reachable") is False:
                    cand["_speed_err"] = str(result.get("error") or "")[:120]
                    return ("offline", None, True)
                return ("unknown", None, True)
            return ("ok" if float(mbps) >= target_mbps else "slow", float(mbps), True)
        if stored is not None:
            return ("ok" if stored >= target_mbps else "slow", float(stored), False)
        return ("unknown", None, False)

    async def _http_probe(self, node_id: int) -> tuple[bool, str]:
        """(ok, detail). A fault in the probe itself counts as OK: it must not
        keep a node out of the rotation."""
        from app.core.speedtest import reachability_check
        try:
            async with AsyncSession(get_async_engine()) as session:
                node = await session.get(Node, node_id)
                if node is None:
                    return True, ""
                res = await asyncio.wait_for(
                    reachability_check(node), timeout=self._HTTP_PROBE_BUDGET_S,
                )
        except asyncio.TimeoutError:
            return False, "timed out"
        except Exception as exc:  # noqa: BLE001
            from app.core import error_log
            error_log.record("circle.http_probe", exc, node_id=node_id)
            return True, ""
        from app.core.speedtest import no_traffic_through_tunnel
        if not res.get("ok") and not no_traffic_through_tunnel(res):
            # The tunnel itself could not be built or started: not the node's fault.
            return True, ""
        return bool(res.get("ok")), str(res.get("detail") or "")

    async def rotate_circle(
        self, circle_id: int, from_scheduler: bool = False, *, failed_id: Optional[int] = None,
    ) -> bool:
        """Public entry point — wraps the actual rotation in a per-circle
        lock and a hard timeout.

        Returns True iff a rotation actually happened (active_node_id was
        changed). False on every flavour of abort: timeout, all-candidates-
        offline, races with manual edits, no enabled candidates, etc.

        Failover (in HealthChecker) uses the return value to decide
        whether the circle handled the failure — if False, failover
        falls through to its `failover_node_ids` list as a backup.

        The scheduler `_tick` advances `_next_rotate[cid]` regardless of
        outcome, so an aborted rotation just means "wait for the next
        normal tick" — no permanent failure mode.
        """
        lock = self._get_rotate_lock(circle_id)
        async with lock:
            deadline = self._ROTATE_DEADLINE_S
            try:
                if await self._http_probe_enabled():
                    deadline += self._HTTP_PROBE_EXTRA_DEADLINE_S
            except Exception:  # noqa: BLE001 — never block a rotation on a settings read
                pass
            # A "best" circle with a speed target measures candidates, which takes
            # far longer than a ping: without this room every rotation hit the
            # deadline mid-measurement and was thrown away, so the circle never
            # moved.
            try:
                async with AsyncSession(get_async_engine()) as _s:
                    _c = await _s.get(NodeCircle, circle_id)
                    if _c and _c.mode == "best" and (_c.min_speed_mbps or 0) > 0:
                        deadline += self._SPEED_BUDGET_S + 60.0
                    if _c and _c.mode == "speed":
                        # Five slow checks must not cancel a switch mid-apply.
                        deadline += self._TOP_SIZE * self._STANDBY_TIMEOUT_S
            except Exception:  # noqa: BLE001
                pass
            self._outcome.pop(circle_id, None)
            try:
                async with asyncio.timeout(deadline):
                    if failed_id is None:
                        rotated = await self._do_rotate(circle_id, from_scheduler)
                    else:
                        rotated = await self._do_rotate(circle_id, from_scheduler, failed_id=failed_id)
            except asyncio.TimeoutError:
                logger.warning(
                    "NodeCircle %d: rotation exceeded %.0fs deadline — aborted, "
                    "will retry on next tick",
                    circle_id, deadline,
                )
                self._note(circle_id, f"check took longer than {deadline:.0f}s, aborted")
                rotated = False
            await self._save_outcome(circle_id, rotated)
            return rotated

    async def _do_rotate(
        self, circle_id: int, from_scheduler: bool = False, *, failed_id: Optional[int] = None,
    ) -> bool:
        """Pre-ping + rotate to first alive candidate.

        Returns True iff `active_node_id` was actually changed. False on
        any abort path (no candidates, all dead, race condition, etc.).
        Caller (failover layer) uses this to decide whether to fall
        through to alternative recovery strategies.

        Pre-rotation flow:
          1. Snapshot circle into a dict + resolve probe target for each
             enabled candidate Node (chained nodes resolve to the chain
             parent's address — same as HealthChecker). All Node-derived
             values are captured into `candidates: list[dict]` so we
             never carry detached SQLModel instances out of the session.
          2. For each candidate (in `random`-shuffled or `sequential`
             order), run a fresh TCP/UDP probe via `_probe_node` —
             we don't trust the cached `node.is_online` flag because
             it can be 30+ seconds stale.
          3. Switch to the FIRST candidate that probes alive. Fire
             `circle.candidate_failed` events for each rejected one so
             the future TG notifier can warn the user.
          4. If ALL candidates fail, emit `circle.all_offline`, leave
             the current node in place — better to keep a possibly-
             degraded working node than rotate to a dead one and break
             routing. Failover layer takes over from here.

        Why pre-ping at rotation time: the cached `is_online` field is
        updated by HealthChecker on its own ~30s tick. A dead-but-not-
        yet-marked node would otherwise grab the active slot for the
        next full minute. Pre-ping costs <2s per candidate and runs
        only at scheduled rotation moments, so the overhead is tiny.
        """
        from app.core.events import record_event
        from app.core.healthcheck import health_checker

        async def _probe_with_retry(target: dict) -> dict:
            """Probe `target`, retry once on failure with a brief delay.

            `target` is a dict with addr/port/udp/protocol/internal_port.
            Catches transient SYN drops / brief congestion that cause
            single-shot probes to false-negative on otherwise-alive
            nodes. Total worst-case time per call:
                _PROBE_MAX_ATTEMPTS × probe_timeout + (max_attempts-1) × retry_delay
            For default settings: 2 × 3s + 0.6s ≈ 6.6s upper bound.
            """
            last: dict = {"is_online": False, "error": "no probe attempted"}
            for attempt in range(self._PROBE_MAX_ATTEMPTS):
                try:
                    res = await health_checker._probe_node(
                        target["addr"], target["port"], target["udp"],
                        protocol=target.get("protocol"),
                        internal_port=target.get("internal_port"),
                    )
                except Exception as exc:  # noqa: BLE001 — probes shouldn't throw
                    res = {"is_online": False, "error": f"probe exception: {exc}"}
                if res.get("is_online"):
                    return res
                last = res
                if attempt < self._PROBE_MAX_ATTEMPTS - 1:
                    await asyncio.sleep(self._PROBE_RETRY_DELAY_S)
            return last

        # ── Phase 1: snapshot circle + resolve candidates with probe targets ──
        #
        # All Node-derived values (id, name, address, port, protocol,
        # internal_port, udp flag) get copied into plain dicts here, so
        # the rest of the function never accesses a detached SQLModel
        # instance. `_resolve_probe_target` follows chain_node_id back
        # to the chain head — important so probing matches what
        # HealthChecker measures.
        async with AsyncSession(get_async_engine()) as session:
            circle = await session.get(NodeCircle, circle_id)
            if not circle:
                return False

            node_ids = json.loads(circle.node_ids) if isinstance(circle.node_ids, str) else circle.node_ids
            if len(node_ids) < 2:
                return False

            current_idx = circle.current_index if circle.current_index < len(node_ids) else 0
            prev_node_id = node_ids[current_idx]
            active_id: Optional[int] = None
            speed_mode = circle.mode == "speed"
            if failed_id is not None and not speed_mode:
                return False
            if speed_mode:
                active = await _get_active_node(session)
                active_id = active.id if active else None
                if failed_id is not None:
                    if failed_id != active_id or failed_id not in node_ids:
                        return False
                    self._dead_until[failed_id] = (asyncio.get_running_loop().time() + self._DEAD_MEMORY_S, False)
                if active_id is not None and active_id in node_ids:
                    prev_node_id = active_id

            max_latency_ms = circle.max_latency_ms or 0
            min_speed_mbps = circle.min_speed_mbps or 0.0
            interval_min_s = int(circle.interval_min or 5) * 60

            # Smart-skip: on a SCHEDULED tick with a latency budget set, don't
            # churn off an active node that's still online and within budget.
            # Manual "rotate now" and failover pass from_scheduler=False and
            # always rotate. Untested latency (None) never blocks a rotation.
            if from_scheduler and (max_latency_ms > 0 or speed_mode) and not circle.rotate_when_healthy:
                active = await _get_active_node(session)
                if (active is not None and active.is_online
                        and (not speed_mode or active.id in node_ids)
                        and (not max_latency_ms or (
                            active.latency_ms is not None and active.latency_ms <= max_latency_ms))):
                    logger.debug(
                        "NodeCircle %d: active node %d healthy (%sms, limit %dms) — skip rotation",
                        circle_id, active.id, active.latency_ms, max_latency_ms,
                    )
                    self._note(circle_id, f"kept '{active.name}': healthy ({active.latency_ms} ms)")
                    return False

            # Build candidate order: random/best collect all, sequential walks
            # forward. "best" is ordered by quality after the filter pass below.
            if speed_mode:
                order = []
            elif circle.mode in ("random", "best"):
                order = [i for i in range(len(node_ids)) if i != current_idx]
                if circle.mode == "random":
                    random.shuffle(order)
            else:  # sequential — walk forward from current+1, wrap, skip current
                order = [(current_idx + i) % len(node_ids) for i in range(1, len(node_ids))]

            assigned_ids = await endpoint_assigned_node_ids(session) if order else set()
            name_parts = cf.parse_list(circle.excluded_name_parts)
            linked = cf.parse_ids(circle.subscription_ids) or {circle.subscription_id}
            candidates = await self.speed_candidates(session, circle, active_id) if speed_mode else []
            for idx in order:
                cand = await session.get(Node, node_ids[idx])
                if not cand or not cand.enabled or cand.id in assigned_ids:
                    continue
                if cand.subscription_id is not None and cand.subscription_id in linked and cf.matches_name(cand.name, name_parts):
                    continue
                # Candidate filters (0 = disabled). Reject only on KNOWN-bad
                # values — an untested node (None) gets the benefit of the
                # doubt so a fresh circle isn't left with zero candidates.
                if (max_latency_ms > 0 and cand.latency_ms is not None
                        and cand.latency_ms > max_latency_ms):
                    continue
                # In "best" the live check below decides: a stale slow reading
                # must not keep a node out of ever being measured again.
                if (circle.mode != "best" and min_speed_mbps > 0 and cand.speed_mbps is not None
                        and cand.speed_mbps < min_speed_mbps):
                    continue
                addr, port, udp = await health_checker._resolve_probe_target(session, cand)
                candidates.append({
                    "idx": idx,
                    "id": cand.id,
                    "name": cand.name,
                    "addr": addr,
                    "port": port,
                    "udp": udp,
                    "protocol": cand.protocol,
                    "internal_port": cand.internal_port,
                    "latency_ms": cand.latency_ms,
                    "speed_mbps": cand.speed_mbps,
                    "speed_tested_at": cand.speed_tested_at,
                })

            # "best" mode: probe in quality order — lowest latency first, then
            # highest speed. Untested (None) sort last so known-good candidates
            # are tried before unknowns.
            if circle.mode == "best":
                candidates.sort(key=lambda c: (
                    c["latency_ms"] if c["latency_ms"] is not None else 10 ** 9,
                    -(c["speed_mbps"] or 0.0),
                ))

            circle_name = circle.name
            circle_mode = circle.mode

        if not candidates:
            logger.warning("NodeCircle %d: no enabled candidates to rotate to", circle_id)
            self._note(circle_id, "no enabled candidate passed the filters")
            return False

        # ── Phase 2: probe each candidate, take the first that's alive ───────
        #
        # Probes run OUTSIDE the DB session — they're slow (~1-2s each
        # on timeout) and there's no reason to hold a connection.
        # `record_event` calls are wrapped so a failing event store
        # (DB lock, transient write error) can't take down the whole
        # rotation — events are advisory, the rotation itself is the
        # primary action.
        async def _safe_event(**kwargs):
            try:
                await record_event(**kwargs)
            except Exception as exc:  # noqa: BLE001 — events are advisory only
                logger.debug("record_event failed (non-fatal): %s", exc)

        selected: Optional[dict] = None
        failed: list[tuple[str, str]] = []  # (node_name, error_string)

        try:
            http_probe = await self._http_probe_enabled()
        except Exception:  # noqa: BLE001
            http_probe = False
        if speed_mode and not http_probe:
            self._note(circle_id, "internet check disabled, kept the current node")
            return False
        http_probes_left = self._HTTP_PROBE_MAX_CANDIDATES
        tcp_only: Optional[dict] = None  # first candidate that passed TCP but not HTTP

        # Speed target ("best" with a floor set): the first candidate by ping
        # that really delivers it wins. A slow one is remembered as a fallback,
        # one that could not be measured likewise.
        speed_gate = circle_mode == "best" and min_speed_mbps > 0
        speed_tokens = min(
            float(self._SPEED_BURST),
            self._speed_tokens.get(circle_id, float(self._SPEED_BURST)) + self._SPEED_REFILL,
        )
        speed_checks_left = min(self._SPEED_CHECKS_MAX, int(speed_tokens)) if speed_gate else 0
        speed_checks_start = speed_checks_left
        fresh_s = max(self._SPEED_FRESH_MIN_S, min(self._SPEED_FRESH_MAX_S, interval_min_s))
        slow_s = max(self._SPEED_SLOW_MIN_S, min(self._SPEED_SLOW_MAX_S, fresh_s * self._SPEED_SLOW_FACTOR))
        speed_deadline = asyncio.get_event_loop().time() + self._SPEED_BUDGET_S
        slow: list[tuple[float, dict]] = []
        unmeasured: Optional[dict] = None

        now_loop = asyncio.get_event_loop().time()
        last_unmeasured = max(
            (i for i, c in enumerate(candidates) if c.get("speed_mbps") is None), default=-1,
        ) if speed_gate else -1
        for position, cand in enumerate(candidates):
            dead_until, port_answered = self._dead_until.get(cand["id"], (0.0, False))
            if dead_until > now_loop:
                # Failed its internet check a moment ago — not worth probing again.
                # Only an HTTP-probe failure may serve as the TCP-only fallback,
                # the same as when it is probed live; a dead speed test may not.
                if port_answered and tcp_only is None:
                    tcp_only = cand
                failed.append((cand["name"], "failed its internet check recently"))
                continue
            # Probe with single retry — `_probe_with_retry` catches
            # transient SYN drops / brief packet loss that would
            # otherwise mark a healthy node as dead and cost us a
            # missed rotation tick.
            if speed_mode:
                if await self._verified_traffic(cand["id"]):
                    selected = cand
                    break
                self._dead_until[cand["id"]] = (asyncio.get_running_loop().time() + self._DEAD_MEMORY_S, False)
                result = {"is_online": False, "error": "internet access not confirmed"}
            else:
                result = await _probe_with_retry(cand)

            if (
                result.get("is_online") and http_probe and http_probes_left > 0
                and cand.get("protocol") != "wireguard"
            ):
                http_probes_left -= 1
                http_ok, http_detail = await self._http_probe(cand["id"])
                if not http_ok:
                    self._dead_until[cand["id"]] = (now_loop + self._DEAD_MEMORY_S, True)
                    if tcp_only is None:
                        tcp_only = cand
                    result = {
                        "is_online": False,
                        "error": f"port answers but no internet through the node ({http_detail or 'no response'})",
                    }

            if result.get("is_online") and speed_gate:
                # With short intervals, rechecking stale slow nodes can
                # consume the entire refill forever. Keep one measurement
                # for a new candidate farther down the latency order.
                reserve = (speed_checks_left == 1 and position < last_unmeasured
                           and cand.get("speed_mbps") is not None
                           and cand["speed_mbps"] < min_speed_mbps)
                verdict, mbps, ran = await self._speed_verdict(
                    cand, min_speed_mbps, fresh_s, slow_s,
                    allow_test=not reserve and speed_checks_left > 0 and asyncio.get_event_loop().time() < speed_deadline,
                )
                if ran:
                    speed_checks_left -= 1
                if verdict == "offline":
                    # The node could not carry traffic at all: it is dead, not
                    # "unmeasured", so it must never become the fallback.
                    self._dead_until[cand["id"]] = (now_loop + self._DEAD_MEMORY_S, False)
                    result = {
                        "is_online": False,
                        "error": f"no internet through the node ({cand.pop('_speed_err', '') or 'speed test could not connect'})",
                    }
                if verdict == "slow":
                    slow.append((mbps or 0.0, cand))
                    logger.info(
                        "NodeCircle '%s': candidate '%s' (id=%d) is %.1f Mbit/s, below the %.0f target; trying next",
                        circle_name, cand["name"], cand["id"], mbps or 0.0, min_speed_mbps,
                    )
                    await _safe_event(
                        category="circle.candidate_slow",
                        severity="info",
                        title=f"Circle '{circle_name}': '{cand['name']}' below the speed target",
                        details=f"{(mbps or 0.0):.1f} Mbit/s against a target of {min_speed_mbps:.0f}. Trying the next node by ping.",
                        entity_id=cand["id"],
                        dedup_window_sec=300,
                    )
                    continue
                if verdict == "unknown":
                    if unmeasured is None:
                        unmeasured = cand
                    continue

            if result.get("is_online"):
                selected = cand
                break

            err_msg = result.get("error") or "unreachable"
            failed.append((cand["name"], err_msg))
            logger.info(
                "NodeCircle '%s': candidate '%s' (id=%d) offline: %s — trying next",
                circle_name, cand["name"], cand["id"], err_msg,
            )
            await _safe_event(
                category="circle.candidate_failed",
                severity="warning",
                title=f"Circle '{circle_name}': candidate '{cand['name']}' offline",
                details=f"Probe error: {err_msg}. Trying next candidate.",
                entity_id=cand["id"],
                dedup_window_sec=120,
            )

        if speed_gate:
            self._speed_tokens[circle_id] = speed_tokens - (speed_checks_start - speed_checks_left)

        if not selected and speed_gate and (slow or unmeasured is not None):
            # Nobody reached the target. Better the fastest node that was measured
            # than a circle that does not move.
            if unmeasured is not None:
                selected = unmeasured
                reason = (
                    f"'{selected['name']}' has no speed measurement yet (the test budget ran out "
                    "or the test failed), taken on its ping"
                )
            else:
                best_mbps, selected = max(slow, key=lambda x: x[0])
                reason = f"the fastest measured was '{selected['name']}' at {best_mbps:.1f} Mbit/s"
            logger.warning(
                "NodeCircle %r (id=%d): no candidate reached %.0f Mbit/s; %r",
                circle_name, circle_id, min_speed_mbps, reason,
            )
            await _safe_event(
                category="circle.speed_target_missed",
                severity="warning",
                title=f"Circle '{circle_name}': no node reached {min_speed_mbps:.0f} Mbit/s",
                details=f"Rotated anyway: {reason}.",
                entity_id=circle_id,
                dedup_window_sec=600,
            )

        if not selected and not speed_mode and tcp_only is not None:
            # Every TCP-alive candidate failed the HTTP check. That is more
            # likely a blocked test endpoint than a fleet of dead nodes, so
            # keep rotating rather than freeze the circle.
            selected = tcp_only
            logger.warning(
                "NodeCircle %r (id=%d): no candidate passed the HTTP check; "
                "falling back to %r on its TCP result",
                circle_name, circle_id, tcp_only["name"],
            )
            await _safe_event(
                category="circle.http_probe_fallback",
                severity="warning",
                title=f"Circle '{circle_name}': HTTP check failed everywhere",
                details=(
                    f"Rotated to '{tcp_only['name']}' on its TCP check alone. If this "
                    "repeats, the test endpoint may be blocked — see Settings → circle HTTP check."
                ),
                entity_id=circle_id,
                dedup_window_sec=1800,
            )

        if not selected:
            logger.error(
                "NodeCircle '%s' (id=%d): all %d candidates offline, no rotation",
                circle_name, circle_id, len(candidates),
            )
            await _safe_event(
                category="circle.all_offline",
                severity="error",
                title=f"Circle '{circle_name}': all candidates offline",
                details=(
                    f"{len(candidates)} candidates probed, none alive. "
                    + "Failures: "
                    + ", ".join(f"{n}({err})" for n, err in failed[:5])
                    + ("…" if len(failed) > 5 else "")
                ),
                entity_id=circle_id,
                dedup_window_sec=300,
            )
            self._note(circle_id, f"all {len(candidates)} candidates failed their checks, kept the current node")
            return False

        next_node_id = selected["id"]
        next_node_name = selected["name"]

        # ── Phase 3: persist — re-validate that the chosen node is still
        #   in the circle (user may have edited node_ids during the probe
        #   loop). Re-derive the index from the FRESH node_ids list, so
        #   if nodes were reordered we still set current_index correctly.
        async with AsyncSession(get_async_engine()) as session:
            circle = await session.get(NodeCircle, circle_id)
            if not circle or not circle.enabled:
                logger.info(
                    "NodeCircle %d: circle was disabled/removed during probe — skipping write",
                    circle_id,
                )
                return False

            fresh_ids = json.loads(circle.node_ids) if isinstance(circle.node_ids, str) else circle.node_ids
            if next_node_id not in fresh_ids:
                # User removed the chosen node from the circle while we
                # were probing. Abort cleanly — next scheduler tick will
                # try again with the new circle composition.
                logger.warning(
                    "NodeCircle '%s' (id=%d): chosen node %d (%s) was removed from circle "
                    "during probe — aborting, will retry on next tick",
                    circle_name, circle_id, next_node_id, next_node_name,
                )
                return False
            actual_idx = fresh_ids.index(next_node_id)

            if speed_mode:
                # The operator may have switched manually or edited the
                # subscription while we were testing a standby tunnel.
                active = await _get_active_node(session)
                if circle.mode != "speed" or (active.id if active else None) != active_id:
                    return False
                if failed_id is not None and failed_id not in fresh_ids:
                    return False
                eligible = await self.speed_candidates(session, circle, active_id)
                if not any(n["id"] == next_node_id for n in eligible):
                    return False
                if not await self._http_probe_enabled():
                    return False
                if failed_id is not None:
                    flag = (await session.exec(
                        select(DBSettings).where(DBSettings.key == "failover_enabled")
                    )).first()
                    if not flag or flag.value.lower() != "true":
                        return False

            previous_index, previous_rotation = circle.current_index, circle.last_rotated
            circle.current_index = actual_idx
            circle.last_rotated = datetime.now(tz=timezone.utc)
            session.add(circle)

            setting = (await session.exec(
                select(DBSettings).where(DBSettings.key == "active_node_id")
            )).first()
            previous_value = setting.value if setting else None
            if speed_mode and active_id is not None:
                # Only promote if the operator has not switched away in
                # the final gap between revalidation and the write.
                from sqlalchemy import update
                changed = await session.execute(
                    update(DBSettings).where(
                        DBSettings.key == "active_node_id", DBSettings.value == str(active_id),
                    ).values(value=str(next_node_id))
                )
                if changed.rowcount != 1:
                    await session.rollback()
                    return False
            elif setting:
                setting.value = str(next_node_id)
                session.add(setting)
            else:
                session.add(DBSettings(key="active_node_id", value=str(next_node_id)))

            await session.commit()

        try:
            applied = await self._seamless_rotate(prev_node_id, next_node_id)
        except asyncio.CancelledError:
            await self._undo_rotation(circle_id, next_node_id, previous_value, previous_index, previous_rotation)
            raise
        if not applied:
            await self._undo_rotation(circle_id, next_node_id, previous_value, previous_index, previous_rotation)
            self._note(circle_id, "could not confirm Xray switch")
            await _safe_event(
                category="circle.apply_failed", severity="error",
                title=f"Circle '{circle_name}': Xray switch not confirmed",
                details=f"Xray could not confirm the requested node #{next_node_id}.",
                entity_id=circle_id, dedup_window_sec=60,
            )
            return False

        if previous_value and previous_value.isdigit():
            from app.core.connection_history import connection_history
            reason = "failover" if failed_id is not None else "scheduled" if from_scheduler else "rotation"
            connection_history.switched(int(previous_value), next_node_id, reason)
        skipped_note = f", skipped {len(failed)} offline" if failed else ""
        logger.info(
            "NodeCircle '%s': rotated to node %d (%s) [index %d/%d%s]",
            circle_name, next_node_id, next_node_name,
            actual_idx + 1, len(fresh_ids), skipped_note,
        )
        await _safe_event(
            category="circle.rotated",
            severity="info",
            title=f"Circle '{circle_name}' → '{next_node_name}'",
            details=f"Position {actual_idx + 1}/{len(fresh_ids)}, mode={circle_mode}{skipped_note}",
            entity_id=circle_id,
        )

        self._note(circle_id, f"rotated to '{next_node_name}'")
        return True

    async def _undo_rotation(
        self, circle_id: int, attempted: int, previous: Optional[str],
        previous_index: int, previous_rotation: Optional[datetime],
    ) -> None:
        """Restore our own tentative choice only. A concurrent manual switch wins."""
        from sqlalchemy import update
        from app.core.xray import xray_manager
        async with AsyncSession(get_async_engine()) as session:
            result = await session.execute(
                update(DBSettings).where(
                    DBSettings.key == "active_node_id", DBSettings.value == str(attempted),
                ).values(value=previous or "")
            )
            if result.rowcount != 1:
                await session.rollback()
                return
            circle = await session.get(NodeCircle, circle_id)
            if circle is not None:
                ids = cf.parse_list(circle.node_ids)
                circle.current_index = previous_index if previous_index < len(ids) else 0
                circle.last_rotated = previous_rotation
                session.add(circle)
            await session.commit()
        if xray_manager.is_running:
            try:
                from app.api.system import _regenerate_and_write
                async with AsyncSession(get_async_engine()) as session:
                    await _regenerate_and_write(session)
                await xray_manager.reload()
            except Exception:
                logger.exception("Could not restore the previous Xray route")

    async def _seamless_rotate(self, prev_node_id: int, next_node_id: int) -> bool:
        """Persist the chosen route and confirm it in the running process."""
        from app.api.system import _regenerate_and_write
        from app.core import xray_api
        from app.core.config_gen import resolve_active_circle
        from app.core.xray import saved_circle_targets, xray_manager

        if not xray_manager.is_running:
            return False
        try:
            async with AsyncSession(get_async_engine()) as session:
                active = await _get_active_node(session)
                if not active or active.id != next_node_id:
                    return False
                circles = (await session.exec(select(NodeCircle))).all()
                cid, _ = resolve_active_circle(circles, next_node_id)
                if not cid:
                    return False
                await _regenerate_and_write(session)
            tag, target = f"circle-{cid}", f"node-{next_node_id}"
            # write_config can restore the old file without raising on a
            # validation failure. A live-only switch would vanish on restart.
            if saved_circle_targets().get(tag) != target:
                return False
            async with AsyncSession(get_async_engine()) as session:
                active = await _get_active_node(session)
                if not active or active.id != next_node_id:
                    return False
            if await xray_api.override_balancer(tag, [target]):
                logger.info("Live circle switch confirmed: %s to %s", prev_node_id, next_node_id)
                return True
            # The member may have joined after the live process started.
            # Reload once, then verify the startup pin instead of assuming
            # a successful process spawn is proof of the selected route.
            if not xray_manager.is_running:
                return False
            await xray_manager.reload()
            return await xray_api.balancer_is_pinned(tag, target)
        except Exception:
            logger.exception("Could not confirm circle switch to node %s", next_node_id)
            return False


circle_scheduler = CircleScheduler()
