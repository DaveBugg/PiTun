"""Host-only recovery is exercised without touching the workstation's services."""
from concurrent.futures import Future
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import Mock

import pytest

BASE = Path(__file__).resolve().parents[2] / "scripts/rescue"
if not BASE.is_dir():
    pytest.skip("Host scripts not shipped", allow_module_level=True)


def module(name):
    spec = importlib.util.spec_from_file_location(name, BASE / (name + ".py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


host = module("host")
web = module("web")


@pytest.mark.skipif(os.getenv("PITUN_NETNS_TEST") != "1", reason="requires root and Linux network namespaces")
def test_gateway_rescue_and_dns_on_a_shared_lan():
    from app.core import leak_guard

    policy = leak_guard.Policy(enabled=True, block_dot=True, block_doh=False)
    scripts = {
        "normal": leak_guard.render(policy, "client0"),
        "rescue": host.fallback_script([("client0", "192.0.2.1", "192.0.2.0/24")]),
    }
    output = subprocess.check_output(
        ["unshare", "-n", sys.executable, str(Path(__file__).with_name("netns_leak_guard.py"))],
        input=json.dumps(scripts), text=True, timeout=40)
    rules = json.loads(output)["nftables"]
    assert leak_guard._matches(rules, policy, "client0")
    assert leak_guard._counts(rules)["dns_miss"] == 1


def link(name, address):
    return {"ifname": name, "addr_info": [
        {"family": "inet", "scope": "global", "local": address, "prefixlen": 24}
    ]}


def test_home_mode_is_pinned_to_the_lan_and_real_peer(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "STATE", tmp_path)
    monkeypatch.setattr(host, "trusted_file", lambda path: path.is_file())
    (tmp_path / "interfaces.json").write_text(json.dumps({
        "operating_mode": "router", "lan_interface": "eth1", "wan_interface": "eth0"}))
    addresses = [("br-lan", "10.5.0.1", "10.5.0.0/24"), ("eth0", "10.6.0.1", "10.6.0.0/24")]
    assert host.home_settings(b"home", addresses)["selected"] is None
    assert "error" in host.home_settings(b"home-on:10.6.0.1", addresses)
    assert host.home_settings(b"home-on:10.5.0.1", addresses)["selected"] == "10.5.0.1"
    monkeypatch.setattr(host.socket, "SO_BINDTODEVICE", 25, raising=False)
    peer = Mock(family=host.socket.AF_INET, type=host.socket.SOCK_STREAM)
    peer.getsockname.return_value = ("10.5.0.1", 911)
    peer.getsockopt.return_value = b"br-lan\0"
    peer.getpeername.return_value = ("10.5.0.33", 1234)
    assert host.home_peer(peer, addresses)
    assert not host.home_peer(peer, [("br-lan", "10.5.0.1", "10.5.0.0/16")])
    peer.getpeername.return_value = ("10.6.0.33", 1234)
    assert not host.home_peer(peer, addresses)
    peer.getpeername.return_value = ("10.5.0.33", 1234)
    peer.getsockopt.return_value = b"wg0\0"
    assert not host.home_peer(peer, addresses)
    assert not host.home_settings(b"home-off", addresses)["configured"]


@pytest.mark.skipif(not hasattr(host.socket, "send_fds") or not hasattr(host.socket, "SO_BINDTODEVICE"),
                    reason="Linux SCM_RIGHTS and SO_BINDTODEVICE required")
def test_home_fd_distinguishes_direct_and_group_connections(monkeypatch):
    import socket
    addresses = [("lo", "127.0.0.1", "127.0.0.0/8")]
    monkeypatch.setattr(host, "home_lans", lambda a: a)
    monkeypatch.setattr(host, "home_choice", lambda a: a[0])
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with a, b, socket.socket() as listener:
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"lo\0")
        except PermissionError:
            pytest.skip("Binding to the loopback interface requires privileges on this kernel")
        listener.bind(("127.0.0.1", 0))
        monkeypatch.setattr(host, "PORT", listener.getsockname()[1])
        listener.listen(1)
        with socket.create_connection(listener.getsockname()), listener.accept()[0] as peer:
            socket.send_fds(a, [b"status"], [peer.fileno()])
            assert host.receive_control(b, addresses) == (b"status", True)
            a.send(b"status")
            assert host.receive_control(b, addresses) == (b"status", False)


def test_home_never_restores_data_or_restarts_a_healthy_panel():
    pool = Mock()
    pool.submit.return_value = Future()
    control = host.Control(b'k' * 32, pool)
    state = {"ready": False, "backend": False, "snapshot": "pre.db"}
    repair = b'{"action":"repair","key":"","home":true}'
    assert control.handle(repair, state)["error"] == "denied"
    assert control.handle(repair, {"ready": True}, home=True)["error"] == "denied"
    assert control.handle(b"status", state, home=True)["home_repair"]
    assert control.handle(repair, state, home=True)["busy"]
    pool.submit.return_value.set_result("failed")
    assert control.handle(repair, state, home=True)["error"] == "cooldown"
    db = b'{"action":"database","key":"","snapshot":"pre.db","confirm":"RESTORE"}'
    assert control.handle(db, state, home=True)["error"] == "denied"
    pool.submit.assert_called_once_with(host.execute, "repair", "pre.db")


def test_router_untrusted_addresses_and_wan_are_excluded():
    settings = {"operating_mode": "router", "interface": "wan0", "lan_interface": "lan0",
                "wan_admin_access": "true"}
    interfaces = [link("wan0", "10.0.0.2"), link("lan0", "192.0.2.1"),
                  link("br-lan", "10.8.0.1"), link("docker0", "172.16.0.1")]
    result = host.trusted(settings, interfaces)
    assert result == [("br-lan", "10.8.0.1", "10.8.0.0/24")]
    script = host.fallback_script(result)
    assert 'iifname "br-lan" ip saddr 10.8.0.0/24 ip daddr 10.8.0.1' in script
    assert "priority -105" in script and "timeout 20s" in script
    assert "tcp dport { 80, 443 } redirect to :911" in script
    assert "wan0" not in script and "flush ruleset" not in script


def test_gateway_selection():
    links = [link("eth0", "10.40.1.1"), link("eth1", "10.60.1.1")]
    assert host.trusted({"operating_mode": "gateway", "interface": "eth1"}, links) == [
        ("eth1", "10.60.1.1", "10.60.1.0/24")]


def test_uplink_requires_exact_private_opt_in_and_admin_access(tmp_path, monkeypatch):
    settings = {"operating_mode": "router", "wan_interface": "wan0", "lan_interface": "lan0"}
    interfaces = [link("wan0", "10.60.1.1"), link("wan0", "10.60.1.2")]
    monkeypatch.setattr(host, "STATE", tmp_path)
    monkeypatch.setattr(host, "trusted_file", lambda path: True)
    opt_in = tmp_path / "home-network"
    for bad in ["0.0.0.0/0", "203.0.113.1/24", "bad"]:
        opt_in.write_text(bad)
        assert host.upstream_address() is None
    opt_in.write_text("10.60.1.1/24")
    assert host.trusted(settings, interfaces, host.upstream_address()) == []
    settings["wan_admin_access"] = "true"
    assert host.trusted(settings, interfaces) == []
    addresses = host.trusted(settings, interfaces, host.upstream_address())
    assert addresses == [("wan0", "10.60.1.1", "10.60.1.0/24")]
    fake = Mock(return_value="chain input")
    monkeypatch.setattr(host, "cmd", fake)
    host.refresh_home_access(addresses)
    rules = fake.call_args.kwargs["data"]
    assert 'iifname "wan0" ip saddr 10.60.1.0/24 ip daddr @rescue_home tcp dport 911' in rules
    assert "timeout 30s" in rules and "forward" not in rules
    assert "dport 53" not in rules

    dns = tmp_path / "home-dns"
    dns.write_text("10.60.1.1/16")
    host.refresh_home_access(addresses)
    assert "dport 53" not in fake.call_args.kwargs["data"]
    dns.write_text("10.60.1.1/24")
    host.refresh_home_access(addresses)
    rules = fake.call_args.kwargs["data"]
    assert 'iifname "wan0" ip saddr 10.60.1.0/24 ip daddr @home_dns_' in rules
    assert "meta l4proto { tcp, udp } th dport 53" in rules
    assert "timeout 30s" in rules and "10.60.1.1" in rules and "forward" not in rules
    fake.return_value = rules
    host.refresh_home_access(addresses)
    assert "insert rule" not in fake.call_args.kwargs["data"]
    assert "add element" in fake.call_args.kwargs["data"]
    monkeypatch.setattr(host, "trusted_file", lambda path: path != dns)
    host.refresh_home_access(addresses)
    assert "home_dns_" not in fake.call_args.kwargs["data"]


def test_host_ipc_never_gives_key_to_unprivileged_web(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(host.socket, "SO_PEERCRED", 17, raising=False)
    conn.getsockopt.return_value = host.struct.pack("3i", 1, 1000, 1000)
    addresses = [("lan0", "10.42.0.1", "10.42.0.0/24")]
    host.export_to_panel(conn, addresses, b"secret")
    conn.send.assert_not_called()
    conn.getsockopt.return_value = host.struct.pack("3i", 1, 0, 0)
    conn.recv.return_value = b"addresses"
    host.export_to_panel(conn, addresses, b"secret")
    assert json.loads(conn.send.call_args.args[0]) == {"addresses": ["10.42.0.1"]}
    conn.recv.return_value = b"key"
    host.export_to_panel(conn, addresses, b"secret")
    assert json.loads(conn.send.call_args.args[0])["key"] == "secret"


def test_router_uses_explicit_wan_and_only_keeps_lan():
    settings = {"operating_mode": "router", "interface": "lan0",
                "lan_interface": "lan0", "wan_interface": "wan0"}
    links = [link("lan0", "10.40.1.1"), link("wan0", "10.60.1.1")]
    assert host.trusted(settings, links) == [("lan0", "10.40.1.1", "10.40.1.0/24")]
    settings["wan_interface"] = "lan0"
    assert host.trusted(settings, links) == []


def test_short_network_glitches_do_not_move_the_panel():
    f = host.Failover()
    assert [f.observe(x) for x in [True, False, True, False, False, True, False, True, True]] == [
        False, False, False, False, True, True, True, True, False]


@pytest.mark.parametrize(("authority", "suffix"), [
    ("10.8.0.1:911", "/"), ("10.8.0.1", "/?auto=http"), ("foreign.invalid", "/?auto=http"),
])
def test_redirect_only_uses_local_ip_and_direct_access_stays_on_recovery(authority, suffix):
    request = Mock(path="/login", headers={"Host": authority})
    request.authority.return_value = "10.8.0.1:911"
    request.canonical.return_value = False
    web.Handler.do_GET(request)
    request.send.assert_called_once_with(302, location="https://10.8.0.1:911" + suffix)


def test_outage_does_not_redirect_api_to_html():
    request = Mock(path="/api/system/status")
    request.canonical.return_value = False
    web.Handler.do_GET(request)
    request.send.assert_called_once_with(503)


def test_link_timeout_retries_without_renewing_or_widening_access(monkeypatch):
    clock = Mock(return_value=100)
    monkeypatch.setattr(host.time, "monotonic", clock)
    executor = Mock()
    lease = host.NetworkLease(executor)
    pending = Future()
    executor.submit.return_value = pending
    assert lease.poll() == ([], False)
    bindings = [("lan0", "192.0.2.1", "192.0.2.0/24")]
    pending.set_result(bindings)
    assert lease.poll() == (bindings, True)
    clock.return_value = 110
    expired = Future()
    expired.set_exception(subprocess.TimeoutExpired("ip", 2))
    executor.submit.return_value = expired
    assert lease.poll() == (bindings, False)
    clock.return_value = 113
    pending = Future()
    executor.submit.return_value = pending
    assert lease.poll() == (bindings, False)
    clock.return_value = 120
    assert lease.poll() == ([], False)
    assert executor.submit.call_count == 3
    clock.return_value = 150
    pending.set_result(bindings)
    assert lease.poll() == ([], False)  # late success cannot reopen 911
    executor.submit.return_value = Future()
    executor.submit.return_value.set_result(bindings)
    assert lease.poll() == (bindings, True)
    clock.return_value = 160
    executor.submit.return_value = Future()
    executor.submit.return_value.set_result([])
    assert lease.poll() == ([], True)  # confirmed removal takes effect immediately


@pytest.mark.parametrize("error", [OSError(), subprocess.TimeoutExpired("nft", 1)])
def test_withdraw_does_not_crash_when_firewall_is_unavailable(monkeypatch, error):
    monkeypatch.setattr(host.subprocess, "run", Mock(side_effect=error))
    host.withdraw()


def test_corrupt_database_only_uses_previously_known_management_network(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "STATE", tmp_path)
    monkeypatch.setattr(host, "read_settings", Mock(side_effect=sqlite3.DatabaseError))
    monkeypatch.setattr(host, "cmd", lambda *args, **kwargs: json.dumps([
        link("lan0", "10.40.1.1"), link("wan0", "10.60.1.1")]))
    assert host.network() == []
    (tmp_path / "interfaces.json").write_text(json.dumps({
        "operating_mode": "router", "wan_interface": "wan0", "lan_interface": "lan0"}))
    assert host.network() == [("lan0", "10.40.1.1", "10.40.1.0/24")]


def test_management_not_proxy_decides_failover(monkeypatch):
    probe = Mock(return_value=True)
    monkeypatch.setattr(host, "probe", probe)
    monkeypatch.setattr(host, "cmd", lambda *a, **k: "active")
    assert host.health()["ready"]
    assert {call.args[1] for call in probe.call_args_list} == {"/health/ready", "/"}


def test_only_controlled_commands_with_correct_key(monkeypatch):
    pool = Mock()
    pool.submit.return_value = Future()
    control = host.Control(b"a" * 32, pool)
    state = {"backend": False, "snapshot": "pre.db"}
    def send(action, **kw):
        return control.handle(json.dumps({"action": action, "key": "a" * 32, **kw}).encode(), state)
    assert send("reboot") == {"error": "bad"}
    assert send("repair", key="wrong") == {"error": "denied"}
    assert send("database", snapshot="pre.db", confirm="RESTORE") == {"error": "bad"}
    pool.submit.assert_not_called()
    assert send("repair") == {"busy": True}
    assert send("repair") == {"error": "busy"}
    pool.submit.return_value.set_result("failed")
    assert send("database", snapshot="other.db", confirm="RESTORE") == {"error": "bad"}
    assert send("database", snapshot="pre.db") == {"error": "bad"}
    assert send("database", snapshot="pre.db", confirm="RESTORE") == {"busy": True}
    pool.submit.assert_called_with(host.execute, "database", "pre.db")


def test_throttle_and_invalid_packets():
    control = host.Control(b"secret", Mock())
    for raw in [b"{}", b"null", b"[]", b"{bad", b'{"action":["repair"]}']:
        assert control.handle(raw, {}) == {"error": "bad"}
    packet = b'{"action":"repair","key":"wrong"}'
    for _ in range(12):
        assert control.handle(packet, {})["error"] == "denied"
    assert control.handle(packet, {}) == {"error": "rate"}
    assert "secret" not in str(control.handle(b"status", {}))


def test_restore_never_replaces_healthy_database(monkeypatch):
    monkeypatch.setattr(host, "latest_backup", lambda: Path("copy.db"))
    monkeypatch.setattr(host, "probe", lambda *a: True)
    monkeypatch.setattr(host, "cmd", Mock(side_effect=AssertionError))
    assert not host.restore_database("copy.db")


def test_restore_rejects_foreign_or_broken_databases(tmp_path):
    p = tmp_path / "copy.db"
    with sqlite3.connect(p) as db:
        db.execute("create table sample(a integer)")
    with pytest.raises(sqlite3.Error):
        host.verify_backup(p)
    p.write_bytes(b"truncated")
    with pytest.raises(sqlite3.Error):
        host.verify_backup(p)


def test_failed_engine_limits_repair_to_starting_engine(monkeypatch):
    calls = []
    def run(*args, **kw):
        calls.append(args)
        raise RuntimeError("unavailable")
    monkeypatch.setattr(host, "cmd", run)
    monkeypatch.setattr(host, "probe", lambda *a, **k: False)
    with pytest.raises(RuntimeError):
        host.repair()
    assert calls[-1] == ("systemctl", "start", "docker.service")
    assert not any(c[0] == "docker" for c in calls)


def test_docker_may_still_be_starting_after_systemctl(monkeypatch):
    cmd = Mock(side_effect=["", RuntimeError("initializing"), "29"])
    monkeypatch.setattr(host, "health", lambda: {"docker": False})
    monkeypatch.setattr(host, "cmd", cmd)
    monkeypatch.setattr(host.time, "sleep", lambda _: None)
    host.ensure_engine()
    assert [c.args[:2] for c in cmd.call_args_list] == [
        ("systemctl", "start"), ("docker", "info"), ("docker", "info")]


@pytest.mark.parametrize("healthy", [True, False])
def test_restore_preserves_original_data_and_rolls_back_on_failure(monkeypatch, tmp_path, healthy):
    data = tmp_path / "data"
    data.mkdir()
    source = tmp_path / "data-backup-pre-v1-123.db"
    db = sqlite3.connect(source)
    db.executescript("create table user(id int); insert into user values(1);"
                     "create table settings(id int); insert into settings values(1);")
    db.close()
    original = data / "pitun.db"
    original.write_bytes(b"old")
    wal = data / "pitun.db-wal"
    wal.write_bytes(b"changes")
    monkeypatch.setattr(host, "ROOT", tmp_path)
    monkeypatch.setattr(host, "trusted_file", lambda path: True)
    monkeypatch.setattr(host, "probe", lambda *args: False)
    monkeypatch.setattr(host, "ensure_engine", Mock())
    monkeypatch.setattr(host, "cmd", Mock())
    start = Mock()
    monkeypatch.setattr(host, "service", start)
    def check(predicate, seconds):
        assert original.read_bytes() == source.read_bytes()
        assert not wal.exists()
        wal.write_bytes(b"new")
        return healthy
    monkeypatch.setattr(host, "wait_for", check)
    assert host.restore_database(source.name) is healthy
    saved = next(data.glob(".rescue-*"))
    assert ((saved if healthy else data) / "pitun.db").read_bytes() == b"old"
    assert ((saved if healthy else data) / "pitun.db-wal").read_bytes() == b"changes"
    assert start.call_count == (1 if healthy else 2)


def test_healthy_engine_and_web_only_restart_backend(monkeypatch):
    actions = []
    monkeypatch.setattr(host, "cmd", lambda *a, **k: "active")
    monkeypatch.setattr(host, "service", actions.append)
    monkeypatch.setattr(host, "probe", lambda port, *a, **k: bool(actions) or port != 8000)
    assert host.repair() and actions == ["backend"]
    with pytest.raises(ValueError):
        module("host").service("shell")


@pytest.mark.parametrize("origin", ["http://10.8.0.1:911", "https://example.test", "", "null"])
def test_foreign_origins_never_reach_controller(origin):
    request = Mock(path="/action")
    request.headers.get.return_value = origin
    request.authority.return_value = "10.8.0.1:911"
    web.Handler.do_POST(request)
    request.send.assert_called_once_with(403)
    request.request_control.assert_not_called()


def test_no_external_scripts_or_insecure_form_submission():
    html = (BASE / "index.html").read_text(encoding="utf-8")
    assert 'src="./rescue.js"' in html and "https://" not in html
    assert 'type="password"' in html and 'name="key"' not in html
    js = (BASE / "rescue.js").read_text(encoding="utf-8")
    assert "localStorage" not in js and "innerHTML" not in js


def test_group_proxy_keeps_parent_origin_and_never_relays_key_download():
    conf = (BASE.parents[1] / "backend/app/fleet_agent/box_nginx.conf").read_text()
    assert "listen 127.0.0.1:8080;" in conf
    assert "location = /api/recovery/key { return 403; }" in conf
    assert "proxy_pass http://unix:/run/pitun-rescue/panel.sock:/;" in conf
    assert "proxy_set_header Host $http_host;" in conf
    js = (BASE / "rescue.js").read_text(encoding="utf-8")
    assert "fetch('./status'" in js and "fetch('./action'" in js


def test_group_recovery_requires_matching_origin_including_port():
    from email.message import Message
    from io import BytesIO

    handler = object.__new__(web.Handler)
    handler.server = Mock(spec=web.GroupServer)
    handler.path = "/action"
    handler.headers = Message()
    handler.headers["Host"] = "panel.example.test:19443"
    handler.headers["Content-Type"] = "application/json"
    handler.headers["Content-Length"] = "2"
    handler.headers["Origin"] = "https://panel.example.test"
    handler.rfile = BytesIO(b"{}")
    handler.request_control = Mock()
    handler.send = Mock()
    handler.do_POST()
    handler.send.assert_called_once_with(403)
    handler.request_control.assert_not_called()
    handler.headers.replace_header("Origin", "https://panel.example.test:19443")
    handler.do_POST()
    handler.request_control.assert_called_once_with(b"{}")
