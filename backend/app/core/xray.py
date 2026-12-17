"""xray process lifecycle management."""
import asyncio
import json
import logging
import os
import signal
import time
from pathlib import Path
from typing import Optional

from app.config import settings

_tun_active: bool = False

logger = logging.getLogger(__name__)

# Legacy single queue. Kept for backwards compatibility with anything
# still reading it directly; the WS endpoint now uses `subscribe_logs()`.
log_queue: asyncio.Queue = asyncio.Queue(maxsize=2000)

# One queue PER log-stream subscriber.
#
# With a single shared queue, every connected viewer competed for the
# same items (`Queue.get()` hands a line to exactly ONE waiter), so two
# open Logs tabs each saw a random half of the stream — and a tab left
# open in the background (the page connects even while paused) quietly
# ate lines the foreground tab never saw. Fan-out gives each subscriber
# the full stream; a slow consumer drops its own oldest lines and can't
# stall the producer. Same shape as JobManager's per-subscriber queues.
_log_subscribers: "set[asyncio.Queue]" = set()


def subscribe_logs(maxsize: int = 2000) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
    _log_subscribers.add(q)
    return q


def unsubscribe_logs(q: asyncio.Queue) -> None:
    _log_subscribers.discard(q)


class _RestartBackoff:
    """Delay before relaunching a crashed xray: quick at first, then slower
    while it keeps dying, so a broken config doesn't restart every few seconds.
    A run that stays up for `stable_after` seconds starts the schedule over."""

    SCHEDULE = (3.0, 60.0, 300.0)

    def __init__(self, stable_after: float = 600.0, clock=time.monotonic) -> None:
        self._stable_after = stable_after
        self._clock = clock
        self._streak = 0
        self._last: Optional[float] = None

    def next_delay(self) -> float:
        now = self._clock()
        if self._last is not None and now - self._last > self._stable_after:
            self._streak = 0
        self._last = now
        delay = self.SCHEDULE[min(self._streak, len(self.SCHEDULE) - 1)]
        self._streak += 1
        return delay

    def reset(self) -> None:
        self._streak = 0
        self._last = None


crash_backoff = _RestartBackoff()


def saved_circle_targets() -> dict[str, str]:
    """Read the actual on-disk routing decision, including after validation rollback."""
    config = json.loads(Path(settings.xray_config_path).read_bytes())
    return {
        b["tag"]: b["fallbackTag"]
        for b in config.get("routing", {}).get("balancers", [])
        if b.get("tag", "").startswith("circle-") and b.get("fallbackTag", "").startswith("node-")
    }


class XrayManager:
    # Default deadline for acquiring `_lock` before the API endpoint
    # returns 503. Picked to be longer than the longest legitimate
    # critical section (config write + `xray -test` + reload, ~15 s
    # worst case) but short enough that one stuck reload doesn't wedge
    # every API endpoint that touches xray forever.
    #
    # Without it, one stuck holder (e.g. a sync getaddrinfo() inside
    # _apply_nftables hanging on a broken /etc/resolv.conf) queues every
    # subsequent routing-rule POST and /system/restart indefinitely. The
    # timeout drains the queue as 503 so the operator sees an error
    # rather than a frozen UI.
    LOCK_ACQUIRE_TIMEOUT: float = 30.0

    def __init__(self) -> None:
        self._process: Optional[asyncio.subprocess.Process] = None
        self._start_time: Optional[float] = None
        self._version: Optional[str] = None
        self._log_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
        # Whether xray should be running: set by a start, cleared only by an
        # explicit stop (a crash keeps it), so a reload can bring a crashed
        # xray back without starting one the operator stopped on purpose.
        self.wanted = False
        self.user_stopped = False
        self.recovered = False
        self._stopping = None
        self._snapshot_task = None

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @property
    def pid(self) -> Optional[int]:
        return self._process.pid if self.is_running else None

    @property
    def uptime(self) -> Optional[float]:
        if self._start_time and self.is_running:
            return time.time() - self._start_time
        return None

    @property
    def version(self) -> Optional[str]:
        return self._version

    async def get_version(self) -> Optional[str]:
        if not Path(settings.xray_binary).exists():
            return None
        try:
            proc = await asyncio.create_subprocess_exec(
                settings.xray_binary, "version",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            line = stdout.decode().splitlines()[0] if stdout else ""
            parts = line.split()
            return parts[1] if len(parts) > 1 else line
        except Exception as exc:
            logger.warning("Cannot get xray version: %s", exc)
            return None

    class LockBusyError(RuntimeError):
        """Raised when `_lock` is held past `LOCK_ACQUIRE_TIMEOUT`.

        API handlers should catch this and surface it as 503 Service
        Unavailable so the operator sees a clear "xray is busy" error
        instead of a hung response. The earlier behavior (unbounded
        `async with self._lock`) wedged every routing/system endpoint
        when one critical section hung — see class-level docstring."""

    async def _acquire_lock_or_raise(self, op_name: str) -> None:
        """Acquire `_lock` with a deadline. Raises LockBusyError if
        the lock is still held when the timeout elapses."""
        try:
            await asyncio.wait_for(
                self._lock.acquire(),
                timeout=self.LOCK_ACQUIRE_TIMEOUT,
            )
        except asyncio.TimeoutError as exc:
            logger.error(
                "xray_manager._lock busy >%.0fs while attempting %s — "
                "previous operation may be stuck. Check `docker logs "
                "pitun-backend` for the last 'xray' line.",
                self.LOCK_ACQUIRE_TIMEOUT, op_name,
            )
            raise XrayManager.LockBusyError(
                f"xray manager is busy (lock held >{self.LOCK_ACQUIRE_TIMEOUT:.0f}s)"
            ) from exc

    async def start(self) -> None:
        await self._acquire_lock_or_raise("start")
        try:
            await self._start_unlocked()
        finally:
            self._lock.release()

    async def stop(self) -> None:
        await self._acquire_lock_or_raise("stop")
        try:
            self.user_stopped = True
            self.wanted = False
            await self._stop_unlocked()
        finally:
            self._lock.release()

    async def restart(self) -> None:
        await self._acquire_lock_or_raise("restart")
        try:
            await self._stop_unlocked()
            await self._start_unlocked()
        finally:
            self._lock.release()

    async def reload(self) -> None:
        await self._acquire_lock_or_raise("reload")
        try:
            if self.is_running:
                await self._stop_unlocked()
            await self._start_unlocked()
            logger.info("xray reloaded (restart with new config)")
        finally:
            self._lock.release()

    async def _start_unlocked(self) -> None:
        if self.is_running:
            logger.warning("xray already running (pid=%d)", self.pid)
            return

        config_path = Path(settings.xray_config_path)
        if not config_path.exists():
            raise FileNotFoundError(f"xray config not found at {config_path}")

        xray_bin = settings.xray_binary
        if not Path(xray_bin).exists():
            raise FileNotFoundError(f"xray binary not found at {xray_bin}")

        os.makedirs(config_path.parent, exist_ok=True)

        env = os.environ.copy()
        env["XRAY_LOCATION_ASSET"] = str(Path(settings.xray_geoip_path).parent)
        from app.core.resource_limits import xray_env
        env.update(await xray_env())          # GOMEMLIMIT, only if the operator set one

        from app.core.recovery import remember, stamp
        signature = stamp()
        self._process = await asyncio.create_subprocess_exec(
            xray_bin, "run", "-config", str(config_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        self._start_time = time.time()
        self.wanted = True
        self.user_stopped = False
        self.recovered = False
        self._snapshot_task = asyncio.create_task(remember(self, self._process.pid, signature))
        logger.info("xray started (pid=%d)", self._process.pid)

        self._log_task = asyncio.create_task(self._read_logs())
        # All paths converge here, including boot, crash recovery, subscription
        # refresh and ordinary reloads. The file's exact fallback is effective
        # even before gRPC starts accepting calls.
        try:
            from app.core import xray_api
            for tag, target in saved_circle_targets().items():
                await xray_api.pin_when_ready(tag, target)
        except Exception as exc:
            logger.warning("Cannot confirm startup circle pin (%s)", type(exc).__name__)

    async def _stop_unlocked(self) -> None:
        global _tun_active
        if not self.is_running:
            return

        self._stopping = self._process
        logger.info("Stopping xray (pid=%d)", self._process.pid)
        try:
            self._process.send_signal(signal.SIGTERM)
            await asyncio.wait_for(self._process.wait(), timeout=10)
        except (asyncio.TimeoutError, ProcessLookupError):
            logger.warning("xray did not stop in time, killing")
            try:
                self._process.kill()
            except ProcessLookupError:
                pass
        finally:
            self._process = None
            self._stopping = None
            self._start_time = None
            if self._log_task:
                self._log_task.cancel()
                self._log_task = None

        if _tun_active:
            try:
                from app.core.tun import teardown_tun, tun_exists
                if await tun_exists():
                    await teardown_tun()
                    logger.info("tun0 interface removed")
            except Exception as exc:
                logger.warning("Failed to teardown tun0: %s", exc)
            _tun_active = False

    async def _read_logs(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            return
        from app.core.connection_history import connection_history
        try:
            from app.core.healthcheck import health_checker
            private_info, window = await _log_policy()
            from app.core.destination_stats import DestinationObserver
            destinations = DestinationObserver() if window is not None else None
            connection_history.monitor_pid = process.pid if window is not None else None
            clock = asyncio.get_running_loop().time
            async for line in process.stdout:
                text = line.decode(errors="replace").rstrip()
                if window is not None:
                    try:
                        burst = window.feed(text, clock())
                        if burst:
                            health_checker.report_burst(process.pid, burst)
                    except Exception as exc:
                        # A parser error must never stop draining the child.
                        logger.warning("Xray connection monitor paused (%s)", type(exc).__name__)
                        window = None
                        connection_history.monitor_pid = None
                if destinations is not None:
                    destinations.feed(text, clock())
                if private_info and "[Info]" in text[:40]:
                    continue
                await asyncio.gather(
                    _push_log(text),
                    _maybe_process_dns(text),
                )
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("Log reader error: %s", exc)
        finally:
            if connection_history.monitor_pid == process.pid:
                connection_history.monitor_pid = None

        # stdout EOF can precede delivery of the child's exit status.
        if self._process is process and self.wanted and self._stopping is not process:
            await process.wait()
            if self._process is not process or not self.wanted or self._stopping is process:
                return
            logger.error("xray process died unexpectedly (rc=%s)", self._process.returncode)
            async with self._lock:
                if self._process is not process or not self.wanted:
                    return
                await _apply_kill_switch_if_enabled()
            delay = crash_backoff.next_delay()
            if delay > 3:
                logger.warning("xray keeps crashing; next restart in %d s", delay)
                from app.core.events import record_event
                await record_event(
                    category="xray.restart_backoff",
                    severity="warning",
                    title="xray keeps crashing",
                    details=f"next restart attempt in {int(delay)} s",
                    dedup_window_sec=60,
                )
            # Waited outside the lock so Start/Stop stay responsive; Stop
            # cancels this task.
            await asyncio.sleep(max(0.0, delay - 3))
            if self.is_running:
                return
            if self.wanted and self._process is process:
                await _auto_restart_if_enabled()


async def _auto_restart_if_enabled(*, from_boot: bool = False) -> None:
    """Bring xray up if `auto_restart_xray=true` and a node is active.

    `from_boot=True` is set by the lifespan startup hook — that's a
    normal container start, not a watchdog recovery, so we suppress
    the `xray.auto_restarted` event in that case (otherwise every
    deploy/reboot pollutes the Recent Events feed with a fake "xray
    auto-restarted" warning, which is what we want to avoid surfacing).
    The crash-monitor (`XrayManager._monitor`) calls without args, so
    real unexpected exits still emit the event.
    """
    try:
        from sqlmodel import select
        from sqlmodel.ext.asyncio.session import AsyncSession
        from app.database import get_async_engine
        from app.models import Settings as DBSettings, Node

        async with AsyncSession(get_async_engine()) as session:
            row = (await session.exec(
                select(DBSettings).where(DBSettings.key == "auto_restart_xray")
            )).first()
            enabled = row and row.value.lower() == "true"
            if not enabled:
                return

            node_count = len((await session.exec(select(Node).where(Node.enabled == True))).all())
            if node_count == 0:
                logger.warning("Auto-restart skipped: no enabled nodes configured")
                return

        logger.info("Auto-restarting xray after crash (waiting 3s)...")
        await asyncio.sleep(3)
        if xray_manager.user_stopped or xray_manager.is_running:
            return

        from app.api.system import _apply_nftables, _load_settings_map, _regenerate_and_write

        async with AsyncSession(get_async_engine()) as session:
            await _regenerate_and_write(session)

        # _regenerate_and_write validated the candidate before publishing.
        # Match manual start/reload. The local resolver may need xray itself
        # to answer DNS for NaiveProxy. Resolving earlier can leave the
        # sidecar's upstream out of bypass_dst4 until the next reload.
        # Always acquire the process lock AFTER generation. A GeoData restore
        # can hold the config lock while restarting the process.
        async with xray_manager._lock:
            if xray_manager.user_stopped or xray_manager.is_running:
                return
            await xray_manager._start_unlocked()
        async with AsyncSession(get_async_engine()) as session:
            await _apply_nftables(session, await _load_settings_map(session))
        logger.info("xray auto-restarted successfully")
        if not from_boot:
            from app.core.events import record_event
            await record_event(
                category="xray.auto_restarted",
                severity="warning",
                title="xray auto-restarted",
                details="xray exited unexpectedly and was relaunched by the watchdog",
                # 60s dedup so a restart loop doesn't bury other events.
                dedup_window_sec=60,
            )

    except Exception as exc:
        logger.error("Auto-restart failed: %s", exc)
        if not from_boot:
            from app.core.events import record_event
            await record_event(
                category="xray.auto_restart_failed",
                severity="error",
                title="xray auto-restart failed",
                details=str(exc),
                dedup_window_sec=60,
            )


async def _apply_kill_switch_if_enabled() -> None:
    try:
        from sqlmodel import select
        from sqlmodel.ext.asyncio.session import AsyncSession
        from app.database import get_async_engine
        from app.models import Settings as DBSettings, Node
        from app.core.nftables import nftables_manager

        async with AsyncSession(get_async_engine()) as session:
            row = (await session.exec(
                select(DBSettings).where(DBSettings.key == "kill_switch")
            )).first()
            enabled = row and row.value.lower() == "true"
            if not enabled:
                return
            nodes = (await session.exec(select(Node).where(Node.enabled == True))).all()
            vpn_ips = list({n.address for n in nodes if n.address})

        if not await nftables_manager.apply_kill_switch(vpn_server_ips=vpn_ips):
            logger.error("Could not install kill switch")
    except Exception as exc:
        logger.error("Failed to apply kill switch on crash: %s", exc)


async def _log_policy():
    """Resolve the panel's log visibility once for the lifetime of this process."""
    from sqlmodel import select
    from sqlmodel.ext.asyncio.session import AsyncSession
    from app.core.speedtest import diagnostic_hosts
    from app.core.connection_history import connection_history
    from app.core.xray_failures import XrayFailureWindow
    from app.database import get_async_engine
    from app.models import Settings

    try:
        async with AsyncSession(get_async_engine()) as session:
            level = (await session.exec(select(Settings.value).where(Settings.key == "log_level"))).first() or "warning"
            if level not in ("warning", "info", "debug"):
                return True, None
            return level == "warning", XrayFailureWindow(diagnostic_hosts(), connection_history.observe)
    except Exception as exc:
        logger.warning("Xray connection monitor unavailable (%s)", type(exc).__name__)
        return True, None


async def _push_log(line: str) -> None:
    if log_queue.full():
        try:
            log_queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    await log_queue.put(line)

    # Fan out to every live viewer. Never await a subscriber: one stalled
    # WebSocket must not back-pressure the log pump. A full queue drops
    # its own oldest line instead.
    for q in list(_log_subscribers):
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(line)
        except asyncio.QueueFull:
            pass


async def _maybe_process_dns(line: str) -> None:
    global _dns_log_enabled, _dns_log_checked

    if "app/dns:" not in line:
        return
    try:
        now = time.time()
        if now - _dns_log_checked > _DNS_LOG_CACHE_TTL:
            from sqlmodel import select
            from sqlmodel.ext.asyncio.session import AsyncSession
            from app.database import get_async_engine
            from app.models import Settings as DBSettings
            async with AsyncSession(get_async_engine()) as session:
                row = (await session.exec(
                    select(DBSettings).where(DBSettings.key == "dns_query_log_enabled")
                )).first()
                _dns_log_enabled = bool(row and row.value.lower() == "true")
            _dns_log_checked = now

        from app.core import domain_stats
        stats_on = await domain_stats.collecting()
        if _dns_log_enabled or stats_on:
            from app.core.dns_logger import process_log_line
            await process_log_line(line, store_log=_dns_log_enabled, store_stats=stats_on)
    except Exception:
        pass


_dns_log_enabled: bool = False
_dns_log_checked: float = 0.0
_DNS_LOG_CACHE_TTL = 60.0  # seconds

xray_manager = XrayManager()
