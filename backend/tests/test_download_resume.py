"""Exercise install.sh with real curl and a local, interruptible HTTP server."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

if __name__ == "__main__":
    BASH = shutil.which("bash")
else:
    from .shell import bash_for_tests
    BASH = bash_for_tests()

INSTALL = Path(__file__).resolve().parents[2] / "install.sh"


@unittest.skipUnless(BASH and INSTALL.exists() and shutil.which("curl"), "requires installer, bash and curl")
class DownloadTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.dst = self.directory / "artifact"
        fixture = os.getenv("PITUN_TEST_ARCHIVE")
        self.data = Path(fixture).read_bytes() if fixture else bytes(range(256)) * 2048
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.partial = self.directory / f"artifact.{self.digest}.tmp"
        self.requests = []
        self.actions = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                start = int(self.headers.get("Range", "bytes=0-")[6:-1])
                test.requests.append(start)
                action = test.actions.pop(0) if test.actions else "send"
                if action == "ignore":
                    start = 0
                size = len(test.data)
                if start >= size:
                    self.send_error(416)
                    return
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{size-1}/{size}")
                self.send_header("Content-Length", str(size - start))
                self.end_headers()
                if action == "ignore":
                    return  # curl rejects a 200 response to a resume request
                stop = {"drop": start + size // 4, "short": start + 4096}.get(action, size)
                chunk = test.data[start:stop]
                self.wfile.write(bytes(len(chunk)) if action == "bad" else chunk)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/artifact"
        source = INSTALL.read_text(encoding="utf-8")
        self.script = r"""
set -euo pipefail
STAGING_DIR=.
DRY_RUN=0
info() { echo "$*"; }
step() { echo "$*"; }
warn() { echo "$*" >&2; }
error() { echo "$*" >&2; exit 1; }
sleep() { :; }
python3() { "$TEST_PYTHON" "$@"; }
""" + source[source.index("download() {"):source.index("# Find the asset URL")]

    def fetch(self, success=True, digest=True):
        asset = {"browser_download_url": self.url}
        if digest:
            asset["digest"] = "sha256:" + self.digest
        (self.directory / "release.json").write_text(json.dumps({"assets": [asset]}))
        result = subprocess.run(
            [BASH, "-s"], cwd=self.directory, encoding="utf-8", capture_output=True, timeout=60,
            input=self.script + '\ndownload "$TEST_URL" ./artifact\n',
            env=dict(os.environ, TEST_URL=self.url, TEST_PYTHON=Path(sys.executable).as_posix(),
                     NO_PROXY="127.0.0.1", no_proxy="127.0.0.1"),
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertEqual(self.dst.exists(), success)
        if success:
            self.assertEqual(hashlib.sha256(self.dst.read_bytes()).hexdigest(), self.digest)
            self.assertFalse(self.partial.exists())
        if os.getenv("PITUN_TEST_ARCHIVE"):
            print(self._testMethodName, self.requests, flush=True)

    def test_two_drops(self):
        self.actions = ["drop", "drop"]
        self.fetch()
        self.assertEqual(self.requests, [0, len(self.data) // 4, 2 * (len(self.data) // 4)])

    def test_resume_after_restart(self):
        self.actions = ["short"] * 6
        self.fetch(success=False)
        self.assertEqual(self.partial.stat().st_size, 6 * 4096)
        self.fetch()
        self.assertEqual(self.requests, [i * 4096 for i in range(7)])

    def test_new_release_ignores_old_partial(self):
        other = self.directory / ("artifact." + "a" * 64 + ".tmp")
        other.write_bytes(b"old")
        self.fetch()
        self.assertEqual(self.requests, [0])

    def test_range_ignored(self):
        self.actions = ["drop", "ignore"]
        self.fetch()
        self.assertEqual(self.requests, [0, len(self.data) // 4, 0])

    def test_damaged_prefix(self):
        self.partial.write_bytes(b"bad")
        self.fetch()
        self.assertEqual(self.requests, [3, 0])

    def test_full_partial(self):
        self.partial.write_bytes(self.data)
        self.fetch()
        self.assertEqual(self.requests, [len(self.data)])

    def test_corrupt_response_is_not_installed(self):
        self.actions = ["bad"]
        self.fetch(success=False)
        self.assertFalse(self.partial.exists())

    def test_unsigned_metadata_restarts_cleanly(self):
        self.actions = ["drop"]
        self.fetch(digest=False)
        self.assertEqual(self.requests, [0, 0])


if __name__ == "__main__":
    unittest.main()
