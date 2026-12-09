from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.fleet_common.protocol import Envelope
from app.fleet_agent.identity import DeviceIdentity


def test_fleet_credentials_and_grants_are_excluded_from_assistant_operations():
    from app.assistant.executor import denied
    for path in ("/fleet/browsers", "/fleet/members/overview", "/fleet/browsers/abc", "/fleet/enrollment/complete"):
        assert denied(path)
    assert not denied("/fleet/status")


def test_disabled_fleet_status_requires_local_login(client, auth_headers):
    assert client.get("/api/fleet/members/overview").status_code == 401
    assert client.get("/api/fleet/members/overview", headers=auth_headers).status_code == 409
    assert client.get("/api/fleet/status").status_code == 401
    assert client.get("/api/fleet/status", headers=auth_headers).json()["enabled"] is False
    response = client.post("/api/fleet/enrollment/request", headers=auth_headers, json={"device_id": "test"})
    assert response.status_code == 409
    for method, tail, body in (
        ("GET", "", None),
        ("POST", "", {"label": "Laptop", "csr": "test", "devices": []}),
        ("PUT", "/" + "a" * 32, {"devices": [], "revision": 1}),
        ("DELETE", "/" + "a" * 32, None),
    ):
        path = "/api/fleet/browsers" + tail
        assert client.request(method, path, json=body).status_code == 401
        assert client.request(method, path, json=body, headers=auth_headers).status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [403, 404, 503])
async def test_overview_falls_back_only_for_legacy_controllers(monkeypatch, code):
    from fastapi import HTTPException
    from app.fleet_agent import browsers

    calls = []

    async def forward(request, method, suffix="", resource=""):
        calls.append((method, resource, suffix))
        if suffix:
            raise HTTPException(code)
        return [{"device_id": "office", "role": "admin"}]

    monkeypatch.setattr(browsers, "forward", forward)
    if code == 404:
        result = await browsers.overview(None)
        assert result["legacy"] and result["role"] == "admin"
        assert calls[-1] == ("GET", "members", "")
    else:
        with pytest.raises(HTTPException) as error:
            await browsers.overview(None)
        assert error.value.status_code == code
        assert calls == [("GET", "members", "/overview")]


def test_identity_survives_restart_and_exports_only_public_credentials(tmp_path):
    from cryptography import x509
    first = DeviceIdentity.load_or_create(tmp_path).enrollment_request("device")
    second = DeviceIdentity.load_or_create(tmp_path).enrollment_request("device")
    assert first["wg_public_key"] == second["wg_public_key"]
    assert first["signing_public_key"] == second["signing_public_key"]
    assert first["wg_public_key"] != first["signing_public_key"]
    assert "PRIVATE KEY" not in str(first)
    csr = x509.load_pem_x509_csr(first["csr"].encode())
    assert csr.is_signature_valid
    assert csr.public_key() == x509.load_pem_x509_csr(second["csr"].encode()).public_key()


def test_signed_heartbeat_is_bound_to_sender_session_sequence_and_time():
    key = Ed25519PrivateKey.generate()
    now = datetime.now(timezone.utc)
    msg = Envelope(v=1, type="heartbeat", session_id="session", device_id="device",
                   sequence=2, ack=0, request_id=uuid4(), policy_version=1,
                   issued_at=now, expires_at=now + timedelta(seconds=10), payload={})
    signature = msg.sign(key)
    context = dict(device_id="device", session_id="session", last_sequence=1, now=now)
    msg.verify(signature, key.public_key(), **context)
    for change in (dict(device_id="other"), dict(session_id="other"), dict(last_sequence=2),
                   dict(now=msg.expires_at)):
        with pytest.raises(ValueError):
            msg.verify(signature, key.public_key(), **(context | change))
    with pytest.raises(InvalidSignature):
        msg.model_copy(update={"payload": {"changed": True}}).verify(signature, key.public_key(), **context)


def test_fallback_requires_two_failures_and_three_consecutive_recoveries():
    import asyncio
    from app.fleet_agent.transport import manage

    async def scenario():
        results, probing = asyncio.Queue(), asyncio.Queue()
        changes = []
        async def probe():
            probing.put_nowait(True)
            return await results.get()
        async def fallback():
            changes.append("opened")
            try:
                await asyncio.Future()
            finally:
                changes.append("closed")
        task = asyncio.create_task(manage(probe, fallback, interval=.001))
        try:
            await probing.get()
            for value, expected in [(False, []), (False, ["opened"]), (True, ["opened"]),
                                    (False, ["opened"]), (True, ["opened"]), (True, ["opened"]),
                                    (True, ["opened", "closed"])]:
                results.put_nowait(value)
                await asyncio.wait_for(probing.get(), 1)
                assert changes == expected
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    asyncio.run(scenario())

def test_membership_keeps_separate_credentials_for_the_same_device(tmp_path, monkeypatch):
    from app.config import settings
    from app.fleet_agent.groups import membership
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(settings, "fleet_controller_origin", "https://first.example")
    monkeypatch.setattr(settings, "fleet_additional_origins", "https://second.example")
    _, first = membership()
    _, second = membership("https://second.example")
    assert str(first.as_posix()) == "data/fleet"
    first_key = DeviceIdentity.load_or_create(first).enrollment_request("office")
    second_key = DeviceIdentity.load_or_create(second).enrollment_request("office")
    assert first_key["wg_public_key"] != second_key["wg_public_key"]
    assert first_key["signing_public_key"] != second_key["signing_public_key"]
    assert DeviceIdentity.load(first).enrollment_request("office")["wg_public_key"] == first_key["wg_public_key"]
    (first / "registration.json").write_text('{"controller":"https://first.example"}')
    monkeypatch.setattr(settings, "fleet_controller_origin", "https://second.example")
    monkeypatch.setattr(settings, "fleet_additional_origins", "https://first.example")
    assert membership()[1] == second
    assert membership("https://first.example")[1] == first
    with pytest.raises(ValueError):
        membership("https://unconfigured.example")


def test_relay_preparation_excludes_arbitrary_remote_commands():
    from app.assistant.executor import denied
    from app.fleet_agent.relay_setup import Plan
    from pydantic import ValidationError
    assert denied("/fleet/relays/42/jobs")
    pin = "SHA256:" + "A" * 43
    assert Plan(action="inspect", fingerprint=pin).enable_firewall is False
    for extra in ({"action": "shell"}, {"command": "custom"}, {"fingerprint": "unverified"}):
        with pytest.raises(ValidationError):
            Plan(**({"action": "inspect", "fingerprint": pin} | extra))


def test_relay_ssh_checks_host_key_before_password_authentication(tmp_path, monkeypatch):
    import asyncio
    import asyncssh
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.fleet_agent.relay_setup import connection, host_key, HostTrust, confirm_host_key
    monkeypatch.chdir(tmp_path)

    async def scenario():
        attempts = []
        class Server(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, username, password):
                attempts.append(username)
                return password == "fixture-only"

        key = asyncssh.generate_private_key("ssh-ed25519")
        async with await asyncssh.create_server(Server, "127.0.0.1", 0, server_host_keys=[key]) as listener:
            server = SimpleNamespace(host="127.0.0.1", port=listener.get_port(), user="fixture",
                                     auth_type="password", password="fixture-only")
            observation = await host_key(server)
            assert observation["status"] == "new"
            assert observation["fingerprint"] == key.get_fingerprint("sha256")
            await confirm_host_key(HostTrust(**observation), server)
            assert (await host_key(server))["status"] == "trusted"
            with pytest.raises(HTTPException) as conflict:
                await confirm_host_key(HostTrust(**(observation | {"fingerprint": "SHA256:" + "A" * 43})), server)
            assert conflict.value.status_code == 409
            with pytest.raises(asyncssh.HostKeyNotVerifiable):
                async with connection(server, "SHA256:" + "A" * 43):
                    pytest.fail("A mismatched host key was accepted")
            assert not attempts
            async with connection(server, key.get_fingerprint("sha256")):
                assert attempts == ["fixture"]
        async with await asyncssh.create_server(Server, "127.0.0.1", server.port,
                                                server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")]):
            assert (await host_key(server))["status"] == "changed"
            with pytest.raises(asyncssh.HostKeyNotVerifiable):
                async with connection(server, observation["fingerprint"]):
                    pytest.fail("Changed key accepted")
            assert attempts == ["fixture"]
    asyncio.run(scenario())


@pytest.mark.asyncio
async def test_group_requests_only_use_local_endpoints_and_single_path_segments(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import httpx
    from fastapi import HTTPException
    from app.fleet_agent import browsers, groups
    from app.config import settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(settings, "fleet_controller_origin", "")
    monkeypatch.setattr(settings, "fleet_additional_origins", "")
    origin = groups.add_controller("https://controller.example.test:9443")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(fleet_enabled=True)),
                              query_params={"group": origin})
    sent = []

    async def send(client, method, url, **kwargs):
        sent.append(str(url))
        return httpx.Response(204)

    monkeypatch.setattr(httpx.AsyncClient, "request", send)
    monkeypatch.setattr(browsers, "controller_connection", lambda group: (groups.membership(group)[0], True))
    for suffix in ("//other.example.test", "/../admin", "/%2fother", "/box?override", "/box#fragment"):
        with pytest.raises(HTTPException):
            await browsers.forward(request, "GET", suffix)
    request.query_params["group"] = origin + "@other.example.test"
    with pytest.raises(HTTPException):
        await browsers.forward(request, "GET")
    assert not sent
    request.query_params["group"] = origin
    await browsers.forward(request, "PUT", "/box_1", resource="members")
    assert sent == [origin + "/fleet/members/box_1"]


def test_adding_a_trusted_controller_is_local_and_idempotent(tmp_path, monkeypatch):
    from app.fleet_agent.groups import add_controller, group_directories
    monkeypatch.chdir(tmp_path)
    for invalid in ("http://controller.example", "https://user@controller.example",
                    "https://controller.example/path", "https://controller.example:70000",
                    "https://@controller.example", "https://controller.example:", "https://controller.example?",
                    "https://controller.example#", "https://controller.example%2fother", "https://controller.example\x00"):
        with pytest.raises(ValueError):
            add_controller(invalid)
    add_controller("https://controller.example/")
    add_controller("https://controller.example")
    assert list(group_directories()).count("https://controller.example") == 1
    assert not list(tmp_path.rglob("identity.json"))

def test_deploy_bundle_keeps_owner_private_material_on_box(tmp_path):
    import io
    import tarfile
    import json
    from pydantic import ValidationError
    from app.fleet_agent.deployment import DeployGroup, bundle
    plan = DeployGroup(action="deploy-group", fingerprint="SHA256:" + "A" * 43, hostname="192.0.2.10",
                       zone="panels.example.test", owner="office")
    owner = DeviceIdentity.load_or_create(tmp_path).enrollment_request("office")
    with tarfile.open(fileobj=io.BytesIO(bundle(plan, owner["signing_public_key"]))) as archive:
        public = json.load(archive.extractfile("owner.json"))
        assert public["signing_public_key"] == owner["signing_public_key"]
        assert public["origin"] == "https://192.0.2.10:9443"
        assert b"FLEET_SAN=IP:192.0.2.10" in archive.extractfile("settings").read()
        assert "identity.json" not in archive.getnames()
        assert all(not name.endswith((".key", ".p12")) for name in archive.getnames())
    for change in ({"hostname": "bad;hostname"}, {"zone": "../boxes"}, {"https_port": 19443},
                   {"owner": "Office Box"}, {"subnet": "192.0.2.0/28"}, {"subnet": "127.0.0.0/24"}):
        with pytest.raises(ValidationError):
            DeployGroup(**(plan.model_dump() | change))


def test_group_ca_pin_cannot_be_replaced_by_another_invitation(tmp_path):
    from app.fleet_agent.managed_box import panel_credentials
    from app.fleet_agent.trust import pin_ca
    for name in ("office", "lab"):
        path = tmp_path / name
        path.mkdir()
        panel_credentials(path, name + ".example.test")
    first = (tmp_path / "office/panel/ca.crt").read_text()
    second = (tmp_path / "lab/panel/ca.crt").read_text()
    pin_ca(tmp_path, first)
    pin_ca(tmp_path, first)
    with pytest.raises(ValueError, match="trust changed"):
        pin_ca(tmp_path, second)
    assert (tmp_path / "group.crt").read_text() == first


@pytest.mark.parametrize(("status", "reason"), [(31, "Existing PiTun group"), (32, "occupied"), (33, "UFW"), (34, "verify VPS")])
@pytest.mark.asyncio
async def test_deploy_rejects_vps_conflicts_before_enrollment(tmp_path, monkeypatch, status, reason, engine):
    import io
    import tarfile
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.fleet_agent.deployment import DeployGroup, deploy
    from app.fleet_agent.groups import membership
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("app.fleet_agent.local_dns.get_async_engine", lambda: engine[1])
    plan = DeployGroup(action="deploy-group", fingerprint="SHA256:" + "A" * 43, hostname="group.example.test",
                       zone="panels.example.test", owner="office")
    ssh = object()
    installer = AsyncMock(return_value=(status, b"", ""))
    monkeypatch.setattr("app.fleet_agent.deployment.run_installer", installer)
    with pytest.raises(RuntimeError, match=reason):
        await deploy(ssh, plan, SimpleNamespace(port=2222), AsyncMock())
    installer.assert_awaited_once()
    args = installer.await_args.args
    assert "2222 keep" in args[1]
    with tarfile.open(fileobj=io.BytesIO(args[2])) as archive:
        assert {"install.sh", "prepare.sh", "compose.yml", "owner.json"} <= set(archive.getnames())
    _, directory = membership(plan.origin)
    assert not (directory / "registration.json").exists()
    assert not (directory / "group.crt").exists()


@pytest.mark.asyncio
async def test_installer_streams_before_exit_and_keeps_enrollment_private():
    import asyncio
    import asyncssh
    from app.fleet_agent.deployment import run_installer
    first = asyncio.Event()
    logs = []

    async def remote(process):
        assert await process.stdin.read() == b"bundle"
        process.stderr.write(b"Preparing VPS\n")
        await asyncio.wait_for(first.wait(), 5)
        process.stderr.write(b"ERROR fetching https://user:password@example.test/repo?token=secret\n")
        process.stdout.write(b'{"enrollment_token":"private"}')
        process.exit(1)

    async def log(kind, line):
        logs.append((kind, line))
        first.set()

    class Fixture(asyncssh.SSHServer):
        def begin_auth(self, username):
            return False

    async with await asyncssh.create_server(Fixture, "127.0.0.1", 0, encoding=None,
            server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")], process_factory=remote) as server:
        async with asyncssh.connect("127.0.0.1", server.get_port(), known_hosts=None, config=None, encoding=None) as conn:
            status, private, last = await run_installer(conn, "fixture", b"bundle", log)
    assert status == 1 and b"private" in private
    assert logs == [("stdout", "Preparing VPS"), ("stderr", "ERROR fetching https://[redacted]@example.test/repo?[redacted]")]
    assert last == logs[-1][1]
