"""Opt-in two-box integration through the actual deploy bundle and panel TLS listener."""
from contextlib import ExitStack
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tarfile
import time
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not shutil.which("docker"), reason="requires Docker Compose CLI")
def test_managed_service_log_limits(tmp_path):
    shutil.copyfile(ROOT / "controller/managed/compose.yml", tmp_path / "compose.yml")
    (tmp_path / ".env").write_text(
        "DB_PASSWORD=test\nHTTPS_PORT=9443\nFLEET_PANEL_PORT=19443\nFLEET_WG_PORT=51820\n"
    )
    config = subprocess.check_output(
        ["docker", "compose", "config", "--format", "json"], cwd=tmp_path
    )
    services = json.loads(config)["services"]
    for service in ("database", "group"):
        assert services[service]["logging"] == {
            "driver": "local",
            "options": {"max-size": "10m", "max-file": "3", "compress": "true"},
        }


@pytest.mark.skipif(not os.getenv("FLEET_MANAGED_TEST"), reason="requires Docker with the WireGuard kernel module")
def test_managed_group_two_boxes(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "backend"))
    from app.fleet_agent.deployment import DeployGroup, bundle
    from app.fleet_agent.identity import DeviceIdentity
    from app.fleet_agent.managed_box import panel_credentials
    plan = DeployGroup(action="deploy-group", fingerprint="SHA256:" + "A" * 43, hostname="group.example.test",
                       zone="panels.example.test", owner="office")
    prefix = "fleet-test-" + uuid4().hex[:8]
    source = tmp_path / "source"
    operator = tmp_path / "operator"
    operator.mkdir()
    identity = DeviceIdentity.load_or_create(operator / "office")
    DeviceIdentity.load_or_create(operator / "lab")
    with tarfile.open(fileobj=io.BytesIO(bundle(plan, identity.enrollment_request("office")["signing_public_key"]))) as tar:
        tar.extractall(source, filter="data")
    for box in ("office", "lab"):
        panel_credentials(operator / box, box + ".panels.example.test")

    def docker(*args, data=None, timeout=90):
        run = subprocess.run(["docker", *args], input=data, capture_output=True, timeout=timeout)
        if run.returncode:
            pytest.fail(run.stderr.decode(errors="replace")[-2000:] or f"Docker command failed ({args[0]})")
        return (run.stdout + (run.stderr if args[0] == "logs" else b"")).decode().strip()

    with ExitStack() as cleanup:
        subnets = iter(("192.0.2.32/28", "198.51.100.32/28", "203.0.113.32/28"))
        def network(suffix):
            name = prefix + suffix
            docker("network", "create", "--internal", "--subnet", next(subnets), name)
            cleanup.callback(docker, "network", "rm", name)
            return name
        def container(*args):
            name = docker("run", "-d", *args)
            cleanup.callback(docker, "rm", "-f", name)
            return name
        def py(container_id, code):
            return docker("exec", "-i", container_id, "python", "-", data=code.encode())
        def ready(container_id, command):
            for _ in range(50):
                if docker("inspect", "-f", "{{.State.Running}}", container_id) == "false":
                    break
                if subprocess.run(["docker", "exec", container_id, *command], capture_output=True).returncode == 0:
                    return
                time.sleep(.5)
            pytest.fail("Container readiness failed: " + docker("logs", "--tail", "6", container_id))

        image = prefix + ":local"
        docker("build", "-q", "-t", image, str(source), timeout=600)
        cleanup.callback(docker, "image", "rm", image)
        # Exercise installer refusal paths before apt, firewall or Compose can run.
        docker("run", "--rm", "--network", "none", "--tmpfs", "/opt", image, "bash", "-ec", """
            check() {
                rc=0
                bash /srv/install.sh /srv 2222 keep || rc=$?
                test "$rc" = "$1"
            }
            python -m http.server 9443 --bind 127.0.0.1 >/dev/null 2>&1 &
            listener=$!
            for attempt in $(seq 1 50); do
                ss -H -ltn 'sport = :9443' | grep -q . && break
                sleep 0.1
            done
            check 32
            kill "$listener"
            wait "$listener" || true
            check 33
            mkdir -p /opt/pitun-managed-group/state
            echo foreign > /opt/pitun-managed-group/state/owner.json
            check 31
            cp /srv/owner.json /opt/pitun-managed-group/state/owner.json
            check 31
            cmp /srv/owner.json /opt/pitun-managed-group/state/owner.json
            test ! -f /opt/pitun-managed-group/compose.yml
        """)
        transit = network("-transit")
        database = container("--network", transit, "--network-alias", "database", "-e", "POSTGRES_PASSWORD=test-only",
                             "-e", "POSTGRES_USER=fleet", "postgres:16-alpine")
        ready(database, ["pg_isready", "-U", "fleet"])
        hub = container("--network", transit, "--network-alias", plan.hostname, "--cap-add", "NET_ADMIN",
                        "--tmpfs", "/state", "--env-file", str(source / "settings"),
                        "-e", "FLEET_DATABASE_URL=postgresql+psycopg://fleet:test-only@database/fleet",
                        "-e", "FLEET_CA_CERT=/state/group.crt", image)
        docker("exec", "-i", hub, "tee", "/state/owner.json", data=(source / "owner.json").read_bytes())
        ready(hub, ["test", "-S", "/run/pitun-group/access.sock"])
        initial = json.loads(docker("exec", hub, "python", "-m", "controller.managed.runtime", "bootstrap"))
        (operator / "initial.json").write_text(json.dumps(initial))
        app_mount = f"type=bind,source={ROOT / 'backend/app'},target=/src/app,readonly"
        driver = container("--network", transit, "--mount", app_mount, "--mount",
                           f"type=bind,source={operator},target=/work", "-w", "/work", "-e", "PYTHONPATH=/src",
                           image, "sleep", "600")
        helpers = (ROOT / "controller/tests/managed_driver.py").read_text()
        py(driver, helpers + "\nasyncio.run(enroll_boxes())")
        for box in ("office", "lab"):
            site = network("-" + box)
            container("--network", site, "--network-alias", "pitun-nginx", image, "python", "-c",
                      "from http.server import HTTPServer,BaseHTTPRequestHandler\nimport time\n"
                      "class Panel(BaseHTTPRequestHandler):\n def do_GET(self):\n"
                      f"  self.send_response(200); self.end_headers(); self.wfile.write(b'{box}'); self.wfile.flush()\n"
                      "  if self.path=='/stream': time.sleep(20)\nHTTPServer(('',80),Panel).serve_forever()")
            worker = container("--network", site, "--cap-add", "NET_ADMIN", "--mount", app_mount, "--mount",
                               f"type=bind,source={operator / box},target=/membership,readonly",
                               "-e", "PYTHONPATH=/src", image, "sh", "-c",
                               "while ! getent hosts group.example.test >/dev/null; do sleep 0.1; done; exec python -m app.fleet_agent.box_service")
            docker("network", "connect", transit, worker)
            ready(worker, ["sh", "-c", "ss -lnt | grep -q ':8443'"])
        py(driver, helpers + "\nasyncio.run(check_access(True))")
        docker("exec", hub, "ip", "link", "set", "wg-fleet", "down")
        py(driver, helpers + "\nasyncio.run(check_access(False))")
        docker("exec", hub, "ip", "link", "set", "wg-fleet", "up")
        py(driver, helpers + "\nasyncio.run(check_access(True))\nasyncio.run(check_revocation())")
