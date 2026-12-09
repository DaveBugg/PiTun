import json
import re
import ssl
import tempfile
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import StringConstraints

from .groups import membership
from .trust import trust_context
from app.fleet_common.browser import BoxId, InviteMember, IssueBrowser, RoleChange, UpdateGrants
from .identity import DeviceIdentity

router = APIRouter()
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]


def controller_connection(group=None):
    origin, directory = membership(group)
    record = json.loads((directory / "registration.json").read_text(encoding="utf-8"))
    url = urlsplit(origin)
    if (record["controller"] != origin or url.scheme != "https" or not url.hostname or url.username
            or url.password or url.path or url.query or url.fragment):
        raise ValueError("Controller configuration changed")
    identity = DeviceIdentity.load(directory)
    context = trust_context(directory)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        bundle = Path(temp) / "client.pem"
        bundle.write_bytes(record["certificate"].encode() + identity.tls.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        context.load_cert_chain(bundle)
    return origin, context


async def forward(request, method: Literal["GET", "POST", "PUT", "DELETE"], suffix="", body=None,
                  resource: Literal["browsers", "members"] = "browsers"):
    if not request.app.state.fleet_enabled:
        raise HTTPException(409, "Fleet disabled")
    try:
        origin, context = controller_connection(request.query_params.get("group"))
        if suffix and not re.fullmatch(r"/[a-zA-Z0-9_-]{1,64}", suffix):
            raise ValueError("Invalid group resource identifier")
        endpoint = httpx.URL(origin).copy_with(path=f"/fleet/{resource}{suffix}")
        async with httpx.AsyncClient(verify=context, trust_env=False, timeout=15) as client:
            reply = await client.request(method, endpoint, json=body)
        if reply.status_code >= 300:
            if suffix == "/overview" and reply.status_code == 405:
                # Legacy routers match only PUT /members/{device_id}.
                raise HTTPException(404, "Overview unavailable")
            raise HTTPException(reply.status_code if reply.status_code in (403, 404, 409, 422) else 502,
                                "Group controller refused the request")
        if reply.status_code == 204:
            return Response(status_code=204)
        return reply.json()
    except (OSError, KeyError, ValueError, httpx.RequestError):
        raise HTTPException(503, "Group controller unavailable") from None


@router.get("/browsers")
async def inventory(request: Request):
    return await forward(request, "GET")


@router.post("/browsers", status_code=201)
async def issue(request: Request, body: IssueBrowser):
    return await forward(request, "POST", body=body.model_dump())


@router.put("/browsers/{identifier}")
async def update(request: Request, identifier: Identifier, body: UpdateGrants):
    return await forward(request, "PUT", "/" + identifier, body.model_dump())


@router.delete("/browsers/{identifier}")
async def revoke(request: Request, identifier: Identifier):
    return await forward(request, "DELETE", "/" + identifier)


@router.get("/members")
async def members(request: Request):
    return await forward(request, "GET", resource="members")


@router.get("/members/overview")
async def overview(request: Request):
    try:
        return await forward(request, "GET", "/overview", resource="members")
    except HTTPException as exc:
        # Older controllers support only the admin-only member list.
        if exc.status_code != 404:
            raise
    try:
        return {"role": "admin", "members": await members(request), "legacy": True}
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        # A denial may also mean a revoked box. Never infer a verified role.
        return {"role": None, "members": [], "legacy": True}


@router.put("/members/{device_id}")
async def change_role(device_id: BoxId, body: RoleChange, request: Request):
    return await forward(request, "PUT", "/" + device_id, body.model_dump(), resource="members")


@router.post("/members/invitations", status_code=201)
async def invite_member(body: InviteMember, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await forward(request, "POST", "/invitations", body.model_dump(), resource="members")
