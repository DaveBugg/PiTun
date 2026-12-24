"""Exercise the host helper against a disposable Raspberry Pi boot tree."""
import runpy
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[2] / "scripts" / "memory_cgroup.py"
RELEASE = "6.12.47+rpt-rpi-v8"
ORIGINAL = b"usb-storage.quirks=1234:5678:u root=LABEL=rootfs rootwait\r\n"
check = runpy.run_path(str(HELPER))["check"]


@pytest.fixture
def pi(tmp_path, monkeypatch):
    files = {
        "proc/device-tree/model": b"Raspberry Pi 4 Model B\x00",
        "proc/cmdline": b"cgroup_disable=memory " + ORIGINAL,
        "sys/fs/cgroup/cgroup.controllers": b"cpu pids\n",
        f"boot/config-{RELEASE}": b"CONFIG_MEMCG=y\n",
        "boot/firmware/config.txt": b"[all]\n",
        "boot/firmware/cmdline.txt": ORIGINAL,
    }
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    monkeypatch.setattr(Path, "is_mount", lambda p: p == tmp_path / "boot/firmware")
    return tmp_path, tmp_path / "boot/firmware/cmdline.txt"


def test_read_only_then_enable_once(pi):
    root, cmd = pi
    backup = cmd.with_name("cmdline.txt.pitun-before-memory")
    assert "--enable-memory-cgroup" in check(root, RELEASE, False)
    assert cmd.read_bytes() == ORIGINAL and not backup.exists()
    assert "Reboot manually" in check(root, RELEASE, True)
    assert "already requested" in check(root, RELEASE, True)
    assert cmd.read_bytes() == ORIGINAL[:-2] + b" cgroup_enable=memory\r\n"
    assert backup.read_bytes() == ORIGINAL


@pytest.mark.parametrize("file, data", [
    ("proc/device-tree/model", b"Generic ARM"),
    ("proc/cmdline", b"root=LABEL=rootfs"),
    ("proc/cmdline", b"cgroup_disable=memory cgroup_enable=memory"),
    ("sys/fs/cgroup/cgroup.controllers", b"cpu memory pids"),
    (f"boot/config-{RELEASE}", b"# CONFIG_MEMCG is not set"),
    ("boot/firmware/config.txt", b"cmdline=custom.txt"),
    ("boot/firmware/cmdline.txt", b"cgroup_disable=cpu,memory " + ORIGINAL),
    ("boot/firmware/cmdline.txt", b"cgroup_memory=0 " + ORIGINAL),
    ("boot/firmware/cmdline.txt", ORIGINAL + b"another line\n"),
    ("boot/firmware/cmdline.txt.pitun-before-memory", b"older backup"),
])
def test_ambiguous_or_disabled_configuration_is_untouched(pi, file, data):
    root, cmd = pi
    (root / file).write_bytes(data)
    before = {p.name: p.read_bytes() for p in cmd.parent.iterdir()}
    check(root, RELEASE, True)
    assert {p.name: p.read_bytes() for p in cmd.parent.iterdir()} == before


def test_unmounted_boot_tree_is_untouched(pi, monkeypatch):
    root, cmd = pi
    monkeypatch.setattr(Path, "is_mount", lambda p: False)
    assert "boot partition" in check(root, RELEASE, True)
    assert cmd.read_bytes() == ORIGINAL
