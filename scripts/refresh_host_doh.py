"""Refresh an existing, active PiTun DoH worker without changing DNS policy."""
from pathlib import Path
import os
import subprocess
import tempfile


UNIT = "pitun-host-doh.service"
PROGRAM = Path("/usr/local/lib/pitun-host-doh.py")
SOURCE = Path(__file__).resolve().parents[1] / "backend/app/core/host_doh_worker.py"


def active():
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT],
                          timeout=5, check=False).returncode == 0


def replace(content):
    with tempfile.NamedTemporaryFile(dir=PROGRAM.parent, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(content)
            tmp.flush()
            path.chmod(0o644)
            os.fsync(tmp.fileno())
            tmp.close()
            path.replace(PROGRAM)
        finally:
            path.unlink(missing_ok=True)


def restart():
    # Type=notify waits for all listeners and ExecStartPost loads the existing policy.
    subprocess.run(["systemctl", "restart", UNIT], timeout=20, check=True)
    if not active():
        raise RuntimeError("Host DoH did not become active")


def refresh():
    if PROGRAM.is_symlink() or not PROGRAM.is_file() or not active():
        return
    old = PROGRAM.read_bytes()
    new = SOURCE.read_bytes()
    if old == new:
        return
    if not new.strip():
        raise ValueError("Empty DoH worker")
    compile(new, str(SOURCE), "exec")
    replace(new)
    try:
        restart()
    except Exception:
        replace(old)
        restart()
        print("Restored previous host DoH worker")
        raise
    print("Updated active host DoH worker")


if __name__ == "__main__":
    refresh()
