import importlib.util
import os
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from .shell import bash_for_tests


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
pytestmark = pytest.mark.skipif(not (SCRIPTS / "refresh_host_doh.py").exists(),
                                reason="installer scripts outside backend Docker context")


@pytest.fixture
def worker(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("refresh_host_doh", SCRIPTS / "refresh_host_doh.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PROGRAM", tmp_path / "installed")
    monkeypatch.setattr(module, "SOURCE", tmp_path / "candidate")
    module.PROGRAM.write_bytes(b"# old")
    module.SOURCE.write_bytes(b"# new")
    monkeypatch.setattr(module, "active", Mock(return_value=True))
    monkeypatch.setattr(module, "restart", Mock())
    return module


def test_refresh_active_once(worker):
    worker.refresh()
    worker.refresh()
    assert worker.PROGRAM.read_bytes() == b"# new"
    worker.restart.assert_called_once_with()


def test_disabled_and_missing_worker_stay_untouched(worker):
    worker.active.return_value = False
    worker.refresh()
    assert worker.PROGRAM.read_bytes() == b"# old"
    worker.PROGRAM.unlink()
    worker.active.return_value = True
    worker.refresh()
    assert not worker.PROGRAM.exists()
    worker.restart.assert_not_called()


def test_worker_rollback(worker):
    worker.restart.side_effect = [RuntimeError(), None]
    with pytest.raises(RuntimeError):
        worker.refresh()
    assert worker.PROGRAM.read_bytes() == b"# old"
    assert worker.restart.call_count == 2


def test_invalid_worker_never_installed(worker):
    worker.SOURCE.write_bytes(b"def (")
    with pytest.raises(SyntaxError):
        worker.refresh()
    worker.restart.assert_not_called()
    assert worker.PROGRAM.read_bytes() == b"# old"


BASH = bash_for_tests()


@pytest.mark.skipif(not BASH, reason="requires bash")
@pytest.mark.parametrize("mode, builds, retries", [
    ("cached", 0, 0), ("normal", 2, 0), ("fallback", 4, 2), ("offline", 6, 4),
    ("transient", 6, 4),
])
def test_sidecar_build_paths(tmp_path, mode, builds, retries):
    assert BASH
    for service in ("dnsmasq", "hostapd"):
        (tmp_path / "docker" / service).mkdir(parents=True)
    (tmp_path / "fake").write_text("""#!/bin/bash
echo "$@" >> calls
if [[ $1 == image ]]; then [[ $MODE == cached ]]; exit; fi
if [[ $MODE == transient && $2 == --network=host ]]; then
    [[ -e "$6/retry" ]] && exit 0
    touch "$6/retry"
    exit 1
fi
[[ $MODE == normal || ( $MODE == fallback && $2 == --network=host ) ]]
""")
    result = subprocess.run([BASH, (SCRIPTS / "build-sidecars.sh").as_posix(), ".", "bash fake"],
                            cwd=tmp_path, env=dict(os.environ, MODE=mode), check=True,
                            capture_output=True, text=True)
    calls = (tmp_path / "calls").read_text()
    assert calls.count("build ") == builds
    assert calls.count("--network=host") == retries
    assert result.stdout.count("Failed to build") == (2 if mode == "offline" else 0)
