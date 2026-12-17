"""Host IPv6 policy. The kernel's conf/all value alone is not a status."""
import asyncio
import logging
from pathlib import Path
import re
import subprocess
import threading

from app.core.network_config import host_run, read_default_route
from app.core.wifi import BRIDGE_NAME

log = logging.getLogger(__name__)
CONF = Path("/host/proc_sys/net/ipv6/conf")
# Outside DB backups: connection UUIDs belong to this particular host.
JOURNAL = Path("data/ipv6-profiles")
_METHODS = {"auto", "dhcp", "link-local"}
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_lock = threading.Lock()
# Router setup and NM profile changes must not take ownership of the same link.
network_lock = asyncio.Lock()
_profile_errors: list[str] = []


def requested(settings: dict) -> bool:
    return settings.get("disable_ipv6", "false").lower() == "true"


def lan_link(settings: dict) -> str:
    if settings.get("operating_mode") == "router":
        if (CONF / BRIDGE_NAME).is_dir():
            return BRIDGE_NAME
        return settings.get("lan_interface", "")
    return settings.get("interface") or read_default_route()[0] or ""


def _links(settings: dict) -> set[str]:
    lan = lan_link(settings)
    if settings.get("operating_mode") != "router":
        return {lan} - {""}
    extras = settings.get("lan_extra_interfaces", "").replace(",", " ").split()
    wan = settings.get("wan_interface", "")
    vlan = settings.get("wan_vlan_id")
    if wan and vlan and vlan != "0":
        extras.append(f"{wan}.{vlan}")
    return {lan, wan, settings.get("lan_interface", ""), *extras} - {""}


def flags() -> dict[str, str]:
    """Never infer success from a missing mount or a disappearing interface."""
    result = {}
    try:
        for directory in CONF.iterdir():
            try:
                result[directory.name] = (directory / "disable_ipv6").read_text().strip()
            except OSError:
                if directory.exists():
                    result[directory.name] = "?"
    except OSError:
        return {}
    return result


def effective(values: dict[str, str]) -> bool | None:
    real = {key: value for key, value in values.items() if key != "all"}
    if "0" in real.values():
        return False
    if "default" not in real or len(real) < 2 or set(real.values()) != {"1"}:
        return None
    return True


def _kernel(disabled: bool, links: set[str]) -> None:
    # Setting all propagates to the default and every current interface on
    # Linux. Check per-link state too, including a late bridge or VLAN.
    target = "1" if disabled else "0"
    values = flags()
    if not values:
        raise OSError("host IPv6 sysctl unavailable")
    # Never write all=0. That would enable IPv6 on unrelated VPN and Docker
    # interfaces even if they had it disabled before PiTun was installed.
    names = (["all", "default", *sorted(values.keys() - {"all", "default"})]
             if disabled else ["default", *sorted((links | {"lo"}) & values.keys() - {"all", "default"})])
    for name in names:
        if values.get(name) == target:
            continue
        try:
            (CONF / name / "disable_ipv6").write_text(target)
        except OSError:
            if (CONF / name).exists():
                log.warning("Cannot apply IPv6 policy on %s", name)


def _nm(*args: str) -> str:
    result = host_run(["nmcli", *args], timeout=3, check=True)
    return result.stdout.strip()


def _read_originals() -> dict[str, str]:
    if not JOURNAL.exists():
        return {}
    saved = {}
    for line in JOURNAL.read_text().splitlines():
        uid, _, method = line.partition(" ")
        if not _UUID.fullmatch(uid) or method not in _METHODS:
            raise ValueError("invalid IPv6 journal")
        saved[uid] = method
    return saved


def _save(originals: dict[str, str]) -> None:
    if not originals:
        JOURNAL.unlink(missing_ok=True)
        return
    tmp = JOURNAL.with_suffix(".tmp")
    tmp.write_text("".join(f"{key} {value}\n" for key, value in originals.items()))
    tmp.replace(JOURNAL)


def _profiles(links: set[str], disabled: bool) -> list[str]:
    """Touch only automatic profiles on PiTun ports. Never cycle a link."""
    originals = _read_originals()
    try:
        rows = _nm("-g", "UUID,DEVICE,TYPE", "connection", "show")
    except FileNotFoundError:
        return ["NetworkManager"] if originals else []
    except subprocess.CalledProcessError as exc:
        # nsenter returns 127 if nmcli isn't installed, 10 if NM isn't running.
        if exc.returncode in (10, 127) and not originals:
            return []
        raise
    errors = []
    existing = {line.partition(":")[0] for line in rows.splitlines()}
    if originals.keys() - existing:
        # A replaced WAN profile gets a new UUID.
        originals = {uid: value for uid, value in originals.items() if uid in existing}
        _save(originals)
    for line in rows.splitlines():
        uid, dev, kind = (line.split(":") + ["", ""])[:3]
        if not _UUID.fullmatch(uid):
            continue
        if disabled:
            if dev not in links or kind not in {"802-3-ethernet", "802-11-wireless", "bridge", "vlan", "bond"}:
                continue
        elif uid not in originals and dev not in links:
            continue
        try:
            info = _nm("-g", "ipv6.method,ipv6.addresses,ipv6.routes,ipv6.dns",
                       "connection", "show", "uuid", uid).splitlines()
            method = info[0] if info else ""
            if disabled:
                if method in ("disabled", "ignore", ""):
                    continue
                if method not in _METHODS or any(info[1:]):
                    # Disabling NM can delete explicit IPv6 configuration.
                    errors.append(dev)
                    continue
                originals[uid] = method
                _save(originals)
                target = "disabled"
            else:
                if uid not in originals:
                    if method == "disabled":
                        links.discard(dev)
                    continue
                target = originals[uid]
                if method not in ("disabled", target):
                    # An operator edited the profile since we last owned it.
                    del originals[uid]
                    _save(originals)
                    continue
            if method != target:
                _nm("connection", "modify", "uuid", uid, "ipv6.method", target)
            if dev and dev != "--" and _nm("-g", "GENERAL.CON-UUID", "device", "show", dev) == uid:
                # Change only the live IPv6 property. 'con up' would drop SSH.
                _nm("device", "modify", dev, "ipv6.method", target)
            if not disabled:
                del originals[uid]
                _save(originals)
        except (OSError, subprocess.SubprocessError):
            errors.append(dev or "NetworkManager")
    return errors


def apply(settings: dict, *, explicit: bool = False, drift_only: bool = False) -> bool:
    global _profile_errors
    with _lock:
        disabled = requested(settings)
        if drift_only and (not disabled or effective(flags()) is True):
            return True
        if not disabled and not explicit and not JOURNAL.exists():
            return True  # Leave OS-managed IPv6 alone on ordinary boots.
        links = _links(settings)
        try:
            if not CONF.is_dir():
                raise OSError("host sysctl unavailable")
            if disabled:
                _kernel(True, links)
        except OSError as exc:
            log.warning("IPv6 policy unavailable (%s)", type(exc).__name__)
            return False
        try:
            _profile_errors = _profiles(links, disabled)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log.warning("IPv6 profile sync failed (%s)", type(exc).__name__)
            _profile_errors = ["NetworkManager"]
        try:
            _kernel(disabled, links)
        except OSError:
            return False
        values = flags()
        ok = (effective(values) is True if disabled else
              values.get("default") == "0" and all(values[k] == "0" for k in links & values.keys()))
        if not ok or _profile_errors:
            log.warning("IPv6 policy incomplete: kernel=%s, profiles=%s", ok, _profile_errors)
        return ok and not _profile_errors


def profile_errors() -> list[str]:
    return _profile_errors.copy()


async def apply_async(settings: dict, *, explicit: bool = False, drift_only: bool = False) -> bool:
    async with network_lock:
        return await asyncio.to_thread(apply, settings, explicit=explicit, drift_only=drift_only)


async def watch(boot: asyncio.Task | None = None) -> None:
    """Heal late changes without restarting network services or the dataplane."""
    from sqlmodel import col, select
    from sqlmodel.ext.asyncio.session import AsyncSession
    from app.database import get_async_engine
    from app.models import Settings

    while True:
        await asyncio.sleep(15)
        if (boot is not None and not boot.done()) or network_lock.locked() or not CONF.is_dir():
            continue
        try:
            if await asyncio.to_thread(lambda: effective(flags()) is True):
                continue
            async with AsyncSession(get_async_engine()) as session:
                rows = (await session.exec(select(Settings).where(col(Settings.key).in_([
                    "disable_ipv6", "operating_mode", "interface", "wan_interface",
                    "lan_interface", "lan_extra_interfaces", "wan_vlan_id",
                ])))).all()
                settings = {row.key: row.value for row in rows}
            await apply_async(settings, drift_only=True)
        except Exception as exc:
            log.warning("IPv6 recheck failed (%s)", type(exc).__name__)
