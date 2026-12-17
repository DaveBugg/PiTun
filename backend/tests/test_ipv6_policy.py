import asyncio
from ipaddress import IPv6Address
import struct
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core import ipv6, ipv6_probe as probe


UID = "12345678-0000-0000-0000-123456789abc"
ON = {"disable_ipv6": "true", "interface": "eth0"}


@pytest.fixture
def host(tmp_path, monkeypatch):
    conf = tmp_path / "conf"
    for name in ("default", "all", "eth0", "lo", "br-lan"):
        (conf / name).mkdir(parents=True)
        (conf / name / "disable_ipv6").write_text("0" if name == "eth0" else "1")
    monkeypatch.setattr(ipv6, "CONF", conf)
    monkeypatch.setattr(ipv6, "JOURNAL", tmp_path / "ipv6-profiles")
    monkeypatch.setattr(ipv6, "_profile_errors", [])
    monkeypatch.setattr(ipv6, "_nm", Mock(side_effect=FileNotFoundError))
    monkeypatch.setattr(probe, "_recent", {})
    return conf


def test_repair_even_when_all_and_default_say_disabled(host, monkeypatch):
    assert ipv6.effective(ipv6.flags()) is False
    assert ipv6.apply(ON)
    assert ipv6.effective(ipv6.flags()) is True
    (host / "eth0" / "disable_ipv6").write_text("0")
    assert ipv6.apply(ON, drift_only=True)
    assert (host / "eth0" / "disable_ipv6").read_text() == "1"
    nm = Mock()
    monkeypatch.setattr(ipv6, "_nm", nm)
    assert ipv6.apply(ON, drift_only=True)
    nm.assert_not_called()


def test_unknown_is_not_success(host, monkeypatch):
    monkeypatch.setattr(ipv6, "CONF", host / "missing")
    assert ipv6.effective(ipv6.flags()) is None
    assert not ipv6.apply(ON)
    assert ipv6.effective({"all": "1", "default": "1"}) is None


def test_toggle_restores_only_owned_nm_profile_without_bouncing_ipv4(host, monkeypatch):
    current = {"method": "dhcp"}
    commands = []

    def nm(*args):
        commands.append(args)
        if args[1] == "UUID,DEVICE,TYPE":
            return f"{UID}:eth0:802-3-ethernet\n{'0' + UID[1:]}:docker0:bridge"
        if args[1].startswith("ipv6.method"):
            assert args[-1] == UID
            return current["method"]
        if args[1] == "GENERAL.CON-UUID":
            return UID
        if args[:2] == ("connection", "modify"):
            assert args[3] == UID and args[4] == "ipv6.method"
            assert ipv6._read_originals()[UID] == "dhcp"
            current["method"] = args[-1]
        else:
            assert args[:4] == ("device", "modify", "eth0", "ipv6.method")

    monkeypatch.setattr(ipv6, "_nm", nm)
    assert ipv6.apply(ON)
    assert current["method"] == "disabled"
    assert ipv6.apply(ON)  # Restart must not replace the original method.
    assert ipv6.apply({**ON, "disable_ipv6": "false"}, explicit=True)
    assert current["method"] == "dhcp"
    assert not ipv6.JOURNAL.exists()
    assert ipv6.flags()["eth0"] == "0"
    assert ipv6.flags()["br-lan"] == "1"
    assert not any("up" in cmd or "down" in cmd for cmd in commands)


@pytest.mark.parametrize("configured", ["manual", "auto\n2001:db8::1/64", "auto\n\n\nfd00::1"])
def test_explicit_config_not_destroyed(host, monkeypatch, configured):
    nm = Mock(side_effect=[f"{UID}:eth0:802-3-ethernet", configured])
    monkeypatch.setattr(ipv6, "_nm", nm)
    assert not ipv6.apply(ON)
    assert ipv6.profile_errors() == ["eth0"]
    assert ipv6.effective(ipv6.flags())
    assert nm.call_count == 2 and not ipv6.JOURNAL.exists()


def test_nm_failure_does_not_skip_sysctl(host, monkeypatch):
    monkeypatch.setattr(ipv6, "_nm", Mock(side_effect=subprocess.TimeoutExpired("nmcli", 3)))
    assert not ipv6.apply(ON)
    assert ipv6.profile_errors() and ipv6.effective(ipv6.flags())


def test_no_implicit_enable_on_boot(host):
    before = ipv6.flags()
    assert ipv6.apply({"disable_ipv6": "false"})
    assert ipv6.flags() == before


def test_watch_reads_real_database_and_repairs_only_when_requested(host, engine, session, monkeypatch):
    from app.models import Settings

    monkeypatch.setattr("app.database.get_async_engine", lambda: engine[1])

    def tick():
        sleep = AsyncMock(side_effect=[None, asyncio.CancelledError()])
        monkeypatch.setattr(ipv6, "asyncio", SimpleNamespace(sleep=sleep, to_thread=asyncio.to_thread))
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(ipv6.watch())
        sleep.assert_awaited_with(15)

    session.add(Settings(key="interface", value="eth0"))
    session.commit()
    tick()
    assert ipv6.flags()["eth0"] == "0"
    session.add(Settings(key="disable_ipv6", value="true"))
    session.commit()
    tick()
    assert ipv6.flags()["eth0"] == "1"


def test_restore_never_overwrites_an_admin_edit(host, monkeypatch):
    ipv6._save({UID: "auto"})
    nm = Mock(side_effect=[f"{UID}:eth0:802-3-ethernet", "manual\n2001:db8::1/64"])
    monkeypatch.setattr(ipv6, "_nm", nm)
    assert ipv6.apply({**ON, "disable_ipv6": "false"}, explicit=True)
    assert nm.call_count == 2 and not ipv6.JOURNAL.exists()


def test_public_address_and_route_are_distinct_from_dns_on_clients(host, monkeypatch):
    monkeypatch.setattr(probe, "_ip", Mock(side_effect=[
        [{"dev": "eth0"}, {"dev": "other", "flags": ["linkdown"]}],
        [{"ifname": "eth0", "addr_info": [{"local": "2001:db8::5"}]}],
    ]))
    monkeypatch.setattr(probe, "_listen", Mock(return_value=[]))
    info = probe.inspect(ON)
    assert info["public_links"] == info["default_routes"] == ["eth0"]
    assert info["lan"]["status"] == "quiet"


def test_unmanaged_disabled_profile_stays_disabled_on_opt_out(host, monkeypatch):
    (host / "eth0" / "disable_ipv6").write_text("1")
    nm = Mock(side_effect=[f"{UID}:eth0:802-3-ethernet", "disabled"])
    monkeypatch.setattr(ipv6, "_nm", nm)
    assert ipv6.apply({**ON, "disable_ipv6": "false"}, explicit=True)
    assert ipv6.flags()["eth0"] == "1" and ipv6.flags()["default"] == "0"
    assert nm.call_count == 2


def ra(options=b"", lifetime=0, flags=0, src="fe80::1"):
    source = IPv6Address(src).packed
    data = struct.pack("!BBHBBHII", 134, 0, 0, 64, flags, lifetime, 0, 0) + options
    header = struct.pack("!IHBB16s16s", 6 << 28, len(data), 58, 255, source, probe._ALL_NODES)
    check = probe._checksum(source, probe._ALL_NODES, data)
    return header + data[:2] + struct.pack("!H", check) + data[4:]


def dns(lifetime):
    return struct.pack("!BBHI16s", 25, 3, 0, lifetime, IPv6Address("fd00::1").packed)


def test_lan_dns_can_bypass_without_default_router_or_external_ipv6():
    result = probe.parse_advertisement(ra(dns(120)))
    assert result == {"source": "fe80::1", "gateway": False, "dhcpv6": False,
                      "prefixes": [], "dns": ["fd00::1"]}
    expired = probe.parse_advertisement(ra(dns(0)))
    assert expired and expired["dns"] == []


def test_lan_route_prefix_and_dhcp_signals():
    prefix = struct.pack("!BBBBIII16s", 3, 4, 64, 0x40, 100, 50, 0, IPv6Address("2001:db8::").packed)
    info = probe.parse_advertisement(ra(prefix, 600, 0x80))
    assert info and info["gateway"] and info["dhcpv6"] and info["prefixes"] == ["2001:db8::/64"]


def test_invalid_or_offlink_packets_rejected():
    good = ra(dns(1))
    for bad in (b"", good[:-1], good[:-1] + b"\x02", good[:7] + b"\x40" + good[8:],
                ra(bytes(8)), ra(b"\x19\x05" + bytes(6)), ra(src="2001:db8::1")):
        assert probe.parse_advertisement(bad) is None
    rs = probe._solicitation()
    assert rs[40] == 133 and rs[7] == 255 and not any(rs[8:24])
    assert probe._checksum(rs[8:24], rs[24:40], rs[40:]) == 0


def test_probe_is_lan_scoped_throttled_and_distinguishes_ula(host, monkeypatch):
    monkeypatch.setattr(probe, "read_interface_address", lambda _: ("10.0.0.2", 24))
    listener = Mock(return_value=[probe.parse_advertisement(ra(dns(120)))])
    monkeypatch.setattr(probe, "_listen", listener)
    monkeypatch.setattr(probe, "_ip", lambda *args: [
        {"ifname": "eth0", "addr_info": [{"local": "fd00::1"}, {"local": "fe80::1"}]}
    ] if args[0] == "addr" else [{"dev": "eth0", "type": "unreachable"}])
    settings = {**ON, "operating_mode": "router", "wan_interface": "eth0", "lan_interface": "eth1"}
    first = probe.inspect(settings)
    assert first["lan"]["status"] == "observed"
    assert first["default_routes"] == first["public_links"] == []
    assert first["requested"] and not first["disabled"]
    assert probe.inspect(settings) == first
    listener.assert_called_once_with("br-lan")
    assert first["private_uplink"] == "eth0"
    assert probe.inspect_uplink(settings)["interface"] == "eth0"
    assert listener.call_count == 2
    assert probe.inspect(settings) == first
    assert listener.call_count == 2


def test_uplink_never_targets_public_interface_or_user_input(host, monkeypatch):
    listener = Mock()
    monkeypatch.setattr(probe, "_listen", listener)
    monkeypatch.setattr(probe, "read_interface_address", lambda _: ("192.0.2.1", 24))
    for mode in ("gateway", "router"):
        assert probe.inspect_uplink({**ON, "operating_mode": mode, "wan_interface": "eth0"})["status"] == "unavailable"
    listener.assert_not_called()


def test_no_reply_is_distinct_from_probe_failure(host, monkeypatch):
    monkeypatch.setattr(probe, "_listen", Mock(side_effect=[[], PermissionError()]))
    assert probe._lan("br-lan")["status"] == "quiet"
    assert probe._lan("eth0")["status"] == "unavailable"
    assert probe._lan("../bad")["status"] == "unavailable"


def test_api_user_intent_vs_kernel_and_protected_diagnostics(host, client, auth_headers, monkeypatch):
    inspect = Mock(side_effect=probe.inspect)
    monkeypatch.setattr(probe, "inspect", inspect)
    monkeypatch.setattr(probe, "_listen", Mock(return_value=[]))
    monkeypatch.setattr(probe, "_ip", Mock(side_effect=FileNotFoundError))
    url = "/api/diagnostics/ipv6"
    assert client.get(url).status_code in (401, 403)
    assert client.get(url + "/uplink").status_code in (401, 403)
    inspect.assert_not_called()
    patch = client.patch("/api/system/settings", headers=auth_headers, json={"disable_ipv6": True})
    assert patch.status_code == 204, patch.text
    (host / "eth0" / "disable_ipv6").write_text("0")
    assert client.get("/api/system/settings", headers=auth_headers).json()["disable_ipv6"] is True
    info = client.get(url, headers=auth_headers).json()
    assert info["requested"] and not info["disabled"] and info["enabled_links"] == ["eth0"]
    assert info["default_routes"] is None
    monkeypatch.setattr(ipv6, "CONF", host / "missing")
    assert client.patch("/api/system/settings", headers=auth_headers,
                        json={"disable_ipv6": True}).status_code == 503
