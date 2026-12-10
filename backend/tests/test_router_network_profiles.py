import subprocess
from types import SimpleNamespace
from unittest import mock

import pytest
from sqlmodel import select

from app.core import network_config as nc, router_mode, router_watchdog, wan
from app.models import Settings


def _ok(text):
    return SimpleNamespace(returncode=0, stdout=text)


def test_offline_lan_uses_only_bound_manual_profiles(monkeypatch):
    monkeypatch.setattr(nc, "detect_manager", lambda: "networkmanager")
    entries = {
        "one": ("wan0", "yes", "manual", "198.51.100.12/24", "198.51.100.1"),
        "two": ("lan0", "yes", "manual", "192.0.2.1/24", ""),
    }

    def run(argv, **kwargs):
        if "UUID,TYPE" in argv:
            return _ok("\n".join(f"{key}:802-3-ethernet" for key in entries))
        fields = argv[3].split(",")
        return _ok("\n".join(k + ":" + v for k, v in zip(fields, entries[argv[-1]])))

    monkeypatch.setattr(nc, "host_run", run)
    assert str(nc.offline_lan_address(["lan0"])) == "192.0.2.1/24"
    assert nc.offline_lan_address(["wan0"]) is None
    assert nc.offline_lan_address(["lan1"]) is None
    entries["three"] = ("lan0", "yes", "manual", "203.0.113.1/24", "")
    assert nc.offline_lan_address(["lan0"]) is None
    del entries["three"]
    for fields in [("no", "manual", "192.0.2.1/24"), ("yes", "auto", "192.0.2.1/24"),
                   ("yes", "manual", ""), ("yes", "manual", "192.0.2.255/24")]:
        entries["two"] = ("lan0", *fields, "")
        assert nc.offline_lan_address(["lan0"]) is None


def test_dhcp_requires_the_right_lease_and_route(monkeypatch):
    monkeypatch.setattr(wan, "detect_manager", lambda: "networkmanager")
    monkeypatch.setattr(wan, "detect_mode", lambda *_: "dhcp")
    monkeypatch.setattr(wan, "read_default_route", lambda: ("wan0", "198.51.100.1"))
    monkeypatch.setattr(wan, "read_interface_address", lambda _: ("198.51.100.12", 24))
    monkeypatch.setattr(wan, "_nmcli", lambda *a, **k: _ok("ip_address = 198.51.100.12"))
    assert wan.dhcp_ready("wan0")
    assert not wan.dhcp_ready("wan1")
    monkeypatch.setattr(wan, "_nmcli", lambda *a, **k: _ok(""))
    assert not wan.dhcp_ready("wan0")
    monkeypatch.setattr(wan, "detect_mode", lambda *_: "static")
    assert not wan.dhcp_ready("wan0")


@pytest.mark.parametrize("ready", [True, False, None])
def test_explicit_dhcp_reconciles_a_stale_mode_only(client, auth_headers, session, monkeypatch, ready):
    for key, value in {"operating_mode": "router", "wan_interface": "wan0",
                       "wan_mode": "dhcp", "lan_interface": "lan0"}.items():
        session.add(Settings(key=key, value=value))
    session.commit()
    monkeypatch.setattr(wan, "detect_manager", lambda: "networkmanager")
    probe = mock.Mock(return_value=ready)
    if ready is None:
        probe.side_effect = subprocess.TimeoutExpired("nmcli", 5)
    monkeypatch.setattr(wan, "dhcp_ready", probe)
    apply = mock.AsyncMock(return_value={"mode": "router"})
    arm = mock.AsyncMock()
    monkeypatch.setattr(router_mode, "apply", apply)
    monkeypatch.setattr(router_watchdog, "arm", arm)
    result = client.patch("/api/system/settings", headers=auth_headers, json={"wan_mode": "dhcp"})
    if ready is None:
        assert result.status_code == 503
        assert session.exec(select(Settings).where(Settings.key == "wan_manage_dhcp")).first() is None
        apply.assert_not_awaited()
        arm.assert_not_awaited()
        return
    assert result.status_code == 204, result.text
    assert session.exec(select(Settings).where(Settings.key == "wan_manage_dhcp")).one().value == "true"
    assert apply.await_count == arm.await_count == int(not ready)
