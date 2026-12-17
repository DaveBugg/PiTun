"""Last verified Xray runtime and paired, crash-recoverable GeoData updates."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time
from uuid import uuid4

from cryptography.fernet import Fernet

from app.config import settings
from app.core import config_gen, rule_values

log = logging.getLogger(__name__)
ROOT = Path("data/recovery")
FILES = ("geoip.dat", "geosite.dat")


def invalid_rules(rules) -> list[dict]:
    return [{"id": r.id, "type": r.rule_type} for r in rules
            if r.enabled and r.rule_type in ("dst_ip", "src_ip", "domain")
            and rule_values.check(r.rule_type, r.match_value)]


def _paths() -> dict[str, Path]:
    return dict(zip(FILES, (Path(settings.xray_geoip_path), Path(settings.xray_geosite_path))))


def has_geo_files() -> bool:
    try:
        return all(path.is_file() and path.stat().st_size for path in _paths().values())
    except OSError:
        return False


def _cipher() -> Fernet:
    key = hashlib.sha256(b"pitun:recovery:v1\0" + settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _atomic(path: Path, content: bytes | Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            if isinstance(content, Path):
                with content.open("rb") as src:
                    shutil.copyfileobj(src, f)
            else:
                f.write(content)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(temp, path)
        finally:
            f.close()
            temp.unlink(missing_ok=True)


def _digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stamp() -> list:
    def identity(p: Path):
        try:
            s = p.stat()
            return [s.st_ino, s.st_size, s.st_mtime_ns]
        except OSError:
            return []
    return [identity(Path(settings.xray_config_path)), *map(identity, _paths().values())]


def available() -> bool:
    return (ROOT / "working.enc").is_file()


def _load() -> dict:
    return json.loads(_cipher().decrypt((ROOT / "working.enc").read_bytes()))


def _save(signature: list) -> None:
    if signature != stamp():
        return
    try:
        old = _load()
    except Exception:
        old = {}
    paths = _paths()
    if old.get("geo_stamp") == signature[1:] and all(
        (ROOT / old["pair"] / name).is_file() for name in FILES
    ):
        pair, digests = old["pair"], old["digests"]
    else:
        from app.core.geo import parse_geoip_tags, parse_geosite_tags
        if not parse_geoip_tags() or not parse_geosite_tags():
            return
        pair = "geo-" + uuid4().hex
        digests = {}
        for name, path in paths.items():
            _atomic(ROOT / pair / name, path)
            digests[name] = _digest(ROOT / pair / name)

    config = json.loads(Path(settings.xray_config_path).read_bytes())
    if stamp() != signature:
        return
    payload = dict(config=config, pair=pair, digests=digests, geo_stamp=signature[1:], at=int(time.time()))
    _atomic(ROOT / "working.enc", _cipher().encrypt(json.dumps(payload).encode()))
    for folder in ROOT.glob("geo-*"):
        if folder.name != pair and folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)


async def remember(manager, pid: int, signature: list) -> None:
    """Never promote a process which failed immediately or a later candidate."""
    await asyncio.sleep(3)
    async with config_gen._write_lock():
        if manager.pid != pid or manager.recovered or signature != stamp():
            return
        try:
            await _disk(_save, signature)
        except Exception as exc:
            log.warning("Cannot save Xray recovery snapshot (%s)", type(exc).__name__)


def _verified() -> tuple[dict, Path]:
    saved = _load()
    folder = ROOT / saved["pair"]
    for name in FILES:
        if _digest(folder / name) != saved["digests"][name]:
            raise ValueError("Invalid recovery copy")
    return saved["config"], folder


def _record_before() -> None:
    existing = []
    for name, path in _paths().items():
        if path.is_file():
            _atomic(ROOT / "undo" / name, path)
            existing.append(name)
    _atomic(ROOT / "pending.json", json.dumps(existing).encode())


def _commit() -> None:
    (ROOT / "pending.json").unlink(missing_ok=True)
    shutil.rmtree(ROOT / "undo", ignore_errors=True)


def recover_interrupted_update() -> None:
    pending = ROOT / "pending.json"
    if not pending.is_file():
        return
    existing = json.loads(pending.read_bytes())
    for name, path in _paths().items():
        if name in existing:
            _atomic(path, ROOT / "undo" / name)
        else:
            path.unlink(missing_ok=True)
    _commit()


async def _disk(fn, *args):
    # A cancelled task must not leave a worker thread swapping files after rollback.
    task = asyncio.create_task(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


async def _validate_pair(folder: Path, config: Path | None) -> None:
    from app.core.geo import parse_geoip_tags, parse_geosite_tags
    for name, parse in zip(FILES, (parse_geoip_tags, parse_geosite_tags)):
        if not await asyncio.to_thread(parse, str(folder / name)):
            raise config_gen.ConfigRejected("Invalid " + name)
    if config and await config_gen.test_file(config, folder):
        raise config_gen.ConfigRejected("GeoData is incompatible with Xray configuration")


async def _install_pair(folder: Path, config: Path | None, apply) -> None:
    """Caller owns the write lock until the running process accepts the pair."""
    from app.core.geo import refresh_tag_cache
    from app.core.xray import xray_manager
    await _validate_pair(folder, config)
    running = xray_manager.is_running
    previous_pid = xray_manager.pid
    was_recovered = xray_manager.recovered
    try:
        await _disk(_record_before)
        for name, path in _paths().items():
            await _disk(_atomic, path, folder / name)
        await asyncio.to_thread(refresh_tag_cache)
        await apply()
        _commit()
    except BaseException:
        await _disk(recover_interrupted_update)
        await asyncio.to_thread(refresh_tag_cache)
        if xray_manager.pid != previous_pid and not xray_manager.user_stopped:
            from app.core.xray import _apply_kill_switch_if_enabled
            if running:
                from app.api.system import _apply_nftables, _load_settings_map
                from app.database import get_async_engine
                from sqlmodel.ext.asyncio.session import AsyncSession
                try:
                    await xray_manager.reload()
                    await _confirm()
                    xray_manager.recovered = was_recovered
                    async with AsyncSession(get_async_engine()) as session:
                        await _apply_nftables(session, await _load_settings_map(session))
                except BaseException:
                    await _apply_kill_switch_if_enabled()
                    raise
            else:
                await _apply_kill_switch_if_enabled()
                await xray_manager.stop()
        raise


async def _confirm() -> None:
    from app.core.xray import xray_manager
    pid = xray_manager.pid
    await asyncio.sleep(1.5)
    if not pid or xray_manager.pid != pid:
        raise config_gen.ConfigRejected("Xray failed to stay running")


async def install_downloads(folder: Path, names: set[str]) -> None:
    from app.core.xray import xray_manager

    async def apply():
        if xray_manager.is_running:
            was_recovered = xray_manager.recovered
            await xray_manager.reload()
            xray_manager.recovered = was_recovered
            await _confirm()

    async with config_gen._write_lock():
        for name, path in _paths().items():
            if name not in names:
                await _disk(_atomic, folder / name, path)
        config = Path(settings.xray_config_path)
        if not config.exists() and available():
            # /tmp/pitun can be empty after reboot. The known-good config
            # still needs its categories even if the proxy is not running.
            saved = await asyncio.to_thread(_load)
            candidate = await asyncio.to_thread(config_gen._candidate, saved["config"])
            try:
                await _install_pair(folder, candidate, apply)
            finally:
                candidate.unlink(missing_ok=True)
        else:
            await _install_pair(folder, config if config.exists() else None, apply)


async def restore(session, *, geo_only: bool) -> None:
    from app.api.system import _build_config, _apply_nftables, _load_settings_map
    from app.core.xray import xray_manager
    from app.core.config_gen import _persist_validation_error

    async with config_gen._write_lock():
        saved, folder = await asyncio.to_thread(_verified)
        config = await _build_config(session) if geo_only else saved
        path = Path(settings.xray_config_path)
        candidate = await asyncio.to_thread(config_gen._candidate, config)
        previous = path.read_bytes() if path.exists() else None
        current = await _load_settings_map(session)
        if current.get("mode") == "bypass":
            candidate.unlink(missing_ok=True)
            raise config_gen.ConfigRejected("Select a proxy mode first")

        async def apply():
            os.replace(candidate, path)
            try:
                await xray_manager.restart()
                await _confirm()
                await _apply_nftables(session, current)
                xray_manager.recovered = not geo_only
            except BaseException:
                if previous is not None:
                    _atomic(path, previous)
                else:
                    path.unlink(missing_ok=True)
                raise

        try:
            await _install_pair(folder, candidate, apply)
            if geo_only:
                await _persist_validation_error(None)
        finally:
            candidate.unlink(missing_ok=True)
