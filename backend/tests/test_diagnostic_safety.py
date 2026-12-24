"""Regression checks for diagnostic parsers and local resource boundaries."""
import ssl
from unittest.mock import Mock, patch

import pytest

from app.core import custom_templates, dns_trace, host_doh_worker, ipv6_probe, net


def _route(payload):
    frame = b"\0" + len(payload).to_bytes(4, "big") + payload
    with patch.object(dns_trace.subprocess, "run", return_value=Mock(stdout=frame)):
        return dns_trace.site_route("site.example.test")


def test_route_reads_group_lengths_before_the_outbound():
    group = dns_trace._field(11, b"Zb" * 80)
    outbound = dns_trace._field(12, b"node-12.A_b")
    assert _route(outbound) == "node-12.A_b"
    assert _route(group * 100 + outbound) == "node-12.A_b"


@pytest.mark.parametrize("payload", [
    b"Z\x05ab\x04node", b"b\x04abc", b"b\x03abcX", b"b\x03a\nc",
    b"Z\x80\x80", b"Z" + b"\x80" * 5 + b"\x01Xb\x01y",
    dns_trace._field(12, b"a" * 101), dns_trace._field(11, b"Zb" * 1000),
], ids=["group-size", "short", "trailing", "control", "truncated", "overflow", "long", "no-outbound"])
def test_route_ignores_invalid_or_incomplete_fields(payload):
    assert _route(payload) is None


def test_host_doh_preserves_certificate_checks_and_stricter_minimum():
    ctx = host_doh_worker.tls_context()
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
    for version in (ssl.TLSVersion.MINIMUM_SUPPORTED, ssl.TLSVersion.TLSv1_3):
        with patch.object(ssl, "create_default_context", return_value=Mock(minimum_version=version)):
            assert host_doh_worker.tls_context().minimum_version == max(version, ssl.TLSVersion.TLSv1_2)


@pytest.mark.parametrize("name", ["../outside", "child/path", "a\\b", "bad\n", "a" * 65])
def test_invalid_template_id_never_reaches_disk(name):
    with patch.object(custom_templates, "_custom_dir", side_effect=AssertionError):
        assert custom_templates.get_custom(name) is None
        assert custom_templates.get_archive_bytes(name) is None
        assert not custom_templates.delete_custom(name)


@pytest.mark.parametrize("busy", [False, True])
def test_availability_probe_closes_without_listening(busy):
    with patch.object(net.socket, "socket") as create:
        sock = create.return_value
        if busy:
            sock.bind.side_effect = OSError
        assert net.host_port_free(23456) is not busy
        sock.bind.assert_called_once()
        sock.listen.assert_not_called()
        sock.close.assert_called_once()


def test_ipv6_probe_does_not_subscribe_on_unspecified_interface():
    with patch.object(ipv6_probe, "_listen") as listen:
        assert ipv6_probe._lan("")["status"] == "unavailable"
        listen.assert_not_called()


def test_import_errors_do_not_log_links_or_parser_input(caplog):
    import logging
    from app.core import uri_parser

    parser = Mock(side_effect=ValueError("private input"))
    with caplog.at_level(logging.DEBUG, logger=uri_parser.__name__), \
            patch.dict(uri_parser._PARSERS, {"sample://": parser}):
        assert uri_parser.parse_uri("sample://private-link") is None
        assert uri_parser.parse_uri_list("proxies: [private-value") == []
    assert "private" not in caplog.text
    assert "ValueError" in caplog.text and "YAML parse error" in caplog.text
