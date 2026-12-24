"""Check host memory accounting and optionally enable it on Raspberry Pi OS."""
from __future__ import annotations

import argparse
import os
import platform
import re
import tempfile
from pathlib import Path


def has_memory(args: list[bytes], key: bytes) -> bool:
    return any(b"memory" in arg[len(key):].split(b",") for arg in args if arg.startswith(key))


def save_cmdline(path: Path, original: bytes, updated: bytes) -> str:
    backup = path.with_name("cmdline.txt.pitun-before-memory")
    if not backup.exists():
        with backup.open("xb") as f:
            f.write(original)
            f.flush()
            os.fsync(f.fileno())
    if backup.is_symlink() or backup.read_bytes() != original:
        return "Backup differs from cmdline.txt. Review it manually."

    staged = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(staged.name)
    try:
        with staged as f:
            f.write(updated)
            f.flush()
            os.fsync(f.fileno())
        if tmp.read_bytes() != updated or path.is_symlink() or path.read_bytes() != original:
            return "Boot configuration changed. Review it manually."
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return f"Saved {backup}. Reboot manually to enable memory accounting."


def check(root: Path, release: str, enable: bool) -> str:
    controllers = root / "sys/fs/cgroup/cgroup.controllers"
    if not controllers.is_file():
        return "No cgroup v2 hierarchy. Check the host manually."
    if b"memory" in controllers.read_bytes().split():
        return "Memory accounting is available."

    model = root / "proc/device-tree/model"
    boot = root / "boot/firmware"
    cmd = boot / "cmdline.txt"
    config = root / "boot" / f"config-{release}"
    if not (model.is_file() and model.read_bytes().startswith(b"Raspberry Pi ")
            and "+rpt-rpi-" in release and config.is_file()
            and b"CONFIG_MEMCG=y" in config.read_bytes().splitlines()):
        return "Memory controller unavailable. Check kernel support and boot settings manually."

    if not boot.is_mount() or cmd.is_symlink() or not cmd.is_file():
        return "No standard Raspberry Pi boot partition. Check manually."
    firmware = (boot / "config.txt").read_bytes()
    if re.search(rb"(?im)^\s*(?:cmdline\s*=|os_prefix\s*=|include\s+)", firmware):
        return "Custom boot configuration. Check manually."
    original = cmd.read_bytes()
    line = original.rstrip(b"\r\n")
    args = line.split()
    if (len(original.splitlines()) != 1 or not any(a.startswith(b"root=") for a in args)
            or b"--" in args or b"#" in line or b"\x00" in line or b'"' in line):
        return "Unexpected cmdline.txt format. Check manually."
    if has_memory(args, b"cgroup_disable=") or b"cgroup_memory=0" in args:
        return "Memory accounting explicitly disabled in cmdline.txt. Keeping that setting."
    live = (root / "proc/cmdline").read_bytes().split()
    if has_memory(live, b"cgroup_enable="):
        return "Memory controller unavailable despite the boot option. Check manually."
    if has_memory(args, b"cgroup_enable="):
        return "Memory accounting already requested. Reboot manually to apply."
    if not has_memory(live, b"cgroup_disable="):
        return "Memory controller unavailable for an unknown reason. Check manually."
    if not enable:
        return "Memory accounting is off. Use --enable-memory-cgroup to prepare it for the next boot."
    return save_cmdline(cmd, original, line + b" cgroup_enable=memory" + original[len(line):])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--enable-memory-cgroup", action="store_true")
    try:
        result = check(Path("/"), platform.release(), parser.parse_args().enable_memory_cgroup)
    except OSError as exc:
        result = f"Cannot check or prepare memory accounting ({exc.strerror}). Check manually."
    print(f"[memory] {result}")
