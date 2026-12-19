from unittest.mock import Mock, AsyncMock

import pytest

from app.core import wifi, wifi_analysis as survey, router_mode, router_watchdog as wd


PHY = """Supported interface modes:
   * managed
   * AP
 * 2412.0 MHz [1] (20.0 dBm)
 * 2437 MHz [6] (20.0 dBm)
 * 2462 MHz [11] (disabled)
 * 5180.0 MHz [36] (20.0 dBm)
 * 5200 MHz [40] (no IR)
 * 5220 MHz [44] (radar detection)
 * 5955.0 MHz [1] (20.0 dBm)
 valid interface combinations:
    * #{ managed, P2P-client } <= 2, #{ AP, P2P-GO } <= 1,
      total <= 2, #channels <= 2
    * #{ AP } <= 4, total <= 4, #channels <= 1
"""


def test_two_channels_alone_do_not_mean_two_aps():
    assert not survey.simultaneous(PHY)
    assert not survey.simultaneous(PHY.replace(" AP,", " AP/VLAN,"))
    assert survey.simultaneous(PHY.replace("GO } <= 1", "GO } <= 2"))
    assert survey.channels_for(PHY) == {"2.4": [1, 6], "5": [36]}
    assert not any(survey.channels_for(PHY.replace("* AP\n", "* AP/VLAN\n")).values())


def fake_radios(monkeypatch, text=PHY):
    monkeypatch.setattr(survey.nc, "_phy_for", {"wifi0": "phy0", "wifi1": "phy1", "same": "phy0"}.get)
    monkeypatch.setattr(survey, "iw", lambda *args, **kw: text)


def test_dual_requires_independent_radios_or_explicit_support(monkeypatch):
    fake_radios(monkeypatch)
    plan = survey.dual_plan
    assert plan(["wifi0", "wifi1"], "wan", 0, 0) == ("wifi0", "wifi1", 6, 36)
    for ports in (["wifi0"], ["wifi0", "same"], ["wifi0", "missing"]):
        with pytest.raises(wifi.WifiConfigError):
            plan(ports, "wan", 6, 36)
    with pytest.raises(wifi.WifiConfigError):
        plan(["wifi0", "wifi1"], "same", 1, 36)
    with pytest.raises(wifi.WifiConfigError):
        plan(["wifi0", "wifi1"], "wan", 6, 40)
    fake_radios(monkeypatch, PHY.replace("GO } <= 1", "GO } <= 2"))
    assert plan(["wifi0"], "wan", 1, 36) == ("wifi0", "wifi0", 1, 36)


def test_dual_runs_one_hostapd_and_checks_both_radios(tmp_path, monkeypatch):
    docker = Mock()
    container = docker.containers.run.return_value
    container.status = "running"
    container.logs.return_value = b"failed"
    monkeypatch.setattr(wifi, "CONF_DIR", str(tmp_path))
    monkeypatch.setattr(wifi, "_docker_client", lambda: docker)
    monkeypatch.setattr(wifi.time, "sleep", lambda _: None)
    verify = Mock(side_effect=[True, False])
    monkeypatch.setattr(wifi, "_radio_is_ap", verify)
    cfg = wifi.WifiConfig("wifi0", "SameNetwork", "testonlywifi", "DE", bridge="br-lan")
    with pytest.raises(wifi.WifiConfigError, match="wifi1"):
        wifi._dual_sync(cfg, ("wifi0", "wifi1", 6, 36))
    container.stop.assert_called_once()
    assert [c.kwargs["channel"] for c in verify.call_args_list] == [6, 36]
    assert docker.containers.run.call_args.kwargs["command"] == ["/etc/hostapd/hostapd-5.conf"]
    for path, channel in [(wifi.CONF_NAME, 6), (wifi.SECOND_CONF, 36)]:
        text = (tmp_path / path).read_text()
        assert "bridge=br-lan" in text and "ssid=SameNetwork" in text and f"channel={channel}" in text


def test_single_phy_virtual_ap_is_ours_before_deleting(tmp_path, monkeypatch):
    monkeypatch.setattr(wifi, "_SYS_NET", tmp_path)
    (tmp_path / "wifi0").mkdir()
    (tmp_path / "wifi0/address").write_text("02:11:22:33:44:55")
    ap = tmp_path / wifi.SECOND_AP
    ap.mkdir()
    tag = ap / "ifalias"
    tag.write_text("someone else")
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(survey.nc, "host_run", run)
    wifi._remove_virtual()
    run.assert_not_called()
    monkeypatch.setattr(wifi, "prepare_radio", lambda _: None)
    def mark(*args):
        tag.write_text(args[-1])
        return Mock(returncode=0)
    monkeypatch.setattr(wifi, "_ip", mark)
    start = Mock(side_effect=wifi.WifiConfigError("test"))
    monkeypatch.setattr(wifi, "_start_sync", start)
    cfg = wifi.WifiConfig("wifi0", "Both", "testonlywifi", "DE", bridge="br-lan")
    with pytest.raises(wifi.WifiConfigError):
        wifi._dual_sync(cfg, ("wifi0", "wifi0", 6, 36))
    assert start.call_args.args[1].interface == wifi.SECOND_AP
    assert run.call_args.args[0] == ["iw", "dev", wifi.SECOND_AP, "del"]


def test_survey_ignores_zero_missing_and_reset_counters():
    raw = "Survey data from wifi0\n frequency: 2412.0 MHz\n channel active time: 200 ms\n channel busy time: 80 ms"
    before = survey.survey(raw)
    after = {2412: (300, 120)}
    assert survey.load_percent(before, after, 2412) == 40
    assert survey.load_percent(after, before, 2412) is None
    weak = survey.rank("2.4", [1, 6], [], before, after, 1)
    assert weak["recommended"] is None and weak["rows"][1]["busy"] is None
    seen = survey.neighbours("BSS confidential\n freq: 2417\n signal: -50 dBm\n SSID: Private\n")
    result = survey.rank("2.4", [1, 6], seen, before, after, 1)
    assert "Private" not in str(result) and "confidential" not in str(result)
    assert result["recommended"] == 6 and result["basis"] == "neighbours"


def test_manual_measurement_never_scans_implicitly(monkeypatch):
    iw = Mock(return_value=None)
    monkeypatch.setattr(survey, "iw", iw)
    monkeypatch.setattr(survey.time, "sleep", lambda _: None)
    radio = dict(name="wifi0", channels={"2.4": [1, 6]})
    assert survey.measure(radio, False)["scan"] == "off"
    assert not any("scan" in call.args for call in iw.call_args_list)
    assert survey.measure(radio, True)["scan"] == "unavailable"
    assert any(call.args[-2:] == ("scan", "passive") for call in iw.call_args_list)


@pytest.fixture
def router(client, auth_headers, monkeypatch):
    fake_radios(monkeypatch)
    monkeypatch.setattr(survey.nc, "list_interfaces", lambda: [
        {"name": n, "wireless": n.startswith("wifi")} for n in ("lan", "wan", "wifi0", "wifi1")])
    monkeypatch.setattr(survey.nc, "wifi_capabilities", lambda n: {"wireless": n.startswith("wifi"), "ap_capable": True})
    monkeypatch.setattr(survey.nc, "is_wireless", lambda n: n.startswith("wifi"))
    apply = AsyncMock(return_value={"mode": "router"})
    monkeypatch.setattr(router_mode, "apply", apply)
    patch = lambda **kwargs: client.patch("/api/system/settings", headers=auth_headers, json=kwargs)
    res = patch(operating_mode="router", lan_interface="lan", wan_interface="wan",
                lan_extra_interfaces="wifi0", wifi_enabled=True, wifi_band="2.4", wifi_channel=6)
    assert res.status_code == 204, res.text
    client.post("/api/network/router-mode/confirm", headers=auth_headers)
    apply.reset_mock()
    return patch, apply


def test_reject_unsupported_dual_before_touching_live_router(router):
    patch, apply = router
    assert patch(wifi_band="dual").status_code == 400
    apply.assert_not_awaited()


def test_wifi_sysfs_only_accepts_interface_names(monkeypatch):
    read = Mock(side_effect=AssertionError("unexpected sysfs read"))
    monkeypatch.setattr(survey.nc, "open", read, raising=False)
    for invalid in ("", ".", "..", "port/name", "port\\name", "port\x00"):
        assert survey.nc._phy_for(invalid) is None
        assert not survey.nc.is_wireless(invalid)
    read.assert_not_called()
    assert survey.nc._wireless_dir("wl-0.1") == "/sys/class/net/wl-0.1"


def test_survey_preserves_radio_order_and_checks_selected_uplink(router, client, auth_headers, monkeypatch):
    inspect = Mock(return_value={"radios": [], "dual": None})
    monkeypatch.setattr(survey, "inspect", inspect)
    url = "/api/network/wifi/survey"
    assert client.post(url, json=dict(ports=["wifi1", "wifi0"]), headers=auth_headers).status_code == 200
    inspect.assert_called_once_with(["wifi1", "wifi0"], "wan", analyze=False, scan=False)
    monkeypatch.setattr(survey.nc, "_phy_for", {"wifi0": "phy1", "wifi1": "phy1"}.get)
    assert client.post(url, json=dict(ports=["wifi0"], wan="wifi1"), headers=auth_headers).status_code == 400
    assert inspect.call_count == 1


def test_survey_restricts_passive_scan_to_confirmed_lan(router, client, auth_headers, monkeypatch):
    from app.api import network
    monkeypatch.setattr(network, "_next_scan", 0)
    inspect = Mock(return_value={"radios": [], "dual": None})
    monkeypatch.setattr(survey, "inspect", inspect)
    url = "/api/network/wifi/survey"
    def request(*ports, analyze=True, scan=True):
        return client.post(url, headers=auth_headers, json=dict(ports=ports, analyze=analyze, scan=scan))
    assert client.post(url, json=dict(ports=["wifi0"])).status_code == 401
    assert request("wan").status_code == 400
    assert request("wifi0", "wifi0").status_code == 400
    assert request("wifi1").status_code == 409
    assert request("wifi0", analyze=False).status_code == 409
    inspect.assert_not_called()
    assert request("wifi0", analyze=False, scan=False).status_code == 200
    inspect.assert_called_once_with(["wifi0"], "wan", analyze=False, scan=False)
    assert request("wifi0").status_code == 200
    assert request("wifi0").status_code == 429
    assert request("wifi0", scan=False).status_code == 200


@pytest.mark.asyncio
async def test_opening_router_can_read_wifi_while_diagnostics_hold_network_lock(monkeypatch):
    import asyncio
    from app.core import ipv6
    from app.api import network
    lock = asyncio.Lock()
    monkeypatch.setattr(ipv6, "network_lock", lock)
    entered = asyncio.Event()
    async def scan():
        async with network._scan_guard(True):
            entered.set()
            assert lock.locked()
    async with lock:
        async with network._scan_guard(False):
            assert lock.locked()
        task = asyncio.create_task(scan())
        await asyncio.sleep(0)
        assert not entered.is_set()
    await task
    assert entered.is_set() and not lock.locked()


def test_inventory_does_not_start_a_scan_or_read_clients(monkeypatch):
    fake_radios(monkeypatch)
    monkeypatch.setattr(survey, "product", lambda _: "Example Wi-Fi")
    measure = Mock()
    monkeypatch.setattr(survey, "measure", measure)
    info = survey.inspect(["wifi0", "wifi1"], "wan")
    assert info["dual"] == ["wifi0", "wifi1"]
    assert info["radios"][0]["model"] == "Example Wi-Fi"
    assert "resources" not in info
    measure.assert_not_called()


def test_restore_wifi_immediately_when_second_radio_fails(router, client, auth_headers):
    patch, apply = router
    apply.side_effect = [router_mode.RouterModeError("second AP failed"), {"mode": "router"}]
    res = patch(wifi_band="dual", lan_extra_interfaces="wifi0,wifi1", wifi_channel_5=36)
    assert res.status_code == 400 and apply.await_count == 2, res.text
    current = client.get("/api/system/settings", headers=auth_headers).json()
    assert current["operating_mode"] == "router" and current["wifi_band"] == "2.4"
    assert current["lan_extra_interfaces"] == "wifi0"


@pytest.mark.parametrize("event", ["confirm", "boot", "timeout"])
def test_trial_confirm_boot_timeout(router, client, auth_headers, event):
    import asyncio
    from sqlmodel.ext.asyncio.session import AsyncSession
    from app.database import get_async_engine
    patch, apply = router
    assert patch(wifi_channel=11).status_code == 204
    assert client.get("/api/network/router-mode/pending", headers=auth_headers).json()["wifi"]
    if event == "confirm":
        client.post("/api/network/router-mode/confirm", headers=auth_headers)
    elif event == "boot":
        asyncio.run(wd.recover_on_boot())
    else:
        async def expire():
            async with AsyncSession(get_async_engine()) as s:
                await wd._set(s, wd.PENDING_KEY, "2000-01-01T00:00:00+00:00")
            await wd.check_once()
        asyncio.run(expire())
    current = client.get("/api/system/settings", headers=auth_headers).json()
    assert current["wifi_channel"] == (11 if event == "confirm" else 6)
    assert current["operating_mode"] == "router"
    assert not client.get("/api/network/router-mode/pending", headers=auth_headers).json()["pending"]
