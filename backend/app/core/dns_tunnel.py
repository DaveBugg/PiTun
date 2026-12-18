"""A private SOCKS hop restricted to configured DoH servers.

Only the DNS stream is replaced on a switch. Terminating the old hop also
retires reused HTTP/2 sessions. TLS still terminates at the upstream resolver.
"""
import asyncio
import ipaddress
import json
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.core.dns_candidates import Exit
from app.core.speedtest import _reserve_local_port


def tunnel_config(node: Exit, servers: tuple[str, ...], port: int) -> dict:
    rules = []
    for server in servers:
        url = urlsplit(server)
        host = url.hostname
        assert host
        try:
            target = {"ip": [str(ipaddress.ip_address(host))]}
        except ValueError:
            target = {"domain": ["full:" + host]}
        rules.append({"type": "field", **target, "network": "tcp", "port": str(url.port or 443),
                      "outboundTag": f"node-{node.id}"})
    return {
        "log": {"loglevel": "none"},
        "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "socks",
                      "settings": {"auth": "noauth", "udp": False}}],
        "outbounds": [{"protocol": "blackhole", "tag": "block"}, *node.outbounds],
        "routing": {"domainStrategy": "AsIs", "rules": rules},
    }


class Tunnel:
    def __init__(self, node: Exit, servers: tuple[str, ...]):
        self.node = node
        self.servers = servers
        self.port = _reserve_local_port()
        self.process: asyncio.subprocess.Process | None = None

    @property
    def alive(self):
        return self.process is not None and self.process.returncode is None

    async def open(self):
        cfg = tunnel_config(self.node, self.servers, self.port)
        self.process = await asyncio.create_subprocess_exec(
            settings.xray_binary, "run", "-c", "stdin:",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stream = self.process.stdin
        assert stream is not None
        stream.write(json.dumps(cfg).encode())
        await stream.drain()
        stream.close()
        for _ in range(40):
            await asyncio.sleep(.05)
            if not self.alive:
                break
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", self.port)
                writer.close()
                await writer.wait_closed()
                if self.alive:
                    return
            except OSError:
                continue
        raise OSError("DNS tunnel did not start")

    async def check(self, domain: str) -> bool:
        from app.api.dns import _build_dns_a_query, _parse_dns_a_records

        if not self.alive:
            return False
        txid = b"\0\0"
        query = _build_dns_a_query(domain, txid)
        headers = {"Accept": "application/dns-message", "Content-Type": "application/dns-message"}
        async with httpx.AsyncClient(proxy=f"socks5h://127.0.0.1:{self.port}", timeout=4, trust_env=False) as client:
            for server in self.servers:
                try:
                    async with client.stream("POST", server, content=query, headers=headers) as res:
                        if res.status_code != 200 or res.headers.get("content-type", "").split(";")[0] != headers["Accept"]:
                            continue
                        data = bytearray()
                        async for part in res.aiter_bytes():
                            data.extend(part)
                            if len(data) > 65535:
                                raise ValueError("Invalid DNS message size")
                        if _parse_dns_a_records(bytes(data), txid):
                            return self.alive
                except (httpx.HTTPError, ValueError, OSError, RuntimeError):
                    continue
        return False

    async def close(self):
        proc = self.process
        if proc is not None and self.alive:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), 1)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
            except ProcessLookupError:
                pass


async def bridge(client: asyncio.StreamReader, writer: asyncio.StreamWriter, hop: Tunnel | None):
    """Relay only to the already verified local hop. Never dial the requested host here."""
    async def relay(reader, dest):
        while chunk := await reader.read(32768):
            dest.write(chunk)
            await dest.drain()

    remote = None
    tasks = []
    try:
        if not hop or not hop.alive:
            return
        reader, remote = await asyncio.open_connection("127.0.0.1", hop.port)
        tasks = [asyncio.create_task(relay(client, remote)), asyncio.create_task(relay(reader, writer))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except OSError:
        pass
    finally:
        for task in tasks:
            task.cancel()
        writer.close()
        if remote:
            remote.close()
        await asyncio.gather(*tasks, return_exceptions=True)
