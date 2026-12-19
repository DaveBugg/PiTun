"""LAN trial tests: real API, temp certificates, simulated NetworkManager, IP and host timer."""
import asyncio
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Interface
import json
import os
import stat
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlmodel import select

from app.core import dhcp, lan_change as lan, lan_host as host, network_config as nc, router_watchdog
from app.models import Settings

OLD = "192.168.50.1/24"
NEW = "192.168.42.1/24"
CONF = {"operating_mode": "router", "wan_interface": "wan0", "lan_interface": "lan0",
        "lan_extra_interfaces": "radio0", "wan_mode": "dhcp", "dhcp_enabled": "true",
        "dhcp_pool_start": "192.168.50.100", "dhcp_pool_end": "192.168.50.200"}


def source(*networks):
    return lan.Source(IPv4Interface(OLD), "br-lan", str(uuid.uuid4()), list(networks), ["192.0.2.5"])


@pytest.mark.parametrize("value", ["", "192.168.42.1", "192.168.42.0/24", "192.168.42.255/24",
                                   "203.0.113.1/24", "10.0.0.1/7", "192.168.42.1/31", "fe80::1/64", OLD])
def test_bad_addresses(value):
    with pytest.raises(lan.LanError):
        lan.plan(CONF, source(), value, [])


@pytest.mark.parametrize("kind,cidr", [("route", "192.168.42.0/23"), ("address", "192.168.42.129/25"),
                                      ("saved", "192.168.42.3/24"), ("route", "192.168.42.75/32")])
def test_conflicting_network(kind, cidr):
    with pytest.raises(lan.LanError, match="overlap"):
        lan.plan(CONF, source({"device": "vpn0", "source": kind, "cidr": cidr}), NEW, [])


def test_pool_preserved_or_recalculated_and_dhcp_disabled():
    plan = lan.plan(CONF, source(), NEW, [])
    assert (plan["pool_start"], plan["pool_end"]) == ("192.168.42.100", "192.168.42.200")
    assert "dhcp-option=3,192.168.42.1" in plan["conf"] and "dhcp-option=6,192.168.42.1" in plan["conf"]
    smaller = lan.plan(CONF, source(), "192.168.42.1/27", [])
    assert (smaller["pool_start"], smaller["pool_end"]) == ("192.168.42.16", "192.168.42.30")
    high = lan.plan(CONF, source(), "192.168.42.150/24", [])
    assert high["pool_end"] == "192.168.42.127"
    with pytest.raises(lan.LanError, match="small_network"):
        lan.plan(CONF, source(), "192.168.42.1/30", [])
    off = lan.plan({**CONF, "dhcp_enabled": "false"}, source(), "192.168.42.1/30", [])
    assert not off["conf"] and not off["dhcp"]
    off = lan.plan({**CONF, "dhcp_enabled": "false"}, source(), NEW, [])
    assert not off["conf"] and off["pool_end"] == "192.168.42.200"
    with pytest.raises(lan.LanError, match="reservation"):
        lan.plan(CONF, source(), NEW, [dhcp.StaticLease("02:00:00:00:00:01", "192.168.50.20")])
    with pytest.raises(lan.LanError, match="overlap"):
        lan.plan({**CONF, "wan_mode": "static", "wan_static_address": "192.168.42.2/24"}, source(), NEW, [])


def issue_certs(folder):
    folder.mkdir()
    now = datetime.now(timezone.utc)
    ca_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test CA")])
    ca_key = ec.generate_private_key(ec.SECP256R1())
    for is_ca in (True, False):
        name = "pitun-ca" if is_ca else "pitun"
        key = ca_key if is_ca else ec.generate_private_key(ec.SECP256R1())
        subject = ca_name if is_ca else x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Panel")])
        builder = (x509.CertificateBuilder().issuer_name(ca_name).subject_name(subject).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                   .not_valid_after(now + timedelta(days=60))
                   .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True))
        if not is_ca:
            builder = builder.add_extension(x509.SubjectAlternativeName([
                x509.DNSName("pitun.local"), x509.IPAddress(IPv4Address("192.0.2.5")),
                x509.IPAddress(IPv4Interface(OLD).ip)]), critical=False)
        (folder / (name + ".crt")).write_bytes(builder.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
        (folder / (name + ".key")).write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


@pytest.fixture
def box(client, session, auth_headers, tmp_path, monkeypatch):
    for k, v in CONF.items():
        session.add(Settings(key=k, value=v))
    session.commit()
    for key, path in dict(DIR=".lan-change", CERT="certs/pitun.crt", PENDING=".lan-change/pending.json",
                          SYS_NET="net", DNS="dnsmasq.conf").items():
        monkeypatch.setattr(host, key, tmp_path / path)
    (host.SYS_NET / "br-lan").mkdir(parents=True)
    issue_certs(host.CERT.parent)
    host.DNS.write_bytes(b"old dhcp")
    fake = SimpleNamespace(ips={OLD}, profile=OLD, commands=[], fail=None, old_cert=host.CERT.read_bytes(),
                           client=client, headers=auth_headers)
    fake.profiles = [{"connection.interface-name": "lan0", "connection.autoconnect": "yes", "ipv4.gateway": "",
                      "ipv4.method": "manual", "ipv4.addresses": OLD, "uuid": str(uuid.uuid4())}]
    fake.nets = [{"source": "address", "device": "br-lan", "cidr": OLD},
                 {"source": "route", "device": "br-lan", "cidr": "192.168.50.0/24"},
                 {"source": "saved", "device": "lan0", "cidr": OLD},
                 {"source": "address", "device": "wan0", "cidr": "192.0.2.5/24"}]
    monkeypatch.setattr(nc, "read_default_route", lambda: ("wan0", "192.0.2.1"))
    monkeypatch.setattr(nc, "list_interfaces", lambda: [
        {"name": "wan0"}, {"name": "lan0", "master": "br-lan"}, {"name": "radio0", "master": "br-lan"}])
    monkeypatch.setattr(nc, "ethernet_profiles", lambda: fake.profiles)
    monkeypatch.setattr(nc, "host_path_exists", lambda _: True)
    fake.neighbors = []
    monkeypatch.setattr(lan.network_setup, "_ip_rows", lambda *args: fake.neighbors)
    monkeypatch.setattr(lan.network_setup, "setup_inventory", lambda: {"networks": fake.nets, "panel_ips": ["192.0.2.5"]})
    monkeypatch.setattr(dhcp, "status", AsyncMock(return_value={"running": True}))
    monkeypatch.setattr(lan, "_host", host.dispatch)
    monkeypatch.setattr(host, "time", SimpleNamespace(monotonic=lan.time.monotonic, sleep=lambda _: None))

    def run(*args, **kwargs):
        fake.commands.append(args)
        if args[:2] == fake.fail:
            fake.fail = None
            raise RuntimeError("simulated failure")
        if args[0] == "ip":
            assert args[-1] == "br-lan"
            if args[1] == "-j":
                return json.dumps([{"addr_info": [{"local": str(IPv4Interface(ip).ip), "scope": "global",
                                                  "prefixlen": IPv4Interface(ip).network.prefixlen} for ip in fake.ips]}])
            if args[3] == "del":
                fake.ips.remove(args[4])
            else:
                fake.ips.add(args[4])
        elif args[0] == "nmcli":
            if args[1] == "-g":
                return fake.profile
            assert args[4] == fake.profiles[0]["uuid"]
            fake.profile = args[-1]
        elif args[:2] == ("docker", "inspect"):
            return "running"
        elif args[0] == "systemd-run":
            assert "--on-active=180s" in args
        else:
            assert args[:2] in (("docker", "restart"), ("docker", "exec"))
        return ""

    monkeypatch.setattr(host, "run", run)
    fake.post = lambda route, **body: client.post("/api/network/lan/" + route, headers=auth_headers, json=body)
    fake.preview = lambda: fake.post("preview", address=NEW).json()["revision"]
    fake.start = lambda: fake.post("apply", address=NEW, revision=fake.preview())
    return fake


def test_preview_only_and_stale_wan(box):
    assert box.client.get("/api/network/lan").status_code in (401, 403)
    assert box.client.get("/api/network/lan", headers=box.headers).json()["address"] == OLD
    revision = box.preview()
    assert box.post("apply", address=NEW).status_code == 422
    box.nets[-1]["cidr"] = "192.0.2.10/24"
    assert box.post("apply", address=NEW, revision=revision).json()["detail"]["code"] == "stale"
    box.nets[-1]["cidr"] = "192.168.42.8/23"
    assert box.post("apply", address=NEW, revision=revision).json()["detail"]["code"] == "overlap"
    assert not box.commands and not host.PENDING.exists() and host.CERT.read_bytes() == box.old_cert
    box.profiles *= 2
    assert box.post("preview", address=NEW).json()["detail"]["code"] == "profile"


def test_new_neighbor_blocks_an_already_reviewed_address(box):
    revision = box.preview()
    box.neighbors.append({"dst": "192.168.42.1", "lladdr": "02:00:00:00:00:05"})
    assert box.post("apply", address=NEW, revision=revision).json()["detail"]["code"] == "occupied"
    assert box.post("preview", address=NEW).json()["detail"]["code"] == "occupied"
    assert not box.commands and not host.PENDING.exists()


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX file modes")
def test_trial_and_rollback_keep_files_private(box):
    trial = box.start().json()
    for path in (host.CERT, host.DNS, host.PENDING):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert box.post("rollback", trial_id=trial["id"]).status_code == 204
    for path in (host.CERT, host.DNS):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_apply_confirm_preserves_ca_wan_and_wifi(box, session):
    ca = (host.CERT.parent / "pitun-ca.crt").read_bytes()
    key = host.CERT.with_suffix(".key").read_bytes()
    trial = box.start().json()
    assert trial["waiting"] and 170 < trial["seconds_left"] <= 180
    assert box.profile == OLD and box.ips == {NEW}
    assert box.commands.index(next(c for c in box.commands if c[0] == "systemd-run")) < next(
        i for i, c in enumerate(box.commands) if c[:4] == ("ip", "-4", "addr", "del"))
    leaf = x509.load_pem_x509_certificate(host.CERT.read_bytes())
    leaf.verify_directly_issued_by(x509.load_pem_x509_certificate(ca))
    assert host.CERT.with_suffix(".key").read_bytes() == key
    assert (host.CERT.parent / "pitun-ca.crt").read_bytes() == ca
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "pitun.local" in san.get_values_for_type(x509.DNSName)
    assert set(san.get_values_for_type(x509.IPAddress)) == {IPv4Interface(NEW).ip, IPv4Address("192.0.2.5")}
    assert box.post("confirm", trial_id="0" * 32).status_code == 409
    assert box.client.get("/api/network/router-mode/pending", headers=box.headers).json()["lan"]["id"] == trial["id"]
    assert box.client.patch("/api/system/settings", headers=box.headers, json={"dhcp_enabled": False}).status_code == 409
    assert box.post("preview", address=NEW).status_code == 409
    assert box.post("confirm", trial_id=trial["id"]).status_code == 204
    host.dispatch("timeout", trial["id"])
    assert not host.PENDING.exists() and box.ips == {NEW} and box.profile == NEW
    session.expire_all()
    saved = {r.key: r.value for r in session.exec(select(Settings)).all()}
    assert saved["lan_cidr"] == "192.168.42.0/24" and saved["gateway_ip"] == "192.168.42.1"
    assert saved["dhcp_pool_end"] == "192.168.42.200" and saved["wan_interface"] == "wan0"


@pytest.mark.parametrize("action", ["rollback", "timeout", "restart", "expired", "commit_failure"])
def test_restore_does_not_leave_router_mode(box, session, action):
    before = {s.key: s.value for s in session.exec(select(Settings)).all()}
    trial = box.start().json()
    token = trial["id"]
    if action == "timeout":
        host.dispatch("timeout", "0" * 32)
        assert host.PENDING.exists()
        host.dispatch("timeout", token)
    elif action == "restart":
        asyncio.run(router_watchdog.recover_on_boot())
    elif action == "expired":
        state = host.read()
        state["expires"] = 0
        host.save(state, "waiting")
        assert box.post("confirm", trial_id=token).status_code == 409
    elif action == "commit_failure":
        box.fail = ("nmcli", "connection")
        assert box.post("confirm", trial_id=token).status_code == 503
    else:
        assert box.post("rollback", trial_id=token).status_code == 204
    assert box.profile == OLD and box.ips == {OLD} and not host.PENDING.exists()
    assert host.CERT.read_bytes() == box.old_cert and host.DNS.read_bytes() == b"old dhcp"
    session.expire_all()
    assert {s.key: s.value for s in session.exec(select(Settings)).all()} == before


@pytest.mark.parametrize("failure", [("systemd-run", "--quiet"), ("docker", "exec"), ("docker", "restart")])
def test_partial_apply_restores_previous_network(box, failure):
    box.fail = failure
    assert box.start().status_code == 503
    assert box.ips == {OLD} and not host.PENDING.exists() and box.profile == OLD
    assert host.CERT.read_bytes() == box.old_cert and host.DNS.read_bytes() == b"old dhcp"


def test_interrupted_confirmation_recovers_original_profile(box):
    trial = box.start().json()
    host.dispatch("commit", trial["id"])
    assert box.profile == NEW
    asyncio.run(router_watchdog.recover_on_boot())
    assert box.profile == OLD and box.ips == {OLD} and not host.PENDING.exists()


def test_commit_marker_finishes_confirm_after_interruption(box, monkeypatch):
    trial = box.start().json()

    def interrupt_finish(action, token):
        if action != "finish":
            host.dispatch(action, token)

    monkeypatch.setattr(lan, "_host", interrupt_finish)
    assert box.post("confirm", trial_id=trial["id"]).status_code == 204
    assert host.PENDING.exists()
    monkeypatch.setattr(lan, "_host", host.dispatch)
    asyncio.run(router_watchdog.recover_on_boot())
    assert box.profile == NEW and box.ips == {NEW} and not host.PENDING.exists()


def test_bad_leaf_key_is_refused_before_any_host_changes(box):
    host.CERT.with_suffix(".key").write_bytes(b"invalid")
    assert box.start().json()["detail"]["code"] == "certificate"
    assert not box.commands and host.CERT.read_bytes() == box.old_cert


def test_python_entry_point_is_limited_to_the_trial_helper():
    argv = ["python3", "-I", "/etc/pitun/.lan-change/host.py", "apply", "a" * 32]
    nc._validate_argv(argv)
    for bad in (["python3", "-c", "print(1)"], [*argv[:-1], "invalid"], [*argv[:3], "timeout", argv[-1]]):
        with pytest.raises(ValueError):
            nc._validate_argv(bad)
