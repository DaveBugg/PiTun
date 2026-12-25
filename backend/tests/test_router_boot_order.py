"""Host-independent boot checks. No system tools or wireless hardware required."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from app.core import ipv6, network_config, wifi


@pytest.fixture
def clock(monkeypatch):
    ticks = [0.0]
    timer = SimpleNamespace(monotonic=lambda: ticks[0],
                            sleep=lambda delay: ticks.__setitem__(0, ticks[0] + delay))
    monkeypatch.setattr(wifi, "time", timer)
    return ticks


def result(code=0, text=""):
    return SimpleNamespace(returncode=code, stdout=text)


@pytest.mark.parametrize("absent", [8, 127, None])
def test_radio_without_network_manager(monkeypatch, clock, absent):
    def run(args, **kw):
        if args[0] == "nmcli":
            if absent is None:
                raise FileNotFoundError
            return result(absent)
        assert args == ["test", "-S", "/run/wpa_supplicant/wlan1"]
        return result(1)
    monkeypatch.setattr(network_config, "host_run", run)
    wifi.prepare_radio("wlan1")
    assert clock[0] >= 0.5


def test_radio_waits_for_both_managers_and_a_stable_release(monkeypatch, clock):
    manager = iter([30, 10, 10, 30, 10, 10, 10])
    sockets = iter([0, 1, 1, 1, 1])

    def run(args, **kw):
        if args[0] == "test":
            return result(next(sockets))
        if args[1] == "device":
            return result()
        return result(0, f"{next(manager)} (localized state)")
    monkeypatch.setattr(network_config, "host_run", run)
    wifi.prepare_radio("wlp2s0")
    assert clock[0] == 1.5


@pytest.mark.parametrize("state", [result(0, "30 (disconnected)"), result(1), result(0, "10 (unmanaged)")])
def test_busy_radio_is_never_claimed(monkeypatch, clock, state):
    monkeypatch.setattr(network_config, "host_run",
                        lambda args, **kw: result() if args[0] == "test" else state)
    with pytest.raises(wifi.WifiConfigError, match="did not release"):
        wifi.prepare_radio("wlan0", timeout=1)


@pytest.mark.parametrize("kind,channel,operstate,port,ready", [
    ("AP/VLAN", "channel 1", "up", "3", False),
    ("AP", "", "up", "3", False),
    ("AP", "channel 1", "down", "3", False),
    ("AP", "channel 1", "up", "2", False),
    ("AP", "channel 1", "up", None, False),
    ("AP", "channel 1", "up", "3", True),
    ("AP", "channel 36", "unknown", "3", True),
])
def test_ap_and_bridge_readiness(monkeypatch, tmp_path, clock, kind, channel, operstate, port, ready):
    monkeypatch.setattr(wifi, "_SYS_NET", tmp_path)
    radio = tmp_path / "wifi0"
    radio.mkdir()
    (radio / "operstate").write_text(operstate)
    (radio / "carrier").write_text("1")
    if port:
        member = tmp_path / "lan0" / "brif" / "wifi0"
        member.mkdir(parents=True)
        (member / "state").write_text(port)
    monkeypatch.setattr(network_config, "host_run", Mock(return_value=result(0, f"type {kind}\n{channel}\n")))
    assert wifi._radio_is_ap("wifi0", bridge="lan0", timeout=2) is ready


def test_legacy_container_stopped_gracefully(monkeypatch):
    client = Mock()
    monkeypatch.setattr(wifi, "_docker_client", lambda: client)
    assert wifi._stop_sync() == {"running": False}
    assert client.containers.get.return_value.mock_calls == [call.stop(timeout=5), call.remove()]


@pytest.mark.asyncio
async def test_ipv6_policy_waits_for_router_configuration(monkeypatch):
    apply = Mock(return_value=True)
    monkeypatch.setattr(ipv6, "apply", apply)
    monkeypatch.setattr(ipv6, "network_lock", asyncio.Lock())
    async with ipv6.network_lock:
        task = asyncio.create_task(ipv6.apply_async({}, explicit=True))
        await asyncio.sleep(0)
        assert not task.done()
        apply.assert_not_called()
    assert await task
    apply.assert_called_once_with({}, explicit=True, drift_only=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_watchdog_cannot_retry_during_first_boot(monkeypatch, fails):
    from app import main
    from app.core.healthcheck import health_checker
    from app.core.router_watchdog import router_watchdog

    app = SimpleNamespace(state=SimpleNamespace(network_booting=True, network_failed=False))
    start = Mock()
    monkeypatch.setattr(router_watchdog, "start", start)
    check = Mock()
    monkeypatch.setattr(health_checker, "start", check)

    async def boot():
        start.assert_not_called()
        check.assert_not_called()
        if fails:
            raise RuntimeError("unavailable")

    monkeypatch.setattr(main, "_boot_network", boot)
    await main._start_network(app)
    assert not app.state.network_booting
    assert app.state.network_failed is fails
    start.assert_called_once_with()
    check.assert_called_once_with()
