"""Correlate TCP dispatch and outbound errors within a single Xray process."""
import re
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Callable, Optional


def monitor_enabled(values: dict[str, str]) -> bool:
    return (
        values.get("failover_enabled", "false").lower() == "true"
        and values.get("circle_http_probe", "true").lower() == "true"
        and values.get("log_level", "warning") in ("warning", "info", "debug")
    )


# Only accept Xray's own structured prefix, not a string inside a URL or error.
_PREFIX = r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(?:\.\d+)? \[(?:Info|Warning|Error)\] \[(\d{1,12})\] "
_ROUTE = re.compile(
    _PREFIX + r"app/dispatcher: taking detour \[node-(\d{1,18})\] for \[tcp:(\[[0-9a-fA-F:%.]+\]|[^\s:\[\]]{1,253}):\d{1,5}\]"
)
_ERROR = re.compile(_PREFIX + r"app/proxyman/outbound: (?:app/proxyman/outbound: )?failed to process outbound traffic\b")
_FAILURES = (
    "failed to find an available destination", "all retry attempts failed",
    "failed to dial", "connection refused", "connection reset by peer",
    "network is unreachable", "no route to host", "i/o timeout", "handshake timeout",
)


def is_dial_failure(line: str, start: int) -> bool:
    detail = line[start:start + 1536].lower()
    return "context canceled" not in detail and any(reason in detail for reason in _FAILURES)


@dataclass(frozen=True)
class FailureBurst:
    node_id: int
    count: int
    destinations: int
    at: float


class XrayConnectionObserver:
    """Passive, process-local correlation. Session IDs can collide across processes."""
    MAX_PENDING = 4096
    MAX_AGE = 45.0

    def __init__(self, ignored_hosts: set[str], observe: Optional[Callable[[int, bool], None]] = None):
        self._observe = observe
        self._ignored = ignored_hosts
        self._pending: OrderedDict[str, tuple[float, int, int]] = OrderedDict()

    def feed(self, line: str, now: float) -> FailureBurst | None:
        if "app/dispatcher: taking detour [node-" in line:
            route = _ROUTE.match(line)
            if route:
                session, node, host = route.groups()
                host = host.lower().rstrip(".")
                self._pending.pop(session, None)
                if host not in self._ignored:
                    # Hash is process-local and used solely for distinct counts.
                    self._pending[session] = (now, int(node), hash(host))
                    if self._observe:
                        self._observe(int(node), False)
                    if len(self._pending) > self.MAX_PENDING:
                        self._pending.popitem(last=False)
            return None
        if "failed to process outbound traffic" not in line:
            return None
        error = _ERROR.match(line)
        if not error:
            return None
        request = self._pending.pop(error[1], None)
        if not request or now - request[0] > self.MAX_AGE:
            return None
        _, node_id, host_key = request
        if not is_dial_failure(line, error.end()):
            return None
        # Cooldown limits accelerated checks, never the displayed error count.
        if self._observe:
            self._observe(node_id, True)
        return self._failure(node_id, host_key, now)

    def _failure(self, node_id: int, host_key: int, now: float) -> FailureBurst | None:
        return None


class XrayFailureWindow(XrayConnectionObserver):
    """Only the main process can produce a health-check trigger."""

    WINDOW = 15.0
    MIN_ERRORS = 6
    MIN_HOSTS = 3
    COOLDOWN = 60.0

    def __init__(self, ignored_hosts: set[str], observe: Optional[Callable[[int, bool], None]] = None):
        super().__init__(ignored_hosts, observe)
        self._recent: deque[tuple[float, int, int]] = deque(maxlen=128)
        self._cooldown: OrderedDict[int, float] = OrderedDict()

    def _failure(self, node_id: int, host_key: int, now: float) -> FailureBurst | None:
        if self._cooldown.get(node_id, 0) > now:
            return None

        self._recent.append((now, node_id, host_key))
        if len(self._recent) < self.MIN_ERRORS:
            return None
        hosts = [h for t, n, h in self._recent if n == node_id and now - t <= self.WINDOW]
        if len(hosts) < self.MIN_ERRORS or len(set(hosts)) < self.MIN_HOSTS:
            return None
        self._cooldown[node_id] = now + self.COOLDOWN
        self._cooldown.move_to_end(node_id)
        if len(self._cooldown) > 128:
            self._cooldown.popitem(last=False)
        return FailureBurst(node_id, len(hosts), len(set(hosts)), now)
