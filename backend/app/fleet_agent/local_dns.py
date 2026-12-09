"""Box-local DNS zone ownership. Persist with the settings used for every Xray rebuild."""
import asyncio
import ipaddress
import json
import re
import socket
from urllib.parse import urlsplit

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.database import get_async_engine
from app.models import Settings
from .groups import group_directories

SETTING = "fleet_panel_dns"
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class ZoneConflict(ValueError):
    pass


def check_zone(entries, origin, zone):
    labels = zone.split(".")
    if len(labels) < 2 or len(zone) > 187 or not all(LABEL.fullmatch(s) for s in labels):
        raise ValueError("Choose a dedicated panel DNS subdomain")
    for other, entry in entries.items():
        existing = entry["zone"]
        if other != origin and (existing == zone or existing.endswith("." + zone) or zone.endswith("." + existing)):
            raise ZoneConflict(f"DNS zone {zone} overlaps {existing} used by {other}")


async def registry(session):
    row = (await session.exec(select(Settings).where(Settings.key == SETTING))).first()
    return row, json.loads(row.value) if row else {}


async def preflight(origin, zone):
    async with AsyncSession(get_async_engine()) as session:
        _, entries = await registry(session)
        # Older memberships have a profile but no DNS setting until reconnected.
        for controller, directory in group_directories().items():
            path = directory / "profile.json"
            if controller not in entries and path.exists() and (directory / "registration.json").exists():
                panel = json.loads(path.read_text(encoding="utf-8"))["panel_name"]
                entries[controller] = {"zone": panel.partition(".")[2]}
        check_zone(entries, origin, zone)


async def relay_addresses(origin):
    host = urlsplit(origin).hostname
    try:
        return [str(ipaddress.IPv4Address(host))]
    except ipaddress.AddressValueError:
        records = await asyncio.get_running_loop().getaddrinfo(host, None, family=socket.AF_INET, type=socket.SOCK_STREAM)
        return sorted({record[4][0] for record in records})


async def configure(origin, zone, addresses, background_tasks=None):
    from app.api.system import _regenerate_and_write
    from app.core.dataplane import dispatch_dataplane
    from app.core.xray import xray_manager

    async with AsyncSession(get_async_engine()) as session:
        row, entries = await registry(session)
        check_zone(entries, origin, zone)
        entries[origin] = {"zone": zone, "addresses": addresses}
        if row is None:
            row = Settings(key=SETTING, value="")
        row.value = json.dumps(entries, sort_keys=True)
        session.add(row)
        await session.commit()
        if xray_manager.is_running:
            await _regenerate_and_write(session)
            await dispatch_dataplane(background_tasks, "reload", delay=1.5)
