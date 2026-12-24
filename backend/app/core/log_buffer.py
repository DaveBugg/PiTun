"""In-memory ring buffer for recent log lines — used by diagnostics API."""
import logging
from collections import deque
from threading import Lock

_MAX_LINES = 2000
_buffer: deque[str] = deque(maxlen=_MAX_LINES)
_lock = Lock()
_FORMAT = "%(asctime)s  %(levelname)-8s  %(name)s — %(message)s"
_OTHER_BREAKS = str.maketrans({ch: "␊" for ch in "\v\f\x1c\x1d\x1e\x85\u2028\u2029"})


def single_line(text: str) -> str:
    """Escape line breaks in audit fields and in fully rendered log events."""
    return text.replace("\r", "␍").replace("\n", "␊").translate(_OTHER_BREAKS)


class SingleLineFormatter(logging.Formatter):
    """Keep each event on one line, including arguments and exception text."""

    def format(self, record: logging.LogRecord) -> str:
        return single_line(super().format(record))


class BufferHandler(logging.Handler):
    """Logging handler that appends formatted records to a deque."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            with _lock:
                _buffer.append(line)
        except Exception:
            pass


def get_lines(n: int = 100, level_filter: str = "") -> list[str]:
    """Return last *n* log lines, optionally filtered by level."""
    with _lock:
        lines = list(_buffer)
    # Take tail
    lines = lines[-n:]
    if level_filter:
        fl = level_filter.upper()
        lines = [l for l in lines if fl in l]
    return lines


def install(fmt: str = _FORMAT) -> None:
    """Format at the handlers, since child records bypass root logger filters."""
    root = logging.getLogger()
    logging.basicConfig(level=logging.INFO, format=fmt)
    # Imports can trigger basicConfig before application startup. Cover that
    # console as well, leaving custom handlers (e.g. test capture) intact.
    for existing in root.handlers:
        if type(existing) is logging.StreamHandler and (
            existing.formatter is None or type(existing.formatter) is logging.Formatter
        ):
            existing.setFormatter(SingleLineFormatter(fmt))
    if any(isinstance(h, BufferHandler) for h in root.handlers):
        return
    handler = BufferHandler()
    handler.setFormatter(SingleLineFormatter(fmt))
    root.addHandler(handler)
