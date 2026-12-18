"""Regression coverage for node and SSH probes bypassing host DNS encryption."""
import socket
import time
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from app.api import diagnostics
from app.core import host_doh, host_doh_worker, probe_dns, ssh
from app.core.healthcheck import HealthChecker


@pytest.fixture
def service(tmp_path, monkeypatch):
    policy = tmp_path / "host-doh.nft"
    policy.write_text(host_doh.policy([host_doh_worker.ENDPOINTS[i] for i in (0, 2)]))
    state = SimpleNamespace(stdout="UnitFileState=enabled\nActiveState=active\n")
    monkeypatch.setattr(host_doh, "_POLICY", str(policy))
    monkeypatch.setattr(host_doh, "_probe_cache", None)
    monkeypatch.setattr(host_doh.host, "_can_use_nsenter", lambda: True)
    monkeypatch.setattr(host_doh.host, "host_path_exists", lambda _: True)
    monkeypatch.setattr(host_doh.host, "host_run", Mock(return_value=state))
    return policy, state


@pytest.mark.asyncio
async def test_existing_doh_installation_protects_checks_ssh_and_diagnostics(service, monkeypatch):
    # Exercise packet encoding and response parsing, including transaction IDs.
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)

    def answer(size):
        q = client.send.call_args.args[0]
        return q[:2] + bytes.fromhex("81800001000100000000") + q[12:] + bytes.fromhex(
            "c00c000100010000000a0004c0000209"
        )

    client.recv.side_effect = answer
    monkeypatch.setattr(probe_dns, "socket", SimpleNamespace(
        socket=Mock(return_value=client), AF_INET=socket.AF_INET, SOCK_DGRAM=socket.SOCK_DGRAM,
    ))
    assert await HealthChecker._resolve_direct("node.example.test") == "192.0.2.9"
    assert await ssh._resolve_direct("box.example.test") == "192.0.2.9"
    diag = await diagnostics._check_dns_udp()
    assert diag["ok"] and "DoH" in diag["detail"]
    assert client.connect.call_args_list == [call(("127.0.0.1", host_doh_worker.BASE_PORT))] * 3
    client.setsockopt.assert_not_called()
    host_doh.host.host_run.assert_called_once()


def test_listener_failure_retries_only_another_configured_listener(service, monkeypatch):
    request = Mock(side_effect=[TimeoutError(), "192.0.2.7"])
    monkeypatch.setattr(probe_dns, "_lookup", request)
    assert probe_dns.lookup("node.example.test") == ("192.0.2.7", True)
    assert request.call_args_list == [
        call("node.example.test", ("127.0.0.1", host_doh_worker.BASE_PORT + i)) for i in (0, 2)
    ]


@pytest.mark.asyncio
async def test_all_listeners_down_no_plain_retry(service, monkeypatch):
    query = Mock(side_effect=ConnectionRefusedError())
    monkeypatch.setattr(probe_dns, "_lookup", query)
    for check in (HealthChecker._resolve_direct, ssh._resolve_direct):
        with pytest.raises(OSError):
            await check("node.example.test")
    assert not (await diagnostics._check_dns_udp())["ok"]
    assert query.call_count == 6
    assert all(c.args[1][0] == "127.0.0.1" and c.args[1][1] != 53 for c in query.call_args_list)


@pytest.mark.parametrize("failure", ["inactive", "failed", "activating", "timeout", "missing", "unknown"])
def test_uncertain_protection_never_sends_plaintext(service, failure, monkeypatch):
    policy, state = service
    if failure == "timeout":
        host_doh.host.host_run.side_effect = TimeoutError()
    elif failure == "missing":
        policy.unlink()
    elif failure == "unknown":
        policy.write_text("dnat to 192.0.2.2:53")
    else:
        state.stdout = f"UnitFileState=enabled\nActiveState={failure}\n"
    query = Mock()
    monkeypatch.setattr(probe_dns, "_lookup", query)
    with pytest.raises(OSError):
        probe_dns.lookup("node.example.test")
    query.assert_not_called()


@pytest.mark.parametrize("installed", [False, True])
def test_unconfigured_and_explicitly_disabled_keep_legacy_behavior(service, installed, monkeypatch):
    policy, state = service
    if installed:
        state.stdout = "ActiveState=inactive\nUnitFileState=disabled\n"
    else:
        policy.unlink()
        monkeypatch.setattr(host_doh.host, "host_path_exists", lambda _: False)
    query = Mock(return_value="192.0.2.2")
    monkeypatch.setattr(probe_dns, "_lookup", query)
    assert probe_dns.lookup("node.example.test") == ("192.0.2.2", False)
    query.assert_called_once_with("node.example.test", ("8.8.8.8", 53))


@pytest.mark.asyncio
async def test_ip_literals_skip_lookups(service):
    for resolver in (HealthChecker._resolve_direct, ssh._resolve_direct):
        assert await resolver("192.0.2.9") == "192.0.2.9"
    host_doh.host.host_run.assert_not_called()


def test_enabling_doh_invalidates_cached_plain_path(service, monkeypatch):
    host_doh._probe_cache = (time.monotonic() + 60, ())
    monkeypatch.setattr(host_doh, "status", lambda: {"enabled": True})
    host_doh.apply(True)
    assert host_doh.probe_ports() == (host_doh_worker.BASE_PORT, host_doh_worker.BASE_PORT + 2)
