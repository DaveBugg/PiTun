"""Operator error log: detail on disk, short safe message for the UI."""
import httpx
import pytest

from app.core import error_log


@pytest.fixture
def log_file(tmp_path, monkeypatch):
    path = tmp_path / "errors.log"
    monkeypatch.setattr(error_log, "log_path", lambda: path)
    monkeypatch.setattr(error_log, "_handler_ready", False)
    for h in list(error_log._log.handlers):
        error_log._log.removeHandler(h)
        h.close()
    yield path
    for h in list(error_log._log.handlers):
        error_log._log.removeHandler(h)
        h.close()


def test_message_is_generic_and_detail_goes_to_the_log(log_file):
    exc = RuntimeError("boom: token=SECRET123 at /srv/x")
    msg = error_log.record("subscription.fetch", exc, subscription_id=7)
    assert "SECRET123" not in msg and "/srv/x" not in msg
    text = log_file.read_text(encoding="utf-8")
    assert "SECRET123" in text and "subscription.fetch" in text and "subscription_id=7" in text
    assert "Traceback" not in msg


def test_http_status_and_timeout_are_readable():
    req = httpx.Request("GET", "https://sub.example.test/x?t=1")
    resp = httpx.Response(403, request=req)
    assert error_log.public_message(httpx.HTTPStatusError("x", request=req, response=resp)) == "HTTP 403"
    assert error_log.public_message(httpx.ReadTimeout("x")) == "timed out"
    assert error_log.public_message(httpx.ConnectError("x")) == "could not connect"
    import socket
    assert error_log.public_message(socket.gaierror()) == "name resolution failed"


def test_redact_url_drops_credentials_path_and_query():
    assert error_log.redact_url("https://u:pw@sub.example.test:8443/a/b?token=zzz") == "https://sub.example.test/…"
    assert error_log.redact_url("not a url") == "<url>"


def test_tail_returns_the_last_lines(log_file):
    for i in range(5):
        error_log.record("t", ValueError(f"e{i}"))
    got = error_log.tail(3)
    assert len(got) == 3


def test_exception_and_context_are_one_event(log_file):
    try:
        raise ValueError("first\nsecond")
    except ValueError as exc:
        error_log.record("scope\rtest", exc, **{"key\nline": "a\r\nb"})
    line, = log_file.read_text(encoding="utf-8").splitlines()
    assert "Traceback" in line and "first␊second" in line and "key␊line" in line
    assert error_log.tail() == [line]


@pytest.mark.parametrize("configured", [True, False])
def test_child_logs_are_one_line_per_sink(monkeypatch, capsys, configured):
    import logging
    from collections import deque
    from app.core import log_buffer

    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [logging.StreamHandler()] if configured else [])
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.setattr(log_buffer, "_buffer", deque())
    log_buffer.install()
    log_buffer.install()
    try:
        raise ValueError("first\nsecond")
    except ValueError:
        logging.getLogger("app.test.child").exception("value=%s", "a\r\nb\u2028c\x85d")
    line, = capsys.readouterr().err.splitlines()
    assert "a␍␊b␊c␊d" in line and "first␊second" in line
    assert log_buffer.get_lines() == [line]
