import asyncio
import logging

import httpx
from websockets.asyncio.client import connect

from app.fleet_common.streams import pipe, tcp_io, until_first

log = logging.getLogger(__name__)

async def open_local_panel():
    return await asyncio.open_connection("127.0.0.1", 80)


async def serve_slot(url, context, assigned, *, panel=None):
    async with connect(url, ssl=context, proxy=None, open_timeout=5,
                       ping_interval=20, ping_timeout=10, max_size=65536) as ws:
        if await ws.recv() != "panel":
            return
        assigned.set()
        reader, writer = await asyncio.wait_for((panel or open_local_panel)(), 3)
        try:
            await ws.send("ready")
            read, write = tcp_io(reader, writer)
            await until_first(pipe(read, ws.send), pipe(ws.recv, write))
        finally:
            writer.close()


async def standby(url, context, *, panel=None):
    active = set()
    try:
        while True:
            for task in list(active):
                if task.done():
                    await asyncio.gather(task, return_exceptions=True)
                    active.remove(task)
            if len(active) >= 32:
                await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
                continue
            assigned = asyncio.Event()
            slot = asyncio.create_task(serve_slot(url, context, assigned, panel=panel))
            active.add(slot)
            event = asyncio.create_task(assigned.wait())
            try:
                await asyncio.wait([slot, event], return_when=asyncio.FIRST_COMPLETED)
            finally:
                event.cancel()
                await asyncio.gather(event, return_exceptions=True)
            if not assigned.is_set():
                await asyncio.sleep(2)
    finally:
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)


async def manage(probe, fallback, interval=5):
    backup = None
    successes = 0
    failures = 0
    try:
        while True:
            healthy = await probe()
            successes = successes + 1 if healthy else 0
            failures = 0 if healthy else failures + 1
            if failures >= 2 and backup is None:
                backup = asyncio.create_task(fallback())
            elif successes >= 3 and backup is not None:
                backup.cancel()
                await asyncio.gather(backup, return_exceptions=True)
                backup = None
            await asyncio.sleep(interval)
    finally:
        if backup is not None:
            backup.cancel()
            await asyncio.gather(backup, return_exceptions=True)


async def run():
    from .browsers import controller_connection
    from .groups import membership

    while True:
        try:
            if (membership()[1] / "group.crt").exists():
                await asyncio.sleep(5)
                continue
            origin, context = await asyncio.to_thread(controller_connection)
            async with httpx.AsyncClient(verify=context, trust_env=False, timeout=5) as client:
                async def probe():
                    try:
                        response = await client.get(origin + "/agent/transport")
                        response.raise_for_status()
                        return response.json()["wg"] is True
                    except httpx.RequestError:
                        return False
                await manage(probe, lambda: standby("wss" + origin[5:] + "/agent/connect", context))
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, OSError, httpx.HTTPError):
            log.debug("Fleet transport unavailable")
        await asyncio.sleep(5)
