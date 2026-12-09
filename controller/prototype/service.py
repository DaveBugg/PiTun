"""Single-box TLS passthrough prototype. Destinations are fixed by the installation."""
import asyncio
from contextlib import asynccontextmanager
import ssl
import sys

import httpx
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from app.fleet_agent.transport import manage, standby
from controller.app.transport import Transports, wg_panel

BOX = "198.51.100.2/32"
TLS_PORT = 8443
routes = Transports()


async def dial(address):
    return await wg_panel(address, TLS_PORT)


async def incoming(reader, writer):
    try:
        await routes.relay("box", BOX, reader, writer, dial=dial)
    finally:
        writer.close()


@asynccontextmanager
async def lifespan(app):
    async with await asyncio.start_server(incoming, "0.0.0.0", 19443):
        yield
    await routes.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health():
    try:
        _, writer = await dial(BOX)
        writer.close()
        await writer.wait_closed()
    except OSError:
        routes.wg_unavailable("box")
        return {"wg": False}
    routes.wg_healthy("box")
    return {"wg": True}


@app.websocket("/backup")
async def backup(ws: WebSocket):
    await ws.accept()
    try:
        await routes.offer("box", ws)
    except (WebSocketDisconnect, OSError):
        pass


async def box():
    context = ssl.create_default_context(cafile="/keys/transport-ca.crt")
    context.load_cert_chain("/keys/agent.crt", "/keys/agent.key")

    async def panel():
        return await asyncio.open_connection("127.0.0.1", TLS_PORT)

    async with httpx.AsyncClient(verify=context, trust_env=False, timeout=5) as client:
        async def probe():
            try:
                reply = await client.get("https://relay:9443/health")
                return reply.json()["wg"] is True
            except (ValueError, KeyError, httpx.HTTPError):
                return False
        await manage(probe, lambda: standby("wss://relay:9443/backup", context, panel=panel), interval=2)


if __name__ == "__main__":
    if sys.argv[1] == "box":
        asyncio.run(box())
    else:
        uvicorn.run(app, host="0.0.0.0", port=9443, ssl_certfile="/keys/relay.crt",
                    ssl_keyfile="/keys/relay.key", ssl_ca_certs="/keys/transport-ca.crt",
                    ssl_cert_reqs=ssl.CERT_REQUIRED, access_log=False)
