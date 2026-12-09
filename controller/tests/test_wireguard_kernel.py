"""Opt-in Linux kernel test. FLEET_WG_TEST_IMAGE supplies Python deps, ip, wg-quick and nft."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest


@pytest.mark.skipif(not os.getenv("FLEET_WG_TEST_IMAGE"), reason="requires disposable Docker network and NET_ADMIN")
def test_wireguard_panel_on_isolated_network():
    root = Path(__file__).resolve().parents[2]
    network = "pitun-test-" + uuid4().hex[:12]

    def docker(*args, data=None):
        result = subprocess.run(["docker", *args], input=data, text=True, capture_output=True, timeout=40)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def python(container, code, *args):
        return docker("exec", "-i", container, "python", "-", *args, data=code)

    with ExitStack() as stack:
        docker("network", "create", "--internal", "--subnet", "192.0.2.0/29", network)
        stack.callback(docker, "network", "rm", network)
        def node(name):
            container = docker("run", "-d", "--network", network, "--network-alias", name,
                               "--cap-add", "NET_ADMIN", "--mount",
                               f"type=bind,source={root / 'controller'},target=/src/controller,readonly",
                               "--mount", f"type=bind,source={root / 'backend/app'},target=/src/backend/app,readonly",
                               "-w", "/tmp", "-e", "PYTHONPATH=/src:/src/backend",
                               "-e", "FLEET_DATABASE_URL=sqlite:////tmp/hub.db", os.environ["FLEET_WG_TEST_IMAGE"],
                               "sleep", "180")
            stack.callback(docker, "rm", "-f", container)
            return container

        hub, box = node("hub"), node("office")
        public = python(box, """
from pathlib import Path
from app.fleet_agent.identity import DeviceIdentity
folder = Path("data/fleet")
identity = DeviceIdentity.load_or_create(folder)
(folder / "registration.json").write_text('{"device_id":"office"}')
print(identity.enrollment_request("office")["wg_public_key"])
""")
        profile = python(hub, """
from pathlib import Path
import subprocess, sys
from sqlmodel import Session
from controller.app.registration import RegisteredDevice, database
engine = database()
RegisteredDevice.__table__.create(engine)
with Session(engine) as db:
    db.add(RegisteredDevice(device_id="office", role="user", wg_address="10.77.0.2/32",
        certificate="fixture", invitation_id="office", signing_public_key="fixture",
        tls_fingerprint="fixture", wg_public_key=sys.argv[1]))
    db.commit()
Path("hub.key").write_bytes(subprocess.check_output(["wg", "genkey"]))
subprocess.run([sys.executable, "-m", "controller.wireguard", "--private-key-file", "hub.key",
    "--device", "office", "--hub", "10.77.0.1/32", "--endpoint", "hub:51820",
    "--config", "wg-fleet.conf", "--profile", "profile.json"], check=True)
print(Path("profile.json").read_text())
""", public)
        docker("exec", "-i", box, "tee", "/tmp/profile.json", data=profile)
        docker("exec", box, "python", "-m", "app.fleet_agent.wireguard", "profile.json", "wg-fleet.conf")
        docker("exec", "-e", "FLEET_ENABLED=true", box, "python", "-c",
               "import asyncio; from app.core.nftables import apply_router_nat; "
               "assert asyncio.run(apply_router_nat('eth0', 'lan0'))")
        for container in (hub, box):
            docker("exec", container, "wg-quick", "up", "/tmp/wg-fleet.conf")
        docker("exec", box, "mkdir", "/tmp/panel")
        docker("exec", "-i", box, "tee", "/tmp/panel/index.html", data="office panel")
        docker("exec", "-d", box, "python", "-m", "http.server", "80", "--bind", "10.77.0.2",
               "--directory", "/tmp/panel")
        assert python(hub, """
import asyncio
from controller.app.transport import wg_panel
async def check():
    for attempt in range(10):
        try:
            reader, writer = await wg_panel("10.77.0.2/32")
            break
        except OSError:
            if attempt == 9:
                raise
            await asyncio.sleep(.2)
    writer.write(b"GET / HTTP/1.0\\r\\n\\r\\n")
    await writer.drain()
    response = await asyncio.wait_for(reader.read(), 3)
    print(response.split(b"\\r\\n\\r\\n", 1)[1].decode())
    writer.close()
asyncio.run(check())
""") == "office panel"
        docker("exec", box, "wg-quick", "down", "/tmp/wg-fleet.conf")
        docker("exec", hub, "wg-quick", "down", "/tmp/wg-fleet.conf")
        python(hub, """
from pathlib import Path
import subprocess, sys
from sqlmodel import Session
from controller.app.registration import RegisteredDevice, database
with Session(database()) as db:
    db.get(RegisteredDevice, "office").revoked = True
    db.commit()
subprocess.run([sys.executable, "-m", "controller.wireguard", "--private-key-file", "hub.key",
    "--endpoint", "hub:51820", "--config", "wg-fleet.conf"], check=True)
path = Path("wg-fleet.conf")
assert "[Peer]" not in path.read_text()
assert path.stat().st_mode & 0o777 == 0o600
""")

@pytest.mark.skipif(not os.getenv("FLEET_WG_TEST_IMAGE"), reason="requires disposable Docker network and NET_ADMIN")
def test_install_hub_preserves_identity_and_existing_peers():
    """Run real wg/nft in an isolated namespace. Simulate only systemd and UFW."""
    root = Path(__file__).resolve().parents[2]
    script = (root / "backend/app/fleet_agent/install_hub.sh").read_text()
    fixture = r"""
set -eu
mkdir -p /etc/wireguard
cat >/usr/sbin/ufw <<'UFW'
#!/bin/sh
if [ "$1" = status ]; then echo 'Status: active'; else test "$1" = allow; fi
UFW
cat >/usr/bin/systemctl <<'SYSTEMD'
#!/bin/sh
case "$1" in
enable) wg-quick up wg-fleet ;;
disable) wg-quick down wg-fleet ;;
is-active) wg show wg-fleet >/dev/null ;;
*) exit 1 ;;
esac
SYSTEMD
chmod +x /usr/bin/systemctl /usr/sbin/ufw
cat >/tmp/hub.sh <<'HUB'
""" + script + r"""
HUB
touch /etc/wireguard/wg-fleet.conf
if bash /tmp/hub.sh 51820 198.51.100.1; then exit 1; else test "$?" = 21; fi
rm /etc/wireguard/wg-fleet.conf
first=$(bash /tmp/hub.sh 51820 198.51.100.1)
test -n "$first"
test "$(wg show wg-fleet listen-port)" = 51820
nft list table inet pitun_fleet | grep -q 'wg-fleet.*drop'
peer=$(wg genkey | wg pubkey)
wg set wg-fleet peer "$peer" allowed-ips 198.51.100.2/32
test "$first" = "$(bash /tmp/hub.sh 51820 198.51.100.1)"
test "$peer" = "$(wg show wg-fleet peers)"
if bash /tmp/hub.sh 51821 198.51.100.1; then exit 1; else test "$?" = 20; fi
"""
    result = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "--cap-add", "NET_ADMIN",
                             os.environ["FLEET_WG_TEST_IMAGE"], "bash", "-se"],
                            input=fixture.encode(), capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr.decode()
