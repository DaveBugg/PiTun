"""Run the embedded installer functions without touching systemd, the network or system paths."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = (ROOT / "scripts/setup-naive-server.sh").read_text(encoding="utf-8")
BASH = (str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe")
        if os.name == "nt" else shutil.which("bash"))
FUNCTIONS = INSTALLER[INSTALLER.index("GO_VERSION="):INSTALLER.index("# ── Prepare the private")]
HARNESS = r"""
set -euo pipefail
err() { echo "$*" >&2; exit 1; }
log() { echo "$*"; }
warn() { echo "$*"; }
STAGE="$PWD/stage"
DOMAIN=proxy.example.test
mkdir -p "$STAGE" "$PWD/live"
CADDY_BIN="$PWD/live/caddy"
CADDY_CONFIG="$PWD/live/Caddyfile"
CADDY_UNIT="$PWD/live/caddy.service"
CADDY_FILES=("$CADDY_BIN" "$CADDY_CONFIG" "$CADDY_UNIT")
for file in "${CADDY_FILES[@]}"; do echo candidate >"$STAGE/${file##*/}"; done
systemctl() {
    echo "$*" >>events
    case "$1" in
        cat) return 1 ;;
        is-active) test -f active ;;
        is-enabled) test -f enabled ;;
        enable) touch enabled ;;
        disable) rm -f enabled ;;
        stop) rm -f active ;;
        restart)
            if [[ -f restart_error ]] && grep -q candidate "$CADDY_BIN"; then return 1; fi
            touch active ;;
    esac
}
curl() {
    echo "$*" >>events
    if [[ -f tls_error ]]; then SECONDS=9999; return 1; fi
    return 0
}
sleep() { :; }
trap finish_install EXIT
"""


def run_bash(tmp_path, scenario):
    if not BASH or not Path(BASH).exists():
        pytest.skip("Bash required for the Linux installer")
    # Git Bash on NTFS has no POSIX ownership/mode support. Exercise the
    # real file operations there, and the complete mode handling on Linux.
    ntfs = """
mkdir() { if [[ $1 == -m ]]; then shift 2; fi; command mkdir "$@"; }
cp() { if [[ $1 == -p ]]; then shift; fi; command cp "$@"; }
""" if os.name == "nt" else ""
    return subprocess.run(
        [BASH, "--noprofile", "--norc", "-s"], cwd=tmp_path, timeout=15,
        input=FUNCTIONS + HARNESS + ntfs + scenario, capture_output=True, encoding="utf-8",
    )


def test_uses_private_verified_build_and_validates_before_activation():
    assert "/root/go" not in INSTALLER and "/usr/local/go" not in INSTALLER
    assert "GOTOOLCHAIN=local" in FUNCTIONS
    assert "GOMODCACHE=" in FUNCTIONS and "GOCACHE=" in FUNCTIONS
    assert "@naive " not in FUNCTIONS and "@latest" not in FUNCTIONS
    assert FUNCTIONS.index("fetch_checked ") < FUNCTIONS.index("tar -xzf")
    assert INSTALLER.index('"$STAGE/caddy" validate') < INSTALLER.index("\nactivate_caddy\n")
    assert INSTALLER.index("\nactivate_caddy\n") < INSTALLER.index("SSH_PORT_CHANGE=no")
    assert INSTALLER.index("\nROLLBACK=0\n", INSTALLER.index("\nactivate_caddy\n")) < INSTALLER.index("echo \"URI=")
    client = (ROOT / "docker/naive/Dockerfile").read_text()
    assert client.index("sha256sum --check") < client.index("tar -xJf")
    assert "naive --version || true" not in client


def test_bad_archive_and_unsupported_arch_fail_closed(tmp_path):
    result = run_bash(tmp_path, r"""
for arch in amd64 arm64 armhf; do
    select_arch "$arch"
    [[ "$GO_SHA256" =~ ^[0-9a-f]{64}$ && "$XCADDY_SHA256" =~ ^[0-9a-f]{64}$ ]]
done
if (select_arch unknown); then exit 13; fi
printf truncated >archive
fetch_checked 'https://example.test/xcaddy' archive "$XCADDY_SHA256"
""")
    assert result.returncode == 1 and "SHA-256 mismatch" in result.stderr
    assert "Unsupported architecture" in result.stderr
    assert not (tmp_path / "stage").exists()


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("problem", ["success", "restart_error", "tls_error"])
def test_caddy_switch_and_rollback(tmp_path, existing, problem):
    live = tmp_path / "live"
    live.mkdir()
    original = {
        "caddy": "old executable",
        "Caddyfile": "    forward_proxy {\n    }\n",
        "caddy.service": "Description=Caddy (naive forward-proxy)\nExecStart=/usr/local/bin/caddy run --config old",
    }
    if existing:
        for name, value in original.items():
            (live / name).write_bytes(value.encode())
        for flag in ("active", "enabled"):
            (tmp_path / flag).touch()
    (tmp_path / problem).touch()
    result = run_bash(tmp_path, "activate_caddy\nROLLBACK=0\n")
    success = problem == "success"
    assert (result.returncode == 0) == success, result.stdout + result.stderr
    if not success:
        assert "Previous Caddy state restored" in result.stdout, result.stdout + result.stderr
    expected = dict.fromkeys(original, b"candidate\n") if success else (
        {name: data.encode() for name, data in original.items()} if existing else {}
    )
    assert {p.name: p.read_bytes() for p in live.iterdir()} == expected
    for flag in ("active", "enabled"):
        assert (tmp_path / flag).exists() == (success or existing)
    assert not (tmp_path / "stage").exists()
    if success:
        events = (tmp_path / "events").read_text()
        assert "--resolve proxy.example.test:443:127.0.0.1" in events
        assert "--insecure" not in events
    elif existing:
        assert (tmp_path / "events").read_text().count("restart caddy") == 2


def test_does_not_replace_an_unrelated_installation(tmp_path):
    result = run_bash(tmp_path, 'echo original >"$CADDY_CONFIG"\nactivate_caddy\n')
    assert result.returncode and "Existing Caddy" in result.stderr
    assert (tmp_path / "live/Caddyfile").read_text().strip() == "original"
    assert not (tmp_path / "live/caddy").exists()


def test_firewall_preserves_current_ssh_port_and_stops_on_error(tmp_path):
    scenario = """
ufw() { echo "$*" >>events; [[ ! -e blocked ]]; }
unset SSH_CONNECTION
configure_firewall
SSH_CONNECTION="192.0.2.1 52222 192.0.2.2 4321" SSH_PORT=2222
configure_firewall
touch blocked
configure_firewall
"""
    result = run_bash(tmp_path, scenario)
    assert result.returncode == 1
    assert (tmp_path / "events").read_text().splitlines() == [
        "allow 4321/tcp", "allow 2222/tcp", "allow 80/tcp", "allow 443/tcp", "--force enable",
        "allow 4321/tcp",
    ]
