"""Unit tests for `install.sh`.

The installer is not sourceable — it runs top to bottom — so the version
comparison is lifted out of the file itself and evaluated, rather than a copy
of it being retyped here. A test that agrees with a paraphrase of the code
would have passed while the shipped comparison was wrong.
"""
import os
import re
from .shell import bash_for_tests
import subprocess
from pathlib import Path

import pytest

INSTALL_SH = Path(__file__).resolve().parents[2] / "install.sh"
BASH = bash_for_tests()

pytestmark = pytest.mark.skipif(
    BASH is None or not INSTALL_SH.exists(), reason="bash or install.sh unavailable",
)


def _comparison_lines() -> str:
    """The lines install.sh uses to decide 'is the target older?'."""
    text = INSTALL_SH.read_text(encoding="utf-8", errors="ignore")
    wanted = [
        ln.strip() for ln in text.splitlines()
        if re.match(r'^\s*_(running|target)_cmp=', ln)
    ]
    assert wanted, "install.sh no longer prepares comparable version strings"
    return "\n".join(wanted)


@pytest.mark.parametrize("flag, dry, skip, healthy, expected", [
    ("", 0, 0, 1, "checked"),
    ("--enable-memory-cgroup", 0, 0, 1, "checked --enable-memory-cgroup"),
    ("--enable-memory-cgroup", 1, 0, 1, ""),
    ("--enable-memory-cgroup", 0, 0, 0, ""),
    ("", 0, 1, 1, ""),
])
def test_memory_helper_gate(flag, dry, skip, healthy, expected):
    assert BASH is not None
    source = INSTALL_SH.read_text(encoding="utf-8")
    start = source.index('if [[ "$STACK_OK" == 1 && "$DRY_RUN"')
    block = source[start:source.index("\nfi\n", start) + 4]
    script = f'''
        set -eu
        INSTALL_DIR="{INSTALL_SH.parent.as_posix()}"
        MEMORY_ARGS=({flag})
        DRY_RUN={dry} SKIP_HOST_PREP={skip} STACK_OK={healthy}
        python3() {{ shift 2; echo "checked $*"; }}
        {block}
    '''
    result = subprocess.run([BASH, "-c", script], text=True, capture_output=True, check=True)
    assert result.stdout.strip() == expected


def is_downgrade(running: str, target: str) -> bool:
    """Run the installer's own comparison for one pair of versions."""
    body = f"""
_running_num="{running}"
_target_num="{target}"
{_comparison_lines()}
if [[ "$_running_num" != "$_target_num" \\
      && "$(printf '%s\\n%s\\n' "$_running_cmp" "$_target_cmp" | sort -V | tail -1)" == "$_running_cmp" ]]; then
    echo DOWNGRADE
else
    echo OK
fi
"""
    r = subprocess.run([BASH, "-c", body], capture_output=True, text=True,
                       env=dict(os.environ), timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip() == "DOWNGRADE"


class TestGeoDataUpgrade:
    """Run the actual download and install phases against a disposable filesystem."""

    @staticmethod
    def run(tmp_path, *, update=True, offline=False, dry_run=False):
        assert BASH is not None
        src = INSTALL_SH.read_text(encoding="utf-8")
        download = src[src.index("download() {"):src.index("# Find the asset URL")]
        stage = src[src.index('SRC_TARBALL="$STAGING_DIR/'):src.index('info "All downloads complete.')]
        install = src[src.index("# ── Install GeoIP / GeoSite data"):src.index("# Migration cleanup:")]
        body = r"""
set -euo pipefail
STAGING_DIR=cache
INSTALL_DIR=app
ARCH=amd64
VERSION=v1.0.0
GITHUB_REPO=example/test
USE_BUILD=0
info() { echo "$*"; }
step() { echo "$*"; }
error() { echo "$*" >&2; exit 1; }
run() { if [[ "$DRY_RUN" == 0 ]]; then "$@"; fi; }
curl() {
    while [[ "$1" != -o ]]; do shift; done
    echo "downloaded" > "$2"
}
mkdir -p cache
touch cache/pitun-{src,backend,naive,frontend}.tar.gz
if [[ -n "$OFFLINE_DIR" ]]; then OFFLINE_DIR="$PWD/offline"; fi
"""
        script = "\n".join((body, download, stage, install)).replace("/usr/local/share/xray", "assets")
        return subprocess.run(
            [BASH, "-s"], cwd=tmp_path, input=script, capture_output=True,
            encoding="utf-8", timeout=30, env=dict(os.environ, IS_UPDATE=str(int(update)),
                OFFLINE_DIR="offline" if offline else "", DRY_RUN=str(int(dry_run))),
        )

    @pytest.mark.parametrize("source", ["online", "cached", "offline", "db_without_env"])
    def test_existing_profile_survives_upgrade(self, tmp_path, source):
        for folder in ("assets", "offline", "cache", "app/data"):
            (tmp_path / folder).mkdir(parents=True)
        (tmp_path / "app/data/pitun.db").write_bytes(b"existing")
        profile = {"geoip.dat": b"custom-ip", "geosite.dat": b"RU-AVAILABLE-ONLY-INSIDE"}
        for name, content in profile.items():
            (tmp_path / "assets" / name).write_bytes(content)
            if source != "online":
                (tmp_path / ("offline" if source == "offline" else "cache") / name).write_bytes(b"default")
        result = self.run(tmp_path, offline=source == "offline", update=source != "db_without_env")
        assert result.returncode == 0, result.stderr
        assert "Downloading" not in result.stdout
        for name, content in profile.items():
            assert (tmp_path / "assets" / name).read_bytes() == content

    @pytest.mark.parametrize("empty", [False, True])
    def test_incomplete_profile_stops_before_install(self, tmp_path, empty):
        (tmp_path / "app/data").mkdir(parents=True)
        (tmp_path / "app/data/pitun.db").write_bytes(b"existing")
        (tmp_path / "assets").mkdir()
        (tmp_path / "assets/geoip.dat").write_bytes(b"custom-ip")
        if empty:
            (tmp_path / "assets/geosite.dat").touch()
        result = self.run(tmp_path)
        assert result.returncode != 0 and "geosite.dat" in result.stderr
        assert (tmp_path / "assets/geoip.dat").read_bytes() == b"custom-ip"
        assert not (tmp_path / "cache/geosite.dat").exists()

    @pytest.mark.parametrize("offline,env_only", [(False, False), (True, False), (False, True)])
    def test_new_install_still_bootstraps_both_files(self, tmp_path, offline, env_only):
        names = ("geosite.dat", "geoip.dat")
        if offline:
            (tmp_path / "offline").mkdir()
            for name in names:
                (tmp_path / "offline" / name).write_bytes(b"bundled")
        result = self.run(tmp_path, update=env_only, offline=offline)
        assert result.returncode == 0, result.stderr
        for name in names:
            expected = b"bundled" if offline else b"downloaded"
            assert (tmp_path / "assets" / name).read_bytes().strip() == expected

    def test_dry_run_does_not_install_geo_files(self, tmp_path):
        result = self.run(tmp_path, update=False, dry_run=True)
        assert result.returncode == 0, result.stderr
        assert not (tmp_path / "assets").exists()


class TestDowngradeDetection:
    def test_beta_to_its_own_release_is_an_upgrade(self):
        """The single most common upgrade there is, and it was refused:
        `sort -V` is not semver aware — it reads `1.6.0-beta.3` as `1.6.0`
        plus extra characters and sorts it AFTER the finished release."""
        assert not is_downgrade("1.6.0-beta.3", "1.6.0")
        assert not is_downgrade("1.6.0-beta.1", "1.6.0")

    def test_release_to_its_own_beta_is_a_downgrade(self):
        assert is_downgrade("1.6.0", "1.6.0-beta.3")

    def test_ordinary_upgrades_are_allowed(self):
        assert not is_downgrade("1.5.3", "1.6.0")
        assert not is_downgrade("1.6.0", "1.6.1")
        assert not is_downgrade("1.6.0", "2.0.0")

    def test_ordinary_downgrades_are_caught(self):
        assert is_downgrade("1.6.0", "1.5.3")
        assert is_downgrade("1.6.1", "1.6.0")

    def test_betas_are_ordered_among_themselves(self):
        assert not is_downgrade("1.6.0-beta.2", "1.6.0-beta.3")
        assert is_downgrade("1.6.0-beta.3", "1.6.0-beta.2")

    def test_the_same_version_is_neither(self):
        assert not is_downgrade("1.6.0", "1.6.0")
        assert not is_downgrade("1.6.0-beta.3", "1.6.0-beta.3")


class TestUpdateAgentIsInstalled:
    """The panel's Update button writes a request file; a host-side systemd
    path unit is what carries it out. The installer never set that up, so the
    button sat at "waiting for the update agent" on every box ever installed
    — and the hint it showed named `--install-timer`, which is the separate
    scheduled check and does not service the button at all."""

    def test_the_installer_installs_the_agent(self):
        text = INSTALL_SH.read_text(encoding="utf-8", errors="ignore")
        assert "--install-agent" in text

    def test_it_does_not_quietly_enable_scheduled_updates(self):
        """Installing the agent must not also install the daily timer:
        acting on a request somebody made is not the same as updating a box
        on its own, and the second is the operator's decision."""
        text = INSTALL_SH.read_text(encoding="utf-8", errors="ignore")
        active = [
            ln for ln in text.splitlines()
            if "--install-timer" in ln and not ln.strip().startswith("#")
        ]
        assert active == []


class TestDnsPortWarning:
    """On an upgrade, xray is exactly what holds UDP/5353 — it IS PiTun's
    DNS. Warning about that told every operator of a healthy box that their
    DNS would not start, naming the process already serving it."""

    def _fires(self, ss_output: str) -> bool:
        """Run the installer's own filter over a captured `ss` listing."""
        text = INSTALL_SH.read_text(encoding="utf-8", errors="ignore")
        line = next(
            ln.strip() for ln in text.splitlines()
            if "HOLDER=$(ss " in ln
        )
        # Swap the real `ss` for the captured output, keeping the filter.
        pipeline = line.split("HOLDER=$(", 1)[1].rstrip(")")
        # `%b`, not `%s`: the listing is handed over as a Python repr, whose
        # `\n` are two characters. bash leaves those alone inside single
        # quotes, which would collapse a multi-line listing into one line and
        # quietly turn a line-oriented filter into something else.
        pipeline = pipeline.replace("ss -lnupH 2>/dev/null", "printf '%b' \"$SS\"")
        body = "\n".join([
            f"SS={ss_output!r}",
            f"HOLDER=$({pipeline})",
            '[ -n "$HOLDER" ] && echo FIRED || echo QUIET',
        ])
        r = subprocess.run([BASH, "-c", body], capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip() == "FIRED"

    # `ss` emits one line per listener; the filter is line-oriented, so the
    # newline matters — joined into one line, a listing with both processes
    # would read as neither.
    XRAY = 'UNCONN 0 0 *:5353 *:* users:(("xray",pid=225296,fd=11))' + chr(10)
    AVAHI = ('UNCONN 0 0 0.0.0.0:5353 0.0.0.0:* '
             'users:(("avahi-daemon",pid=987,fd=12))') + chr(10)

    def test_quiet_when_xray_holds_the_port(self):
        assert not self._fires(self.XRAY)

    def test_fires_when_something_else_does(self):
        assert self._fires(self.AVAHI)

    def test_fires_when_both_are_there(self):
        """avahi squatting alongside xray is the case worth reporting."""
        assert self._fires(self.XRAY + self.AVAHI)

    def test_quiet_when_nothing_listens(self):
        assert not self._fires("")


class TestPreUpgradeSnapshot:
    """The snapshot is the rollback the post-upgrade advice points at. It was
    taken with `docker cp`, which on Docker 29 fails with "mkdirat var/run:
    file exists" while the snapshot inside the container succeeds — so the
    backup was skipped on every upgrade of an affected box, and the summary
    named the file anyway."""

    def _text(self) -> str:
        return INSTALL_SH.read_text(encoding="utf-8", errors="ignore")

    def test_no_docker_cp_in_the_backup_path(self):
        """The data directory is a bind mount — the same disk from both
        sides — so the copy that failed is not needed at all."""
        text = self._text()
        cp_lines = [
            ln for ln in text.splitlines()
            if "docker cp" in ln and "pre-upgrade" in ln
        ]
        assert cp_lines == []

    def test_the_snapshot_is_written_into_the_shared_data_dir(self):
        assert "/app/data/.pre-upgrade-snapshot.db" in self._text()

    def test_the_path_starts_empty(self):
        """Assigned before the attempt, the summary's `${BACKUP_PATH:-...}`
        fallback can never fire."""
        text = self._text()
        assert 'BACKUP_PATH=""' in text
        first = text.index('BACKUP_PATH=""')
        assigned_later = text.index('BACKUP_PATH="$_bak_target"')
        assert first < assigned_later

    def test_it_is_only_set_once_the_file_is_there(self):
        text = self._text()
        i = text.index('BACKUP_PATH="$_bak_target"')
        window = text[max(0, i - 400):i]
        assert '-s "$_bak_staged"' in window, "non-empty file must be checked"
        assert "mv -f" in window, "set only after the move succeeded"

    def test_the_advice_does_not_name_a_snapshot_that_was_not_taken(self):
        """Read at the exact moment it matters, so it must not be wishful."""
        text = self._text()
        assert "no pre-upgrade snapshot was taken" in text
