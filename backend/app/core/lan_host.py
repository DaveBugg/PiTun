"""LAN trial helper. Also runs under systemd on the host without PiTun or Docker Python."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path("/etc/pitun")
DIR = ROOT / ".lan-change"
PENDING = DIR / "pending.json"
CERT = ROOT / "certs/pitun.crt"
DNS = ROOT / "dnsmasq.conf"
WINDOW = 180
SYS_NET = Path("/sys/class/net")


def atomic(path: Path, data: bytes) -> None:
    # Keep the private mode of the temporary file on both apply and rollback.
    # nginx and dnsmasq read these files as root before dropping privileges.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(temp, path)
        if os.name == "posix":
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def read() -> dict | None:
    try:
        return json.loads(PENDING.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def save(state: dict, phase: str) -> None:
    state["phase"] = phase
    atomic(PENDING, json.dumps(state).encode())


def run(*args: str, timeout: int = 8) -> str:
    return subprocess.run(args, timeout=timeout, capture_output=True, text=True, check=True).stdout.strip()


def addresses(link: str) -> set[str]:
    rows = json.loads(run("ip", "-j", "-4", "addr", "show", "dev", link))
    return {f"{a['local']}/{a['prefixlen']}" for row in rows for a in row["addr_info"]
            if a.get("scope") == "global"}


def profile_address(state: dict) -> str:
    return run("nmcli", "-g", "ipv4.addresses", "connection", "show", "uuid", state["profile"])


def persist(state: dict, value: str) -> None:
    run("nmcli", "connection", "modify", "uuid", state["profile"], "ipv4.addresses", value)
    if profile_address(state) != value:
        raise RuntimeError("Profile write failed")


def reload_web() -> None:
    run("docker", "exec", "pitun-nginx", "nginx", "-s", "reload")


def restart_dhcp() -> None:
    run("docker", "restart", "-t", "3", "pitun-dnsmasq", timeout=15)
    time.sleep(1)
    if run("docker", "inspect", "-f", "{{.State.Status}}", "pitun-dnsmasq") != "running":
        raise RuntimeError("DHCP failed to start")


def rollback(state: dict) -> None:
    # Each step is idempotent. Put the IP and files back even if Docker is unavailable.
    old, new, link = state["old"], state["new"], state["link"]
    if state["phase"] == "staged":
        PENDING.unlink()
        return
    failed = []

    def attempt(fn, *args):
        try:
            fn(*args)
        except Exception as exc:
            failed.append(type(exc).__name__)

    def restore_address():
        # A reboot may already have dissolved the bridge. The saved physical
        # profile then supplies the original address during reconciliation.
        if not (SYS_NET / link).exists():
            return
        current = addresses(link)
        if new in current:
            run("ip", "-4", "addr", "del", new, "dev", link)
        if not addresses(link):
            run("ip", "-4", "addr", "add", old, "dev", link)
        if old not in addresses(link):
            raise RuntimeError("LAN changed during trial")

    if state["phase"] == "committing":
        attempt(persist, state, old)
    attempt(restore_address)
    attempt(lambda: atomic(CERT, (DIR / "old.crt").read_bytes()))
    if state["dhcp"]:
        attempt(lambda: atomic(DNS, (DIR / "old.conf").read_bytes()))
        attempt(restart_dhcp)
    attempt(reload_web)
    if failed:
        raise RuntimeError("LAN recovery needs another attempt: " + ",".join(failed))
    PENDING.unlink()


def apply(state: dict) -> None:
    link, old, new = state["link"], state["old"], state["new"]
    if addresses(link) != {old} or profile_address(state) != old:
        raise RuntimeError("LAN changed before apply")
    # Start a host-owned deadline BEFORE removing any address. An old timer
    # cannot touch a later trial, even after an explicit early rollback.
    state["expires"] = time.monotonic() + WINDOW
    run("systemd-run", "--quiet", "--collect", "--unit=pitun-lan-" + state["id"],
        f"--on-active={WINDOW}s", "--timer-property=AccuracySec=1s",
        "/usr/bin/python3", "-I", str(DIR / "host.py"), "timeout", state["id"])
    save(state, "switching")
    atomic(CERT, (DIR / "new.crt").read_bytes())
    reload_web()
    run("ip", "-4", "addr", "del", old, "dev", link)
    run("ip", "-4", "addr", "add", new, "dev", link)
    if state["dhcp"]:
        atomic(DNS, (DIR / "new.conf").read_bytes())
        restart_dhcp()
    if addresses(link) != {new}:
        raise RuntimeError("LAN address not active")
    save(state, "waiting")


def dispatch(action: str, trial: str) -> None:
    state = read()
    if not state or state["id"] != trial:
        if action in ("timeout", "rollback"):
            return
        raise RuntimeError("No matching trial")
    if (not re.fullmatch(r"[a-z0-9]{32}", trial)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", state["link"])
            or str(uuid.UUID(state["profile"])) != state["profile"]):
        raise ValueError("Invalid LAN state")
    for key in ("old", "new"):
        if str(ipaddress.IPv4Interface(state[key])) != state[key]:
            raise ValueError("Invalid LAN address")
    phase = state["phase"]
    if action == "timeout" and phase == "committing":
        # Explicit confirmation won the lock. Backend recovery checks the DB
        # commit marker if the process dies between the profile and DB writes.
        return
    if action in ("rollback", "timeout"):
        rollback(state)
    elif action == "apply" and phase == "staged":
        try:
            apply(state)
        except Exception:
            rollback(state)
            raise
    elif action == "commit" and phase == "waiting":
        if (time.monotonic() >= state["expires"] or addresses(state["link"]) != {state["new"]}
                or profile_address(state) != state["old"]):
            rollback(state)
            raise RuntimeError("Expired or changed trial")
        save(state, "committing")
        persist(state, state["new"])
    elif action == "finish" and phase == "committing":
        PENDING.unlink()
    else:
        raise ValueError("Invalid LAN transition")


if __name__ == "__main__" and sys.platform == "linux":
    import fcntl

    with (DIR / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        dispatch(sys.argv[1], sys.argv[2])
