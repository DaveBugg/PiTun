"""The xray checksums the installer verifies on the device must be the ones the
Dockerfile pins when it builds the image. They drifted once (xray bumped in the
Dockerfile, install.sh kept the old values) and an update on a real box died on
"xray sha MISMATCH"."""
import re
import subprocess
from pathlib import Path

import pytest

from .shell import bash_for_tests

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "backend" / "Dockerfile"
INSTALL = ROOT / "install.sh"

pytestmark = pytest.mark.skipif(not (DOCKERFILE.exists() and INSTALL.exists()), reason="repo files not shipped")


@pytest.mark.parametrize("script", ["02-install-stack.sh", "setup-vm.sh", "setup.sh"])
def test_setup_defaults_match_the_image(script):
    docker = DOCKERFILE.read_text(encoding="utf-8")
    version, = re.findall(r"^ARG XRAY_VERSION=(\d+\.\d+\.\d+)$", docker, re.M)
    text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
    assert re.findall(r'^\s*XRAY_VERSION="(?:\$\{XRAY_VERSION:-)?([\d.]+)\}?"$', text, re.M) == [version]


@pytest.mark.parametrize("machine,arch,previous", [
    ("x86_64", "AMD64", "cc4b84d3069569f297a61f04b914f2bb37e9d202fd7b84cb50def1fc30fd40e1"),
    ("aarch64", "ARM64", "5939649960deaf535bcd5f7ce0467a2b1d63b72a2758a6f42eade714ae8d5328"),
    ("armv7l", "ARM", "2a893d5b5f7cf5a33168c102f01771ed69a674abeab0b8fb085b1ddf098cf52c"),
])
def test_installer_selects_only_the_bundle_pin(tmp_path, machine, arch, previous):
    bash = bash_for_tests()
    if not bash:
        return pytest.skip("Bash unavailable")
    docker = DOCKERFILE.read_text(encoding="utf-8")
    current, = re.findall(rf"^ARG XRAY_SHA256_{arch}=([0-9a-f]{{64}})$", docker, re.M)
    assert current != previous
    # Execute the shipped selector including its uname mapping, before any docker commands.
    text = INSTALL.read_text(encoding="utf-8")
    start = text.index("if grep -Fqx 'ARG XRAY_VERSION=")
    selector = text[start:text.index("esac", start) + 4]
    bundle = tmp_path / "backend" / "Dockerfile"
    bundle.parent.mkdir()
    for source, expected, override in (
        (docker, current, ""),
        ("ARG XRAY_VERSION=26.10.31\n", previous, ""),
        (docker, "f" * 64, "f" * 64),
    ):
        bundle.write_bytes(source.encode())
        body = f"""
set -eu
INSTALL_DIR=.
uname() {{ echo {machine}; }}
PITUN_XRAY_SHA_{arch}='{override}'
{selector}
echo "$EXPECTED_XRAY_SHA"
"""
        output = subprocess.check_output([bash, "-c", body], cwd=tmp_path, text=True, timeout=15)
        assert output.strip() == expected


@pytest.mark.parametrize("tag,valid", [
    ("pitun-backend:v1.8.2", True),
    ("pitun-backend:latest", False),
    ("pitun-backend:v1.8.2", False),
    ("another-image:unexpected", False),
])
def test_backend_load_protects_the_working_tag(tmp_path, tag, valid):
    bash = bash_for_tests()
    if not bash:
        return pytest.skip("Bash unavailable")
    text = INSTALL.read_text(encoding="utf-8")
    helper = text[text.index("load_backend_with_verify()"):text.index("if ! load_backend_with_verify;")]
    body = r"""
set -euo pipefail
BACKEND_IMG=/dev/null
EXPECTED_XRAY_SHA=good
info() { :; }
warn() { :; }
docker() {
    echo "$*" >> calls
    case "$1" in
        image) echo previous-id ;;
        load) echo "Loaded image: $tag" ;;
        run) echo "$digest  /usr/local/bin/xray" ;;
    esac
}
"""
    body += f"\ntag={tag}\ndigest={'good' if valid else 'bad'}\n{helper}\n"
    body += 'if load_backend_with_verify; then echo "$be_loaded"; else echo failed; fi'
    result = subprocess.check_output([bash, "-c", body], cwd=tmp_path, text=True, timeout=15)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert result.strip() == (tag if valid else "failed")
    assert calls.count("load") == (1 if valid else 3)
    assert not any(line.startswith("rmi ") and "pitun-backend:latest" in line for line in calls)
    if tag == "pitun-backend:latest":
        assert calls.count("tag previous-id pitun-backend:latest") == 3
    if tag.startswith("another-image:"):
        assert not any(line.startswith(("run ", "rmi ")) for line in calls)


def test_failure_message_does_not_read_an_out_of_scope_variable():
    # `attempt` is local to the retry function; the message used to read it
    # under `set -u` and crashed with "unbound variable" instead of explaining.
    assert "$((attempt" not in INSTALL.read_text(encoding="utf-8", errors="ignore")
