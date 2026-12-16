"""Background health checks and automatic failover."""
import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.config import settings
from app.database import get_async_engine
from app.core.endpoints import endpoint_assigned_node_ids
from app.core.connection_history import connection_history
from app.core.xray_failures import FailureBurst, XrayFailureWindow, monitor_enabled
from app.models import Node, NodeCircle, Settings as DBSettings

logger = logging.getLogger(__name__)

# Protocols that live on UDP: a TCP connect to their port always fails.
UDP_PROTOCOLS = ("wireguard", "hy2")


class HealthChecker:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._full_task: Optional[asyncio.Task] = None
        self._fail_counts: Dict[int, int] = {}
        # node id -> (loop time, passed) of its last internet check.
        self._http_state: Dict[int, tuple] = {}
        self._last_active_id: Optional[int] = None
        self._running = False
        self._bursts: asyncio.Queue[tuple[int, FailureBurst]] = asyncio.Queue(maxsize=8)
        self._next_burst_check = 0.0

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._bursts = asyncio.Queue(maxsize=8)
            self._next_burst_check = 0.0
            # Two loops: fast (active node, default 30s, drives failover)
            # and slow (every enabled node, default 5min, keeps the
            # node-list `is_online` flags fresh in the UI). Without the
            # slow loop, non-active nodes stay at whatever value they
            # had on last manual "Test" — naive sidecar dying silently
            # would still show as "online" in Dashboard / Nodes lists.
            self._task = asyncio.create_task(self._loop(), name="health-active")
            self._full_task = asyncio.create_task(self._full_loop(), name="health-full")
            logger.info("Health checker started (active + full)")

    def stop(self) -> None:
        self._running = False
        for t in (self._task, self._full_task):
            if t:
                t.cancel()
        self._task = None
        self._full_task = None

    def report_burst(self, pid: int, burst: FailureBurst) -> None:
        """Do not block the Xray stdout reader or spawn a task per connection."""
        if self._running and not self._bursts.full():
            self._bursts.put_nowait((pid, burst))

    async def _loop(self) -> None:
        # A single consumer keeps scheduled probes and accelerated failover
        # mutually exclusive. Noise never pushes back the normal deadline.
        loop = asyncio.get_running_loop()
        due = loop.time()
        while self._running:
            if loop.time() >= due:
                try:
                    await self._check_active_node()
                except Exception as exc:
                    logger.exception("Health check loop error: %s", exc)
                due = loop.time() + settings.health_interval
                continue
            try:
                pid, burst = await asyncio.wait_for(self._bursts.get(), timeout=due - loop.time())
            except asyncio.TimeoutError:
                continue
            try:
                await self._check_burst(pid, burst)
            except Exception as exc:
                logger.warning("Xray burst check unavailable (%s)", type(exc).__name__)

    async def _check_burst(self, pid: int, burst: FailureBurst) -> None:
        from app.core import speedtest, xray_api
        from app.core.events import record_event
        from app.core.xray import xray_manager

        now = asyncio.get_running_loop().time()
        if (now < self._next_burst_check or now - burst.at > XrayFailureWindow.WINDOW
                or xray_manager.pid != pid):
            return
        node_id = burst.node_id
        async with AsyncSession(get_async_engine()) as session:
            keys = ("active_node_id", "failover_enabled", "circle_http_probe", "log_level")
            values = {row.key: row.value for row in (await session.exec(
                select(DBSettings).where(col(DBSettings.key).in_(keys))
            )).all()}
            if values.get("active_node_id") != str(node_id) or not monitor_enabled(values):
                return
            cid = await self._find_circle_for_node(session, node_id)
            circle = await session.get(NodeCircle, cid) if cid is not None else None
            node = await session.get(Node, node_id)
            if not circle or circle.mode != "speed" or not node or not node.enabled:
                return
        if not await xray_api.balancer_is_pinned(f"circle-{cid}", f"node-{node_id}"):
            return
        self._next_burst_check = now + XrayFailureWindow.COOLDOWN
        # The burst alone never changes a route or the regular failure count.
        connection_history.phase(node_id, "checking", duration=17, errors=burst.count)
        try:
            confirmed = await asyncio.wait_for(speedtest.confirm_live_degradation(node_id), timeout=16)
        except asyncio.TimeoutError:
            return
        finally:
            connection_history.clear_phase(node_id)
        if not confirmed or xray_manager.pid != pid:
            return
        await record_event(
            category="failover.degraded", severity="warning", entity_id=node_id,
            title=f"Node #{node_id}: connection failures confirmed",
            details=(f"{burst.count} failed TCP connections to {burst.destinations} destinations. "
                     "At least 3 of 4 web checks failed. Checking standby nodes."),
            dedup_window_sec=60,
        )
        await self._failover(node_id, expected_speed_circle=cid, burst_errors=burst.count)

    async def _full_loop(self) -> None:
        """Background full sweep — refreshes is_online for every enabled
        node at a slower cadence than the active-node loop. Configurable
        via the `health_full_check_interval` Settings key (seconds).
        Default 300s. Runs the same logic as the manual "Test All" button.

        Setting the value to `0` disables the auto-sweep entirely — the
        loop stays alive but only re-reads the setting once a minute, so
        flipping it back on doesn't require a backend restart. The user
        can still trigger a full check manually via "Test All" on the
        Nodes page.
        """
        # Initial delay so the full sweep doesn't race startup with the
        # subscription scheduler / metrics collector / etc.
        await asyncio.sleep(60)
        while self._running:
            interval = 300
            try:
                interval = await self._read_full_interval()
                if interval > 0:
                    await self.check_all_nodes()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Health full-check loop error: %s", exc)
            # When disabled (0 or negative), poll the setting every 60 s
            # so re-enabling takes effect without a backend restart.
            await asyncio.sleep(interval if interval > 0 else 60)

    async def _read_full_interval(self) -> int:
        """Read `health_full_check_interval` (seconds) from DB Settings.
        Falls back to 300 (5 min) on any error."""
        try:
            async with AsyncSession(get_async_engine()) as session:
                v = await self._get_setting(session, "health_full_check_interval")
            return int(v) if v else 300
        except (TypeError, ValueError):
            return 300

    _HTTP_RECHECK_S = 180.0
    _HTTP_RECHECK_FAILED_S = 60.0
    _HTTP_CHECK_TIMEOUT_S = 40.0

    async def _http_ok(self, node_id: int) -> bool:
        """Does real traffic get through `node_id`? A fault in the check itself
        counts as OK: it must never push a healthy node out of service."""
        from app.core.speedtest import no_traffic_through_tunnel, reachability_check
        try:
            async with AsyncSession(get_async_engine()) as session:
                node = await session.get(Node, node_id)
                if node is None:
                    return True
            res = await asyncio.wait_for(reachability_check(node), timeout=self._HTTP_CHECK_TIMEOUT_S)
        except asyncio.TimeoutError:
            return False
        except Exception as exc:  # noqa: BLE001
            logger.debug("HTTP health check of node %d faulted: %s", node_id, exc)
            return True
        # Only a tunnel that came up and carried nothing counts against the node.
        return not no_traffic_through_tunnel(res)

    async def _check_active_node(self) -> None:
        async with AsyncSession(get_async_engine()) as session:
            active_id = await self._get_setting(session, "active_node_id")
            if not active_id:
                return
            try:
                node_id = int(active_id)
            except ValueError:
                return

            node = await session.get(Node, node_id)
            if node is None or not node.enabled:
                return
            probe_addr, probe_port, probe_udp = await self._resolve_probe_target(session, node)
            node_name = node.name
            probe_protocol = node.protocol
            probe_internal_port = node.internal_port
            failover_on = (
                (await self._get_setting(session, "failover_enabled") or "false").lower() == "true"
            )
            # Same switch as the circle's internet check (Settings): when the
            # test endpoints are blocked here, it must be possible to turn off.
            http_check_on = (
                (await self._get_setting(session, "circle_http_probe") or "true").lower() != "false"
            )
            circle_id = await self._find_circle_for_node(session, node_id) if failover_on else None
            circle = await session.get(NodeCircle, circle_id) if circle_id is not None else None
            speed_mode = circle is not None and circle.mode == "speed"

        if self._last_active_id != node_id:
            self._fail_counts[node_id] = 0
            self._http_state.pop(node_id, None)
            self._last_active_id = node_id

        result = await self._probe_node(
            probe_addr, probe_port, probe_udp,
            protocol=probe_protocol, internal_port=probe_internal_port,
        )
        loop_now = asyncio.get_event_loop().time()
        if speed_mode and http_check_on:
            # A cached negative must never count as several failed checks.
            # Test the actual selected outbound, even if its port still answers.
            from app.core.speedtest import live_traffic_ok
            try:
                passed = await asyncio.wait_for(live_traffic_ok(node_id), timeout=16)
            except asyncio.TimeoutError:
                # The tunnel stalled. An open TCP port cannot turn this into
                # a successful web check and clear the failure counter.
                passed = False
            except Exception as exc:
                logger.debug("Live traffic probe unavailable (%s)", type(exc).__name__)
                passed = None
            if passed is not None:
                result["is_online"] = passed

        async with AsyncSession(get_async_engine()) as session:
            db_node = await session.get(Node, node_id)
            if db_node:
                db_node.latency_ms = result["latency_ms"]
                db_node.last_check = datetime.now(tz=timezone.utc)
                db_node.is_online = result["is_online"]
                session.add(db_node)
                await session.commit()

            alive = bool(result["is_online"])
            if not failover_on:
                self._fail_counts[node_id] = 0
                self._http_state.pop(node_id, None)
                return
            reason = "health check failed"
            if speed_mode:
                if not http_check_on or await self._get_setting(session, "active_node_id") != str(node_id):
                    self._fail_counts[node_id] = 0
                    return
                reason = "active tunnel failed its internet check"
            elif alive and http_check_on and probe_protocol != "wireguard":
                # The port answers, but does traffic actually come back? A node
                # whose account ran out accepts connections and returns nothing.
                checked_at, passed = self._http_state.get(node_id, (-1e9, True))
                ttl = self._HTTP_RECHECK_S if passed else self._HTTP_RECHECK_FAILED_S
                if loop_now - checked_at >= ttl:
                    passed = await self._http_ok(node_id)
                    self._http_state[node_id] = (loop_now, passed)
                if not passed:
                    alive = False
                    reason = "port answers but no internet through the node"

            if alive:
                self._fail_counts[node_id] = 0
                connection_history.clear_phase(node_id)
            else:
                self._fail_counts[node_id] = self._fail_counts.get(node_id, 0) + 1
                logger.warning(
                    "Node %d (%s) %s (%d/%d)",
                    node_id, node_name, reason,
                    self._fail_counts[node_id], settings.health_fail_threshold,
                )
                if self._fail_counts[node_id] >= settings.health_fail_threshold:
                    await self._failover(node_id)

    async def _failover(
        self, failed_node_id: int, *, expected_speed_circle: Optional[int] = None, burst_errors: int = 0,
    ) -> None:
        """Recover from `failed_node_id` going dead.

        Two-tier strategy (since 1.2.3):

          1. **Circle-aware path**: if the failed node is part of an
             enabled NodeCircle, delegate to `circle_scheduler.rotate_circle`.
             Circle's pre-ping + retry logic picks the first alive
             sibling. If circle rotation succeeds, we're done — no need
             to consult `failover_node_ids` separately. This means the
             user only has to maintain ONE list (the circle) and it
             handles both scheduled rotation AND emergency failover.

          2. **Fallback path**: except for subscription-only speed circles,
             if no circle contains this node, OR the
             circle's rotation aborted (all candidates dead), fall back
             to the explicit `failover_node_ids` list. Same probe-and-
             switch logic as before — preserved for users who use
             standalone failover without circles.
        """
        async with AsyncSession(get_async_engine()) as session:
            failover_enabled = await self._get_setting(session, "failover_enabled") or "false"
            if failover_enabled.lower() != "true":
                return

            # Tier 1: try circle-aware failover.
            #
            # Find the FIRST enabled NodeCircle that contains
            # `failed_node_id` in its node_ids list. We don't try
            # multiple circles for the same node — that's an
            # ambiguous configuration that no UI supports anyway, and
            # picking one deterministically (first by id) is good enough.
            circle_for_node = await self._find_circle_for_node(session, failed_node_id)
            circle = await session.get(NodeCircle, circle_for_node) if circle_for_node is not None else None
            speed_mode = circle is not None and circle.mode == "speed"

            http_check_on = (
                (await self._get_setting(session, "circle_http_probe") or "true").lower() != "false"
            )
            if expected_speed_circle is not None and (
                not speed_mode or not http_check_on or circle_for_node != expected_speed_circle
                or await self._get_setting(session, "active_node_id") != str(failed_node_id)
            ):
                return
            failover_ids_raw = await self._get_setting(session, "failover_node_ids") or "[]"
            try:
                failover_ids: List[int] = json.loads(failover_ids_raw)
            except (ValueError, json.JSONDecodeError):
                failover_ids = []

            assigned_ids = await endpoint_assigned_node_ids(session)
            candidates = []
            for fid in ([] if speed_mode else failover_ids):
                if fid == failed_node_id or fid in assigned_ids:
                    continue
                candidate = await session.get(Node, fid)
                if candidate and candidate.enabled:
                    addr, port, udp = await self._resolve_probe_target(session, candidate)
                    candidates.append({
                        "id": fid,
                        "address": addr,
                        "port": port,
                        "udp": udp,
                        "name": candidate.name,
                        "protocol": candidate.protocol,
                        "internal_port": candidate.internal_port,
                    })

        connection_history.phase(failed_node_id, "reserve", duration=150, errors=burst_errors)
        # Tier 1: delegate to circle if applicable. circle_scheduler's
        # rotate_circle returns True on successful rotation, False on
        # any abort (all dead, race, etc.) — in which case we drop
        # through to Tier 2.
        if circle_for_node is not None:
            from app.core.circle_scheduler import circle_scheduler
            from app.core.events import record_event

            logger.info(
                "Failover: node %d is in circle %d, delegating to circle rotation",
                failed_node_id, circle_for_node,
            )
            try:
                if speed_mode:
                    rotated = await circle_scheduler.rotate_circle(circle_for_node, failed_id=failed_node_id)
                else:
                    rotated = await circle_scheduler.rotate_circle(circle_for_node)
            except Exception as exc:  # noqa: BLE001 — circle errors shouldn't kill failover
                logger.warning("Failover: circle rotation raised %s, falling through", exc)
                rotated = False

            if rotated:
                # circle_scheduler emits its own `circle.rotated` event
                # already; record an additional `failover.via_circle`
                # marker so the events feed shows this WAS a failover
                # response (not a scheduled rotation).
                try:
                    await record_event(
                        category="failover.via_circle",
                        severity="warning",
                        title="Failover: circle rotation triggered",
                        details=(
                            f"Active node #{failed_node_id} failed health checks; "
                            f"circle #{circle_for_node} rotated to a live sibling."
                        ),
                        entity_id=circle_for_node,
                    )
                except Exception:
                    pass
                self._fail_counts[failed_node_id] = 0
                return
            # Speed circles stay inside the operator's linked membership.
            # A later health check can try the next batch after cooldowns.
            if speed_mode:
                self._fail_counts[failed_node_id] = 0
                connection_history.phase(failed_node_id, "unchanged", duration=90)
                return
            # else: rotation aborted — fall through to Tier 2 list.

        for cand in candidates:
            result = await self._probe_node(
                cand["address"], cand["port"], udp=cand["udp"],
                protocol=cand["protocol"], internal_port=cand["internal_port"],
            )
            if result["is_online"] and cand["protocol"] != "wireguard" and http_check_on:
                if not await self._http_ok(cand["id"]):
                    logger.info("Failover: candidate node %d answers but carries no traffic, skipping", cand["id"])
                    continue
            if result["is_online"]:
                async with AsyncSession(get_async_engine()) as session:
                    # Re-check the candidate is still present and enabled
                    # RIGHT BEFORE the write — a TCP probe takes 1-3 seconds,
                    # during which an API call could have deleted or disabled
                    # the node. Without this guard, we'd happily point
                    # active_node_id at a row the user just decommissioned.
                    fresh = await session.get(Node, cand["id"])
                    if not fresh or not fresh.enabled:
                        logger.info(
                            "Failover: candidate node %d was removed/disabled mid-probe, skipping",
                            cand["id"],
                        )
                        continue
                    # Also re-check that the FAILED node is still the active
                    # one. Probing candidates takes seconds, and the operator
                    # may well have noticed the outage first and switched
                    # manually — writing here would silently revert their
                    # choice and send traffic somewhere they didn't pick.
                    current = await self._get_setting(session, "active_node_id")
                    if current and current != str(failed_node_id):
                        logger.info(
                            "Failover aborted: active node changed to %s while "
                            "probing candidates (was %d)",
                            current, failed_node_id,
                        )
                        self._fail_counts[failed_node_id] = 0
                        return
                    await self._set_setting(session, "active_node_id", str(cand["id"]))
                    await session.commit()
                    logger.info(
                        "Failover: switched from node %d to node %d (%s)",
                        failed_node_id, cand["id"], cand["name"],
                    )
                    from app.core.events import record_event
                    await record_event(
                        category="failover.switched",
                        severity="warning",
                        title=f"Failover: switched to '{cand['name']}'",
                        details=f"Previous node #{failed_node_id} failed health checks; promoted node #{cand['id']}",
                        entity_id=cand["id"],
                    )
                    from app.core.xray import xray_manager
                    old_pid = xray_manager.pid
                    await self._reload_xray(session)
                    await connection_history.after_reload(old_pid, failed_node_id, cand["id"], "failover")
                self._fail_counts[failed_node_id] = 0
                return

        # Start counting again rather than re-running the whole failover (one
        # throwaway tunnel per candidate) on every following tick.
        self._fail_counts[failed_node_id] = 0
        logger.error("Failover: no available fallback nodes found")
        connection_history.phase(failed_node_id, "unchanged", duration=90)
        from app.core.events import record_event
        await record_event(
            category="failover.no_fallback",
            severity="error",
            title="Failover: no fallback available",
            details=f"Active node #{failed_node_id} failed; no enabled fallback could be reached",
            entity_id=failed_node_id,
            dedup_window_sec=300,
        )

    async def _reload_xray(self, session: AsyncSession) -> None:
        try:
            from app.core.xray import xray_manager
            from app.api.system import _regenerate_and_write

            # A manual fallback may itself belong to a circle. Use the same
            # generation path so its members and boot target are preserved.
            await _regenerate_and_write(session)
            await xray_manager.reload()
        except Exception as exc:
            logger.error("Failed to reload xray after failover: %s", exc)

    # ── Public helpers ───────────────────────────────────────────────────────

    @staticmethod
    async def _find_circle_for_node(session: AsyncSession, node_id: int) -> Optional[int]:
        """Return the id of the first enabled NodeCircle that contains
        `node_id` in its node_ids, or None.

        Used by `_failover` to decide whether to delegate recovery to
        circle rotation instead of consulting `failover_node_ids`. We
        only return ONE circle even if a node is in several — the
        ambiguity isn't expressible in the UI today and picking
        deterministically (lowest id wins) is good enough.
        """
        circles = (await session.exec(
            select(NodeCircle).where(NodeCircle.enabled == True)  # noqa: E712
            .order_by(NodeCircle.id)
        )).all()
        for c in circles:
            try:
                ids = json.loads(c.node_ids) if isinstance(c.node_ids, str) else c.node_ids
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if node_id in ids:
                return c.id
        return None

    @staticmethod
    async def _resolve_probe_target(session: AsyncSession, node: Node):
        """
        Decide what we should actually probe to *measure latency* for `node`.

        - Chained node: probe the chain parent's real endpoint. The child's
          own endpoint (e.g. a WG server blocked by the ISP) is unreachable
          directly by design — the chain exists precisely to tunnel to it.
        - WireGuard and Hysteria2 (no chain): UDP-only (Hysteria2 is QUIC), and they
          silently drop random packets, so TCP SYN is meaningless — a TCP probe
          of the port reports a healthy node as offline. We mark it with udp=True
          and use a lightweight UDP probe (sends 0 bytes, expects no
          reply — any ICMP unreachable / network error fails it).
        - Naive node: returns the UPSTREAM Caddy server endpoint so we
          report a real-world latency in the UI. The sidecar liveness
          check is handled separately in `_probe_node` — probing only
          127.0.0.1:<sidecar_port> would always round to 0 ms (loopback
          is sub-millisecond).
        """
        # Follow the chain to the first non-chained ancestor so we probe the
        # actual internet-facing endpoint.
        cur = node
        seen = {cur.id}
        while cur.chain_node_id and cur.chain_node_id not in seen:
            parent = await session.get(Node, cur.chain_node_id)
            if not parent or not parent.enabled:
                break
            cur = parent
            seen.add(cur.id)

        udp = cur.protocol in UDP_PROTOCOLS
        return cur.address, cur.port, udp

    async def _probe_node(
        self, addr: str, port: int, udp: bool,
        *, protocol: Optional[str] = None, internal_port: Optional[int] = None,
    ) -> Dict:
        """
        Protocol-aware wrapper around `check_node_by_addr`.

        For naive nodes we run a TWO-STAGE probe:
          1. TCP connect to the local sidecar (127.0.0.1:<internal_port>) —
             if the sidecar isn't listening, the node is unusable regardless
             of whether the upstream Caddy server is reachable. Mark offline.
          2. Probe the upstream endpoint for real latency. Loopback round-
             trips are sub-millisecond and rounding to 0 ms looks broken in
             the UI; the upstream value is what users actually care about.

        For all other protocols this is a single direct probe.
        """
        if protocol == "naive" and internal_port:
            sidecar_ok = await self._tcp_alive("127.0.0.1", int(internal_port), 1.0)
            if not sidecar_ok:
                return {
                    "is_online": False,
                    "latency_ms": None,
                    "error": f"naive sidecar not listening on :{internal_port}",
                }
        return await self.check_node_by_addr(addr, port, udp=udp)

    @staticmethod
    async def _tcp_alive(host: str, port: int, timeout: float) -> bool:
        """Quick TCP-connect liveness check (no SO_MARK — loopback only)."""
        try:
            fut = asyncio.open_connection(host, port)
            _, w = await asyncio.wait_for(fut, timeout=timeout)
            w.close()
            try:
                await w.wait_closed()
            except Exception:
                pass
            return True
        except (OSError, asyncio.TimeoutError):
            return False

    async def check_node_by_addr(self, address: str, port: int, udp: bool = False) -> Dict:
        """
        Probe `address:port` with SO_MARK=0xff to bypass pitun tproxy.

        - TCP (default): SYN connect measures real latency.
        - UDP (wireguard): best-effort reachability — we send a tiny packet
          and treat the result as "online" unless the OS reports a hard
          error (ICMP unreachable, no route, etc.). Latency is not measured
          for UDP because WG never replies to invalid handshakes.
        """
        try:
            ip = await self._resolve_direct(address)
        except Exception as exc:
            return {"is_online": False, "latency_ms": None, "error": f"dns: {exc}"}

        loop = asyncio.get_event_loop()
        if udp:
            return await loop.run_in_executor(
                None, self._udp_probe_sync, ip, port, settings.health_timeout
            )
        return await loop.run_in_executor(
            None, self._tcp_ping_sync, ip, port, settings.health_timeout
        )

    @staticmethod
    def _udp_probe_sync(ip: str, port: int, timeout: float) -> Dict:
        """
        Best-effort UDP reachability probe for WireGuard-like endpoints.

        WG silently drops garbage packets, so we can't measure RTT. We just
        try to send one byte and then do a blocking recv with a short timeout.
        If the kernel reports a hard error (ICMP port unreachable, no route
        to host, network unreachable), mark as offline. Otherwise assume
        online — real failure will show up later at the xray layer.
        """
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 0xFF)
            except (OSError, AttributeError):
                pass
            sock.settimeout(min(float(timeout), 1.5))
            try:
                sock.connect((ip, port))
                sock.send(b"\x00")
                # Try a tiny recv so that a pending ICMP error surfaces as an
                # exception. Timeout = assume OK (no error surfaced).
                try:
                    sock.recv(1)
                except socket.timeout:
                    pass
            except (ConnectionRefusedError, OSError) as exc:
                return {"is_online": False, "latency_ms": None, "error": f"udp: {exc}"}
            return {"is_online": True, "latency_ms": None, "error": None}
        finally:
            try:
                sock.close()
            except OSError:
                pass

    @staticmethod
    def _tcp_ping_sync(ip: str, port: int, timeout: float) -> Dict:
        """Blocking TCP connect with SO_MARK=0xff to bypass nftables tproxy."""
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 0xFF)
            except (OSError, AttributeError):
                pass  # no CAP_NET_ADMIN or non-Linux — still try plain connect
            sock.settimeout(float(timeout))
            start = time.monotonic()
            try:
                sock.connect((ip, port))
            except (OSError, socket.timeout) as exc:
                return {"is_online": False, "latency_ms": None, "error": str(exc) or "connect failed"}
            latency = round((time.monotonic() - start) * 1000)
            return {"is_online": True, "latency_ms": latency, "error": None}
        finally:
            try:
                sock.close()
            except OSError:
                pass

    @staticmethod
    async def _resolve_direct(address: str) -> str:
        """Resolve hostname via 8.8.8.8 directly, bypassing system/tproxy DNS."""
        import socket
        import struct
        # If already an IP, return as-is
        try:
            socket.inet_aton(address)
            return address
        except OSError:
            pass

        def _sync_resolve() -> str:
            """Blocking DNS via raw UDP socket with SO_MARK to bypass tproxy."""
            import os
            txn_id = os.urandom(2)
            name_parts = b""
            for part in address.encode().split(b"."):
                name_parts += bytes([len(part)]) + part
            name_parts += b"\x00"
            query = txn_id + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + name_parts + b"\x00\x01\x00\x01"

            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(3)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 0xFF)
            except (OSError, AttributeError):
                pass
            sock.sendto(query, ("8.8.8.8", 53))
            data = sock.recv(512)
            sock.close()

            # Parse answer — skip header (12) + query section, find first A record
            pos = 12
            while pos < len(data) and data[pos] != 0:
                pos += data[pos] + 1
            pos += 5  # null byte + qtype(2) + qclass(2)
            an_count = struct.unpack("!H", data[6:8])[0]
            for _ in range(an_count):
                if data[pos] & 0xC0 == 0xC0:
                    pos += 2
                else:
                    while pos < len(data) and data[pos] != 0:
                        pos += data[pos] + 1
                    pos += 1
                rtype = struct.unpack("!H", data[pos:pos + 2])[0]
                rdlen = struct.unpack("!H", data[pos + 8:pos + 10])[0]
                pos += 10
                if rtype == 1 and rdlen == 4:
                    return socket.inet_ntoa(data[pos:pos + 4])
                pos += rdlen
            raise OSError(f"Could not resolve {address}")

        return await asyncio.get_event_loop().run_in_executor(None, _sync_resolve)

    async def check_node(self, node: Node) -> Dict:
        async with AsyncSession(get_async_engine()) as session:
            addr, port, udp = await self._resolve_probe_target(session, node)
        return await self._probe_node(
            addr, port, udp,
            protocol=node.protocol, internal_port=node.internal_port,
        )

    async def check_all_nodes(self) -> List[Dict]:
        async with AsyncSession(get_async_engine()) as session:
            nodes = list((await session.exec(select(Node).where(Node.enabled == True))).all())
            node_data = []
            for n in nodes:
                addr, port, udp = await self._resolve_probe_target(session, n)
                # Snapshot the protocol/internal_port we need post-session for
                # the naive sidecar liveness check inside `_probe_node`.
                node_data.append({
                    "id": n.id, "name": n.name,
                    "address": addr, "port": port, "udp": udp,
                    "protocol": n.protocol, "internal_port": n.internal_port,
                })

        tasks = [
            self._probe_node(
                nd["address"], nd["port"], udp=nd["udp"],
                protocol=nd["protocol"], internal_port=nd["internal_port"],
            )
            for nd in node_data
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        output = []
        async with AsyncSession(get_async_engine()) as session:
            for nd, result in zip(node_data, results):
                if isinstance(result, Exception):
                    result = {"is_online": False, "latency_ms": None, "error": str(result)}

                db_node = await session.get(Node, nd["id"])
                if db_node:
                    db_node.is_online = result["is_online"]
                    db_node.latency_ms = result["latency_ms"]
                    db_node.last_check = datetime.now(tz=timezone.utc)
                    session.add(db_node)

                output.append({
                    "node_id": nd["id"],
                    "node_name": nd["name"],
                    **result,
                })
            await session.commit()

        return output

    # ── Settings helpers ─────────────────────────────────────────────────────

    @staticmethod
    async def _get_setting(session: AsyncSession, key: str) -> Optional[str]:
        row = (await session.exec(select(DBSettings).where(DBSettings.key == key))).first()
        return row.value if row else None

    @staticmethod
    async def _set_setting(session: AsyncSession, key: str, value: str) -> None:
        row = (await session.exec(select(DBSettings).where(DBSettings.key == key))).first()
        if row:
            row.value = value
            session.add(row)
        else:
            session.add(DBSettings(key=key, value=value))


health_checker = HealthChecker()
