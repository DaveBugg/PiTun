"""nginx connects to a private per-grant socket, carrying HTTP or an upgraded stream."""
import asyncio
import hashlib
import os
from pathlib import Path
import socket
from time import monotonic

from backend.app.fleet_common.streams import pipe, tcp_io, until_first
from backend.app.fleet_common.wireguard import address as overlay_ip


async def wg_panel(address, port=80):
    ip = overlay_ip(address)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"wg-fleet\0")
        await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock, (ip, port)), 2)
        return await asyncio.open_connection(sock=sock)
    except BaseException:
        sock.close()
        raise


class Transports:
    def __init__(self):
        self.listeners = {}
        self.waiting = {}
        self.active_grants = {}
        self.lock = asyncio.Lock()
        self.wg_streams = {}
        self.expiry = {}
        self.recovery = {}
        self.failed_probes = set()
        self.last_wg = {}
        self.wss_active = {}

    def panel_transport(self, device):
        """Report observed reachability. Never dial the panel for a UI refresh."""
        last = self.last_wg.get(device)
        if device not in self.recovery and last is not None and monotonic() - last < 25:
            return "wireguard"
        if self.waiting.get(device) or self.wss_active.get(device):
            return "wss"
        return "offline"

    def disconnect(self, fingerprint, devices=None):
        for (owner, device), tasks in self.active_grants.items():
            if owner == fingerprint and (devices is None or device in devices):
                for task in tasks:
                    task.cancel()

    def wg_unavailable(self, device):
        first_failure = device not in self.failed_probes
        self.failed_probes.add(device)
        if first_failure and device not in self.recovery:
            return
        self.recovery[device] = (0, monotonic())
        for interrupted in self.wg_streams.get(device, ()):
            interrupted.set()

    def wg_healthy(self, device):
        self.last_wg[device] = monotonic()
        self.failed_probes.discard(device)
        if device in self.recovery:
            successes, _ = self.recovery[device]
            if successes >= 2:
                del self.recovery[device]
            else:
                self.recovery[device] = (successes + 1, monotonic())

    async def offer(self, device, websocket):
        """One outbound WSS per available slot. Only its endpoint handler reads it."""
        slots = self.waiting.setdefault(device, [])
        future = asyncio.get_running_loop().create_future()
        if len(slots) >= 8:
            await websocket.close(code=1013)
            return
        slots.append(future)
        idle = asyncio.create_task(websocket.receive())
        try:
            await asyncio.wait([idle, future], return_when=asyncio.FIRST_COMPLETED)
            if idle.done():
                return
            idle.cancel()
            await asyncio.gather(idle, return_exceptions=True)
            reader, writer, revoked = future.result()
            await websocket.send_text("panel")
            if await asyncio.wait_for(websocket.receive_text(), 5) != "ready":
                return
            read, write = tcp_io(reader, writer)
            self.wss_active[device] = self.wss_active.get(device, 0) + 1
            try:
                await until_first(pipe(read, websocket.send_bytes), pipe(websocket.receive_bytes, write), revoked.wait())
            finally:
                self.wss_active[device] -= 1
                if not self.wss_active[device]:
                    del self.wss_active[device]
        finally:
            idle.cancel()
            await asyncio.gather(idle, return_exceptions=True)
            if future in slots:
                slots.remove(future)
            if future.done() and not future.cancelled():
                _, writer, _ = future.result()
                writer.close()

    async def relay(self, device, address, reader, writer, *, dial=None):
        deadline = monotonic() + 20
        retry_at = 0
        while True:
            recovering = self.recovery.get(device)
            now = monotonic()
            if address and now >= retry_at and (recovering is None or now - recovering[1] >= 25):
                try:
                    upstream, output = await (dial or wg_panel)(address)
                    break
                except (OSError, ValueError):
                    retry_at = monotonic() + 2
            if self.waiting.get(device):
                closed = asyncio.Event()
                self.waiting[device].pop(0).set_result((reader, writer, closed))
                try:
                    await writer.wait_closed()
                finally:
                    closed.set()
                return
            if monotonic() >= deadline or reader.at_eof():
                return
            await asyncio.sleep(.05)
        interrupted = asyncio.Event()
        streams = self.wg_streams.setdefault(device, set())
        streams.add(interrupted)
        try:
            read, write = tcp_io(reader, writer)
            peer_read, peer_write = tcp_io(upstream, output)
            await until_first(pipe(read, peer_write), pipe(peer_read, write), interrupted.wait())
        finally:
            streams.discard(interrupted)
            if not streams:
                self.wg_streams.pop(device, None)
            output.close()

    async def endpoint(self, fingerprint, device, authorize):
        key = (fingerprint, device)
        async with self.lock:
            def expire():
                self.expiry.pop(key, None)
                item = self.listeners.pop(key, None)
                if item:
                    item[0].close()
                    Path(item[1]).unlink(missing_ok=True)

            if key in self.expiry:
                self.expiry[key].cancel()
            self.expiry[key] = asyncio.get_running_loop().call_later(120, expire)
            if key in self.listeners:
                return self.listeners[key][1]
            directory = Path(os.environ.get("FLEET_SOCKET_DIR", "/run/pitun-group")) / "panels"
            directory.mkdir(mode=0o750, exist_ok=True)
            filename = hashlib.sha256((fingerprint + "/" + device).encode()).hexdigest()[:32]
            path = directory / filename
            path.unlink(missing_ok=True)

            async def handle(reader, writer):
                task = asyncio.current_task()
                tasks = self.active_grants.setdefault(key, set())
                tasks.add(task)
                try:
                    address = await asyncio.to_thread(authorize)
                    if address is None:
                        return

                    async def watch():
                        while True:
                            await asyncio.sleep(0.5)
                            if await asyncio.to_thread(authorize) != address:
                                return
                    await until_first(self.relay(device, address, reader, writer), watch())
                except (OSError, ValueError, TimeoutError):
                    pass
                finally:
                    writer.close()
                    tasks.discard(task)
                    if not tasks:
                        self.active_grants.pop(key, None)

            server = await asyncio.start_unix_server(handle, path=str(path))
            path.chmod(0o660)
            self.listeners[key] = server, str(path)
            return str(path)

    async def close(self):
        self.last_wg.clear()
        self.recovery.clear()
        self.failed_probes.clear()
        for timer in self.expiry.values():
            timer.cancel()
        self.expiry.clear()
        for server, path in self.listeners.values():
            server.close()
            await server.wait_closed()
            Path(path).unlink(missing_ok=True)
        self.listeners.clear()
        tasks = [task for group in self.active_grants.values() for task in group]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


transports = Transports()
