"""Server CRUD + connection test + naive install-script generator.

Phase 1 endpoints — see SECURITY.md "Threat model" for the credential-
storage rationale (LAN-only deployment, plain-text in SQLite is fine).

Endpoints:
  GET    /servers                 — list (no secrets, has_* booleans only)
  POST   /servers                 — create
  GET    /servers/{id}            — read single (no secrets)
  PATCH  /servers/{id}            — partial update (empty string = leave
                                     existing for secret fields)
  DELETE /servers/{id}            — delete (cascades server_id=NULL on nodes)
  POST   /servers/{id}/test       — SSH connection probe, updates status
  POST   /servers/test-all        — run probe on every server, parallel
  GET    /servers/{id}/naive-install-script
                                  — return a self-contained bash one-liner
                                     that bootstraps NaiveProxy on the
                                     server. Pure text/x-shellscript download,
                                     no SSH involved (user runs it themselves).

Phase 2 (later) will add `POST /servers/{id}/run/{script_slug}` that streams
output via SSE/WebSocket.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import shlex
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.ssh import test_ssh_connection
from app.database import get_async_engine, get_session
from app.models import Node, ProxyChain, Server, ServerDeployment, XuiServer
from app.schemas import (
    DeployJobAccepted,
    NodeRead,
    ServerChainPresence,
    ServerCreate,
    ServerDeployRequest,
    ServerDeploymentRead,
    ServerDeploymentUpsert,
    ServerRead,
    ServerTestAllResult,
    ServerTestResult,
    ServerUpdate,
)

import logging

logger = logging.getLogger(__name__)

from app.core.net import read_direct

# `read_direct` latches `?direct=` per request → every SSH op honours the
# "Direct connection" toggle, even endpoints that don't thread it explicitly.
router = APIRouter(
    prefix="/servers", tags=["servers"], dependencies=[Depends(read_direct)],
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _to_read(server: Server) -> ServerRead:
    """Project a DB row to the API shape — strips secret fields, replaces
    them with `has_*` booleans so the UI can show "password set" vs
    "password not set" without ever shipping the value to the browser."""
    return ServerRead(
        id=server.id,
        name=server.name,
        description=server.description,
        host=server.host,
        port=server.port,
        user=server.user,
        auth_type=server.auth_type,
        has_password=bool(server.password),
        has_private_key=bool(server.private_key),
        has_passphrase=bool(server.passphrase),
        status=server.status,
        last_check=server.last_check,
        last_check_error=server.last_check_error,
        latency_ms=server.latency_ms,
        created_at=server.created_at,
        updated_at=server.updated_at,
    )


def _apply_secret_field(current: Optional[str], incoming) -> Optional[str]:
    """Three-state PATCH semantics for secret fields. See ServerUpdate
    docstring for the full rule table. `incoming` is the raw value from
    the Pydantic model; `_UNSET` sentinels aren't possible because Pydantic
    drops absent fields when `.model_dump(exclude_unset=True)` is used.

    Called only when the field WAS present in the request body."""
    if incoming is None:
        return None  # explicit null → clear
    if incoming == "":
        return current  # empty string → leave existing
    return incoming  # otherwise replace


# ── CRUD ─────────────────────────────────────────────────────────────────────

@router.get("", response_model=List[ServerRead])
async def list_servers(session: AsyncSession = Depends(get_session)):
    rows = (await session.exec(select(Server).order_by(Server.id))).all()
    return [_to_read(s) for s in rows]


@router.post("", response_model=ServerRead, status_code=201)
async def create_server(
    data: ServerCreate, session: AsyncSession = Depends(get_session)
):
    server = Server(**data.model_dump())
    session.add(server)
    await session.commit()
    await session.refresh(server)
    return _to_read(server)


@router.get("/{server_id:int}", response_model=ServerRead)
async def get_server(server_id: int, session: AsyncSession = Depends(get_session)):
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    return _to_read(server)


@router.patch("/{server_id:int}", response_model=ServerRead)
async def update_server(
    server_id: int,
    data: ServerUpdate,
    session: AsyncSession = Depends(get_session),
):
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    # `exclude_unset=True` so missing fields are NOT overwritten. Then we
    # apply three-state rules to the secret fields explicitly.
    payload = data.model_dump(exclude_unset=True)

    # Plain fields — direct overwrite if present in payload.
    for field in ("name", "description", "host", "port", "user", "auth_type"):
        if field in payload:
            setattr(server, field, payload[field])

    # Secret fields — three-state.
    for field in ("password", "private_key", "passphrase"):
        if field in payload:
            setattr(server, field, _apply_secret_field(getattr(server, field), payload[field]))

    server.updated_at = datetime.now(timezone.utc)
    session.add(server)
    await session.commit()
    await session.refresh(server)
    return _to_read(server)


@router.delete("/{server_id:int}", status_code=204)
async def delete_server(
    server_id: int, session: AsyncSession = Depends(get_session)
):
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    await session.delete(server)
    await session.commit()
    # Linked nodes get server_id=NULL via the FK ON DELETE SET NULL constraint.


# ── Connection test ──────────────────────────────────────────────────────────

async def _probe_one(
    server: Server, session: AsyncSession, *, direct: bool = False,
) -> ServerTestResult:
    """Run the SSH probe and persist the outcome on the row.

    Note: snapshot `server.id` BEFORE `await session.commit()`. The async
    session expires all attributes on commit by default, and accessing
    them afterwards inside the same coroutine path tries to re-fetch
    via blocking IO → `MissingGreenlet`. Capturing into a local before
    commit is the standard workaround.
    """
    result = await test_ssh_connection(
        host=server.host,
        port=server.port,
        username=server.user,
        password=server.password if server.auth_type == "password" else None,
        private_key=server.private_key if server.auth_type == "key" else None,
        passphrase=server.passphrase if server.auth_type == "key" else None,
        direct=direct,
    )

    server_id = server.id  # snapshot before commit (see docstring)

    server.status = "online" if result.ok else "offline"
    server.last_check = datetime.now(timezone.utc)
    server.last_check_error = None if result.ok else (result.error or "unknown error")
    server.latency_ms = result.latency_ms if result.ok else None
    session.add(server)
    await session.commit()

    return ServerTestResult(
        server_id=server_id,
        ok=result.ok,
        latency_ms=result.latency_ms,
        error=result.error,
        remote_info=result.remote_info,
    )


@router.post("/{server_id:int}/test", response_model=ServerTestResult)
async def test_server(
    server_id: int,
    direct: bool = False,
    session: AsyncSession = Depends(get_session),
):
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    return await _probe_one(server, session, direct=direct)


@router.get("/{server_id:int}/chain-presence", response_model=ServerChainPresence)
async def chain_presence(server_id: int, session: AsyncSession = Depends(get_session)):
    """What an x-ui reinstall/uninstall would wipe on this server.

    Counts chains bound to the server's panel(s) in our DB, then scans
    the live panel for chain inbounds — ours (`[pitun:<our id>]` in the
    remark), a foreign PiTun install's (a different mark), and legacy
    unmarked `chain-*` tags. Read-only; panel errors degrade to a
    DB-only answer with `error` set.
    """
    from app.core.install_id import get_install_id, remark_owner
    from app.core.xui_api import XuiClient
    from app.core.xui_chain import _api_base_url

    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    xs_rows = list((
        await session.exec(select(XuiServer).where(XuiServer.server_id == server_id))
    ).all())
    xs_ids = [x.id for x in xs_rows]
    local_chains = 0
    if xs_ids:
        local_chains = len(list((
            await session.exec(
                select(ProxyChain).where(
                    (ProxyChain.relay_xui_server_id.in_(xs_ids))  # type: ignore[union-attr]
                    | (ProxyChain.exit_xui_server_id.in_(xs_ids)),  # type: ignore[union-attr]
                )
            )
        ).all()))
    # get_install_id commits (expiring ORM rows), so every attribute we
    # still need is captured into plain locals first.
    panel_url = panel_token = None
    if xs_rows:
        panel_url = _api_base_url(xs_rows[0], server)
        panel_token = xs_rows[0].api_token
    install_id = await get_install_id(session)

    result = ServerChainPresence(server_id=server_id, local_chains=local_chains)
    if panel_url is None:
        return result

    try:
        async with XuiClient(
            base_url=panel_url,
            api_token=panel_token, verify_tls=False,
        ) as client:
            inbounds = await client.list_inbounds()
        own = foreign = legacy = 0
        for ib in inbounds:
            remark = str(ib.get("remark") or "")
            owner = remark_owner(remark)
            if owner is not None:
                if owner == install_id:
                    own += 1
                else:
                    foreign += 1
            elif str(ib.get("tag") or "").startswith("chain-"):
                legacy += 1
        result.own_marked_inbounds = own
        result.foreign_marked_inbounds = foreign
        result.legacy_chain_inbounds = legacy
    except Exception as e:  # noqa: BLE001
        result.error = f"{type(e).__name__}: {str(e)[:180]}"
    return result


async def _start_deployed_naive_node(node: Node, session: AsyncSession) -> None:
    """Provision the local client for either way of adding a deployed node."""
    from app.api.nodes import (
        _ensure_naive_port,
        _refresh_naive_tproxy_bypass,
        _sync_naive_sidecar,
    )

    # The remote install and the node have already been saved. A local
    # Docker failure must not make the user reinstall the remote server.
    try:
        await session.refresh(node)
        await _ensure_naive_port(node, session)
        await _sync_naive_sidecar(node, enabled=node.enabled)
        if node.enabled:
            await _refresh_naive_tproxy_bypass(session)
    except Exception:
        logger.warning("Could not provision local NaiveProxy client", exc_info=True)
        await session.rollback()


@router.post(
    "/{server_id:int}/deploy",
    response_model=DeployJobAccepted,
    status_code=202,
)
async def deploy_to_server(
    server_id: int,
    body: ServerDeployRequest,
    direct: bool = False,
    session: AsyncSession = Depends(get_session),
):
    """Auto-deploy a proxy install script over SSH (since v1.3.0).

    **Phase 2.2 (v1.3.0-beta.1)**: this endpoint now spawns a background
    `Job` via `core.jobs.JobManager.start_deploy` and returns 202 +
    `{job_id}` immediately. Synchronous Phase 1 (which blocked the
    HTTP request for ~5 min) starved a single uvicorn worker and made
    cancel impossible. Clients now follow progress via:
      * `GET    /api/server-tasks/{job_id}` — poll for status / result
      * `POST   /api/server-tasks/{job_id}/cancel` — stop a running deploy
      * `WS     /api/server-tasks/{job_id}/stream` — live stdout/stderr

    Pre-flight (synchronous, fails before spawning a job):
      1. Resolve server (404 if missing)
      2. Validate protocol against SUPPORTED_PROTOCOLS
      3. Build deploy plan (env + script content) via core.deploy —
         ValueError → 400 (e.g. missing domain/email for naive)

    Conflict semantics:
      * Same `(server_id, protocol)` already running → 409 Conflict
        (per-pair slot lock; different servers / different protocols
        on the same server may run in parallel).

    The job's runner (closure built below) wraps:
      * `core.ssh.exec_remote_script_streaming` — pumps each line
        into the JobManager buffer + WS subscribers
      * URI parse (`core.deploy.extract_uri` + `core.uri_parser.parse_uri`)
      * Node row creation
      * ServerDeployment upsert

    On runner exit, JobManager.persists final status:
      * `succeeded` — script exit 0, URI parsed, Node created
      * `succeeded` w/ `result.status="deployed_no_uri"` — script exit 0,
        no URI line in stdout (admin must add Node manually)
      * `failed` — non-zero exit / SSH error / timeout
      * `cancelled` — operator-issued cancel (remote script keeps
        running on VPS; we just stop pumping its output locally)
    """
    from app.core.deploy import build_plan, SUPPORTED_PROTOCOLS
    from app.core.jobs import job_manager, SlotBusy

    server = await _get_server_or_404(server_id, session)

    # Snapshot server fields BEFORE we hand off to the background runner.
    # The session passed via Depends(get_session) is request-scoped —
    # it'll be closed by FastAPI before the runner finishes. The runner
    # opens its OWN session via AsyncSession(get_async_engine()).
    # Snapshotting also avoids the post-commit MissingGreenlet trap (see
    # v1.2.7 self-heal fix).
    srv_id = server.id
    srv_name = server.name
    srv_host = server.host
    srv_port = server.port
    srv_user = server.user
    srv_auth_type = server.auth_type
    srv_password = server.password
    srv_private_key = server.private_key
    srv_passphrase = server.passphrase

    if body.protocol not in SUPPORTED_PROTOCOLS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported protocol {body.protocol!r}; "
                f"expected one of {SUPPORTED_PROTOCOLS}"
            ),
        )

    # 443-slot mutual exclusion (since v1.3.0-beta.7).
    # NaiveProxy's Caddy and x-ui-pro's nginx both bind :443/tcp on the
    # VPS. Bare-mode x-ui (no domain) runs on a random high port and is
    # slot-orthogonal — it can coexist with naive. WireGuard is UDP-
    # only and never conflicts. So the guard fires only when BOTH the
    # candidate and the existing deployment claim :443.
    def _binds_443(protocol: str, config: dict | None) -> bool:
        if protocol == "naive":
            return True
        if protocol == "xui":
            # xui-pro mode is "domain is set". Bare-mode = empty domain.
            return bool((config or {}).get("domain"))
        return False

    if _binds_443(body.protocol, body.config or {}):
        existing = (await session.exec(
            select(ServerDeployment)
            .where(ServerDeployment.server_id == server_id)
            .where(ServerDeployment.protocol.in_({"naive", "xui"}))
            .where(ServerDeployment.status == "deployed")
        )).all()
        for d in existing:
            if d.protocol == body.protocol:
                continue
            if _binds_443(d.protocol, d.config or {}):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Server already has {d.protocol!r} deployed "
                        f"which binds :443. Uninstall it before deploying "
                        f"{body.protocol!r} — naive (Caddy) and x-ui-pro "
                        f"(nginx) can't coexist on the same VPS. "
                        f"Bare-mode x-ui (no domain) would be fine."
                    ),
                )

    # Only one x-ui panel per server. Re-running the installer
    # rotates panel creds + API token, orphaning the stored XuiServer
    # row (and any chain that references it). Mode-switching (bare ⇄
    # pro) goes through uninstall + fresh install.
    if body.protocol == "xui":
        existing_xui = (await session.exec(
            select(ServerDeployment)
            .where(ServerDeployment.server_id == server_id)
            .where(ServerDeployment.protocol == "xui")
            .where(ServerDeployment.status == "deployed")
        )).first()
        if existing_xui is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Server already has x-ui deployed. Uninstall it "
                    "first to switch modes (bare ⇄ pro) or reinstall."
                ),
            )

    # Pre-flight: build the plan now so a malformed config (missing
    # domain/email, etc.) returns 400 synchronously instead of dying
    # inside an async job 200ms later.
    try:
        plan = build_plan(body.protocol, body.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        # The setup-*.sh script went missing from the install — server
        # bug, not user input.
        raise HTTPException(status_code=500, detail=f"Install script missing: {exc}")

    # If the user picked a custom-uploaded template, pull the archive
    # bytes out of /app/data so the runner can SFTP them to the VPS
    # alongside the script. We resolve this synchronously at deploy-
    # plan time (not inside the async runner) so a deleted-since-pick
    # template id surfaces as 400 immediately rather than failing
    # the WS-streamed deploy 200ms in. Returns None for built-in
    # ids → no extra_files needed.
    extra_files: Optional[dict[str, bytes]] = None
    template_id_for_deploy = body.config.get("template_id") if body.protocol == "naive" else None
    if template_id_for_deploy:
        from app.core.templates import get_template
        from app.core.custom_templates import get_archive_bytes
        tpl = get_template(template_id_for_deploy)
        if tpl is not None and tpl.kind == "custom":
            archive = get_archive_bytes(template_id_for_deploy)
            if archive is None:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Custom template {template_id_for_deploy!r} no "
                        "longer exists on this PiTun (was it deleted?). "
                        "Pick a different cover or re-upload."
                    ),
                )
            # Path matches what `core.templates.resolve_to_env` emits
            # in `TEMPLATE_LOCAL_ARCHIVE`. Keep them in lockstep.
            extra_files = {"/tmp/pitun-template.zip": archive}

    # Closures over plan + creds. The runner is the sole place that
    # touches SSH from now on; JobManager doesn't know about ssh.py.
    async def runner(job_id: str, on_line):
        from app.core.ssh import exec_remote_script_streaming
        from app.core.uri_parser import parse_uri
        from app.core.deploy import extract_uri, MULTI_CLIENT_PROTOCOLS

        async def deployment_line(kind: str, line: str) -> None:
            # The runner needs the final URI in stdout. The live console and
            # persisted job tail must never include its embedded password.
            if body.protocol == "naive":
                if "naive+https://" in line or line.lstrip().startswith(("URI=", "Password:")):
                    return
                password = plan.env.get("NAIVE_PASS")
                if password:
                    line = line.replace(password, "***")
            await on_line(kind, line)

        result = await exec_remote_script_streaming(
            host=srv_host,
            port=srv_port,
            username=srv_user,
            password=srv_password if srv_auth_type == "password" else None,
            private_key=srv_private_key if srv_auth_type == "key" else None,
            passphrase=srv_passphrase if srv_auth_type == "key" else None,
            script_content=plan.script_content,
            env=plan.env,
            on_line=deployment_line,
            extra_files=extra_files,
            direct=direct,
        )

        parsed_uri: Optional[str] = None
        new_node_id: Optional[int] = None
        new_client_id: Optional[int] = None
        new_xui_server_id: Optional[int] = None
        final_status = "failed"

        is_multi_client = body.protocol in MULTI_CLIENT_PROTOCOLS
        is_panel = body.protocol == "xui"

        if result.ok and is_panel:
            # ── Panel path (xui) — URI carries panel creds, not a Node.
            # Parse via xui_uri.parse_xui_uri (separate registry from
            # uri_parser.py which is per-Node) and upsert a XuiServer
            # row. Inbound + client lifecycle from here on goes through
            # the Bearer API in app/api/xui.py.
            from app.core.xui_uri import parse_xui_uri
            from app.models import XuiServer
            parsed_uri = extract_uri(result.stdout, body.protocol)
            xui_cfg = parse_xui_uri(parsed_uri) if parsed_uri else None
            if xui_cfg is not None:
                now = datetime.now(timezone.utc)
                async with AsyncSession(get_async_engine()) as s:
                    existing_xs = (await s.exec(
                        select(XuiServer).where(XuiServer.server_id == srv_id),
                    )).first()
                    if existing_xs is not None:
                        existing_xs.api_token = xui_cfg.api_token
                        existing_xs.panel_user = xui_cfg.panel_user
                        existing_xs.panel_pass = xui_cfg.panel_pass
                        existing_xs.panel_port = xui_cfg.port
                        existing_xs.panel_basepath = xui_cfg.basepath
                        existing_xs.domain = xui_cfg.domain
                        existing_xs.mode = xui_cfg.mode
                        existing_xs.last_check = now
                        existing_xs.last_check_error = None
                        existing_xs.updated_at = now
                        s.add(existing_xs)
                        await s.flush()
                        new_xui_server_id = existing_xs.id
                    else:
                        xs = XuiServer(
                            server_id=srv_id,
                            api_token=xui_cfg.api_token,
                            panel_user=xui_cfg.panel_user,
                            panel_pass=xui_cfg.panel_pass,
                            panel_port=xui_cfg.port,
                            panel_basepath=xui_cfg.basepath,
                            domain=xui_cfg.domain,
                            mode=xui_cfg.mode,
                            last_check=now,
                        )
                        s.add(xs)
                        await s.flush()
                        new_xui_server_id = xs.id
                    await s.commit()
                    from app.api.system import refresh_panel_bypass
                    await refresh_panel_bypass(s)

                # A fresh panel runs on xray's defaults, where `connIdle`
                # kills an idle pooled connection after 5 minutes and the
                # half-close timers cut streaming responses. Set our
                # timeouts now so a newly deployed server doesn't
                # reintroduce the problem every time. Best-effort: this
                # must never fail an install that otherwise succeeded.
                try:
                    # Function-level imports: `api.xui` owns the base-URL
                    # composition (bare vs xui-pro differ), and importing
                    # it at module scope would close a router cycle.
                    from app.api.system import _load_settings_map
                    from app.api.xui import _api_base_url
                    from app.core.xui_policy import apply_policy_to_panel

                    async with AsyncSession(get_async_engine()) as s:
                        xs_row = await s.get(XuiServer, new_xui_server_id)
                        srv_row = await s.get(Server, srv_id)
                        base_url = (
                            _api_base_url(xs_row, srv_row)
                            if xs_row and srv_row else None
                        )
                        # Operator-tuned values, not the built-in
                        # recommendations: otherwise every new deploy lands
                        # on a different policy than the rest of the fleet
                        # and the next "apply to all" silently rewrites it.
                        settings_map = await _load_settings_map(s)
                    if base_url is None:
                        raise RuntimeError("panel row vanished after commit")

                    policy_res = await apply_policy_to_panel(
                        base_url=base_url,
                        api_token=xui_cfg.api_token,
                        panel_user=xui_cfg.panel_user,
                        panel_pass=xui_cfg.panel_pass,
                        settings_map=settings_map,
                    )
                    logger.info(
                        "Deploy: xray policy on panel %s — %s",
                        new_xui_server_id, policy_res.detail,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Deploy: could not apply xray policy to panel %s: %s — "
                        "apply it manually from the X-ui page",
                        new_xui_server_id, exc,
                    )
                final_status = "deployed"
            else:
                final_status = "deployed_no_uri"
        elif result.ok:
            parsed_uri = extract_uri(result.stdout, body.protocol)
            if parsed_uri:
                node_dict = parse_uri(parsed_uri)
                if node_dict:
                    # ── Single-client path (naive, …) ───────────────────
                    # Result of deploy = one Node directly. Same flow
                    # as v1.3.0-beta.3 and earlier.
                    if not is_multi_client:
                        async with AsyncSession(get_async_engine()) as s:
                            node = Node(**{
                                k: v for k, v in node_dict.items() if hasattr(Node, k)
                            })
                            node.server_id = srv_id  # link to source Server
                            s.add(node)
                            await s.flush()
                            new_node_id = node.id
                            await s.commit()
                            if body.protocol == "naive":
                                await _start_deployed_naive_node(node, s)
                        final_status = "deployed"
                    else:
                        # ── Multi-client path (wireguard) ───────────────
                        # Result of deploy = one DeploymentClient row,
                        # NOT a Node. Admin clicks "Export to Node" later
                        # to actually route traffic through this peer.
                        # The rest of the WG client lifecycle (add more,
                        # remove, sync) goes through
                        # /servers/{id}/deployments/wireguard/clients
                        # endpoints (see api/server_clients.py).
                        from app.models import DeploymentClient
                        client_name = plan.env.get("CLIENT_NAME") or "client"
                        # Pull the inline INI conf from script stdout
                        # so future "Download conf" works without
                        # re-asking the server.
                        from app.api.server_clients import (
                            _extract_inline_conf, _parse_ini_field,
                        )
                        inline_conf = _extract_inline_conf(
                            result.stdout, client_name
                        )
                        async with AsyncSession(get_async_engine()) as s:
                            # Need the deployment row first — create it
                            # if missing, then attach the client.
                            existing_dep = (await s.exec(
                                select(ServerDeployment)
                                .where(ServerDeployment.server_id == srv_id)
                                .where(ServerDeployment.protocol == body.protocol)
                            )).first()
                            # WG-specific config: server-level state
                            # (port, network, DNS, optional outbound SOCKS)
                            # — peers go to DeploymentClient rows below.
                            wg_dep_config = {
                                "server_port": int(plan.env.get("SERVER_PORT", "51820")),
                                "wg_network_4": plan.env.get("WG_NETWORK_4", "10.66.66.0/24"),
                                "wg_network_6": plan.env.get("WG_NETWORK_6", "fd42:42:42::/64"),
                                "dns_1": plan.env.get("DNS_1", "1.1.1.1"),
                                "dns_2": plan.env.get("DNS_2", "1.0.0.1"),
                                "allowed_ips": plan.env.get("ALLOWED_IPS", "0.0.0.0/0,::/0"),
                            }
                            socks_host = plan.env.get("SOCKS_HOST")
                            if socks_host:
                                wg_dep_config["outbound_socks"] = {
                                    "host": socks_host,
                                    "port": int(plan.env.get("SOCKS_PORT", "1080")),
                                    "username": plan.env.get("SOCKS_USER", ""),
                                    "password": plan.env.get("SOCKS_PASS", ""),
                                    "udp": plan.env.get("SOCKS_UDP", "no") == "yes",
                                }
                            if not existing_dep:
                                existing_dep = ServerDeployment(
                                    server_id=srv_id,
                                    protocol=body.protocol,
                                    config_json=json.dumps(wg_dep_config),
                                    status="deployed",
                                )
                                s.add(existing_dep)
                                await s.flush()
                            else:
                                # Redeploy: refresh server-level config so
                                # outbound-SOCKS state does not go stale.
                                existing_dep.config_json = json.dumps(wg_dep_config)
                                existing_dep.status = "deployed"
                                existing_dep.updated_at = datetime.now(timezone.utc)
                                s.add(existing_dep)
                                await s.flush()
                            client = DeploymentClient(
                                deployment_id=existing_dep.id,
                                name=client_name,
                                wg_private_key=node_dict.get("wg_private_key"),
                                wg_public_key=node_dict.get("wg_public_key"),
                                wg_preshared_key=node_dict.get("wg_preshared_key"),
                                wg_endpoint=node_dict.get("wg_endpoint"),
                                wg_mtu=node_dict.get("wg_mtu", 1420),
                                wg_local_address=node_dict.get("wg_local_address"),
                                dns_servers=_parse_ini_field(inline_conf, "DNS"),
                                allowed_ips=_parse_ini_field(inline_conf, "AllowedIPs"),
                                config_json=(
                                    json.dumps({"client_conf_ini": inline_conf})
                                    if inline_conf else None
                                ),
                                status="available",
                                last_synced_at=datetime.now(timezone.utc),
                            )
                            s.add(client)
                            await s.flush()
                            new_client_id = client.id
                            await s.commit()
                        final_status = "deployed"  # client landed
                else:
                    final_status = "deployed_no_uri"
            else:
                final_status = "deployed_no_uri"

        # Upsert ServerDeployment in a fresh session — for naive / xui;
        # WG already created/looked-up the row above.
        now = datetime.now(timezone.utc)
        if not is_multi_client:
            if body.protocol == "xui":
                # Panel deploy: track domain + mode here for the UI
                # badge. The Bearer token + creds live on the
                # XuiServer row, not duplicated in this config.
                deployment_config = {
                    "domain": plan.env.get("DOMAIN") or None,
                    "mode": "xui-pro" if plan.env.get("DOMAIN") else "bare",
                    "xui_server_id": new_xui_server_id,
                }
            else:
                deployment_config = {
                    "domain": plan.env.get("DOMAIN"),
                    "email": plan.env.get("EMAIL"),
                    "naive_user": plan.env.get("NAIVE_USER"),
                    # naive_pass intentionally omitted (CWE-312 — it's already
                    # on the Node URI; no need to duplicate plain-text)
                }
            deployment_config_json = json.dumps(deployment_config)

            async with AsyncSession(get_async_engine()) as s:
                existing_dep = (await s.exec(
                    select(ServerDeployment)
                    .where(ServerDeployment.server_id == srv_id)
                    .where(ServerDeployment.protocol == body.protocol)
                )).first()

                # The candidate did not replace the live Caddy. Keep the
                # last successful deployment (including its :443 claim).
                if (body.protocol == "naive" and not result.ok and existing_dep
                        and existing_dep.status == "deployed"):
                    deployment_id = existing_dep.id
                elif existing_dep:
                    existing_dep.config_json = deployment_config_json
                    existing_dep.status = final_status
                    existing_dep.updated_at = now
                    if new_node_id is not None:
                        existing_dep.last_node_id = new_node_id
                    s.add(existing_dep)
                    await s.flush()
                    deployment_id = existing_dep.id
                else:
                    new_dep = ServerDeployment(
                        server_id=srv_id,
                        protocol=body.protocol,
                        config_json=deployment_config_json,
                        status=final_status,
                        last_node_id=new_node_id,
                    )
                    s.add(new_dep)
                    await s.flush()
                    deployment_id = new_dep.id
                await s.commit()
        else:
            # WG: deployment row already created above. Re-fetch its id.
            async with AsyncSession(get_async_engine()) as s:
                existing_dep = (await s.exec(
                    select(ServerDeployment)
                    .where(ServerDeployment.server_id == srv_id)
                    .where(ServerDeployment.protocol == body.protocol)
                )).first()
                deployment_id = existing_dep.id if existing_dep else None
                # On failed runs we still want a deployment row to
                # surface the failure in the UI badge, even if no
                # client landed.
                if existing_dep is None:
                    new_dep = ServerDeployment(
                        server_id=srv_id,
                        protocol=body.protocol,
                        config_json="{}",
                        status=final_status,
                        last_node_id=None,
                    )
                    s.add(new_dep)
                    await s.flush()
                    deployment_id = new_dep.id
                    await s.commit()
                elif final_status != "deployed":
                    existing_dep.status = final_status
                    existing_dep.updated_at = now
                    s.add(existing_dep)
                    await s.commit()

        # SSH port follow-up: if the install script moved sshd onto a
        # different port AND the deploy ran clean, update Server.port so
        # subsequent SSH connections from PiTun (uninstall, WG add-client,
        # etc.) go to the new port. We only persist on `result.ok` —
        # if the script crashed mid-run the port change may or may not
        # have applied, and the human is safer with the old port still
        # remembered (they can re-test, port-tweak in the UI, etc.).
        applied_ssh_port = plan.env.get("SSH_PORT", "")
        if applied_ssh_port and result.ok:
            try:
                new_port = int(applied_ssh_port)
            except ValueError:
                new_port = 0
            if 1 <= new_port <= 65535:
                async with AsyncSession(get_async_engine()) as s:
                    srv_row = await s.get(Server, srv_id)
                    if srv_row is not None and srv_row.port != new_port:
                        srv_row.port = new_port
                        s.add(srv_row)
                        await s.commit()
                        logger.info(
                            "Server id=%s SSH port updated to %s after deploy",
                            srv_id, new_port,
                        )

        if not result.ok:
            # Surface the runner-level failure so the operator can grep
            # logs by server_id without parsing job rows. CWE-209/532
            # sanitised: stdout/stderr are already capped + the secret
            # never goes through error.
            logger.warning(
                "Auto-deploy failed: server_id=%d protocol=%s exit=%d error=%r",
                srv_id, body.protocol, result.exit_code, result.error,
            )
            # Returning a non-empty result dict (rather than raising)
            # keeps the Job in "succeeded" status with the failure
            # captured inside `result.status`. Choice: failed-deploy
            # is part of the deploy lifecycle, not a JobManager-level
            # crash. Frontend reads `result.status` to render the
            # actual outcome. SSH errors / runner crashes still
            # propagate as exceptions → JobManager flags `failed`.

        # Result returned to JobManager — written to Job.result_json
        # and surfaced via JobRead.result on the API. Frontend uses
        # `result.node_id` (single-client) or `result.client_id`
        # (multi-client) for the post-deploy affordance; `result.status`
        # distinguishes deployed vs deployed_no_uri vs failed.
        return {
            "deployment_id": deployment_id,
            "node_id": new_node_id,           # single-client only
            "client_id": new_client_id,       # multi-client (WG) only
            "status": final_status,
            "exit_code": result.exit_code,
            "duration_sec": result.duration_sec,
            "parsed_uri": None if body.protocol == "naive" else parsed_uri,
            "error": result.error,
            "connect_latency_ms": result.connect_latency_ms,
        }

    try:
        job_id = await job_manager.start_deploy(
            server_id=srv_id,
            server_name=srv_name,
            protocol=body.protocol,
            config={k: v for k, v in body.config.items() if k != "naive_pass"},
            runner=runner,
        )
    except SlotBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    return DeployJobAccepted(
        job_id=job_id,
        server_id=srv_id,
        protocol=body.protocol,
    )


@router.post("/{server_id:int}/uninstall/{protocol}", response_model=DeployJobAccepted, status_code=202)
async def uninstall_server(
    server_id: int,
    protocol: str,
    direct: bool = False,
    session: AsyncSession = Depends(get_session),
):
    """Wipe the server-side state for `protocol` on `server_id` over
    SSH (since v1.3.0-beta.6).

    Symmetric to `POST /servers/{id}/deploy` — same JobManager + WS
    streaming infrastructure, same per-(server,protocol) slot lock,
    same 202 + job_id contract. The runner uploads
    `scripts/uninstall-<protocol>-server.sh` via SFTP and runs it
    with `YES=1` so the interactive confirm prompt is auto-accepted.

    On success, the matching `ServerDeployment` row is deleted (the
    install-side state is gone, the PiTun-side metadata becomes
    stale → drop it). For WG, all `DeploymentClient` rows for the
    deployment cascade-delete via the FK; any `Node`s exported from
    those clients are kept but flagged `client_orphan=True` (same
    semantics as the explicit "Remove client" flow).

    Conflict semantics: same slot-lock as deploy — running an
    uninstall while a deploy is in flight (or vice-versa) on the
    same `(server, protocol)` returns 409.
    """
    from app.core.deploy import load_uninstall_script
    from app.core.jobs import job_manager, SlotBusy
    from app.models import DeploymentClient, Node, ServerDeployment

    server = await _get_server_or_404(server_id, session)

    # Same snapshot trick as deploy — request session is closed once
    # FastAPI returns 202; the runner needs a clean copy of the
    # creds + identifiers.
    srv_id = server.id
    srv_name = server.name
    srv_host = server.host
    srv_port = server.port
    srv_user = server.user
    srv_auth_type = server.auth_type
    srv_password = server.password
    srv_private_key = server.private_key
    srv_passphrase = server.passphrase

    # Pre-flight: verify protocol + script exists. Sync 400 / 500
    # before spawning a job.
    try:
        script_content = load_uninstall_script(protocol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Uninstall script for protocol={protocol!r} is missing "
                f"from this PiTun install: {exc}. Check `scripts/`."
            ),
        )

    async def runner(_job_id: str, on_line):
        # Fresh session for the runner's own DB writes (same pattern
        # as deploy). The outer request session is gone by the time
        # this awaits.
        from app.core.ssh import exec_remote_script_streaming

        result = await exec_remote_script_streaming(
            host=srv_host,
            port=srv_port,
            username=srv_user,
            password=srv_password if srv_auth_type == "password" else None,
            private_key=srv_private_key if srv_auth_type == "key" else None,
            passphrase=srv_passphrase if srv_auth_type == "key" else None,
            script_content=script_content,
            env={"YES": "1"},  # non-interactive: skip confirm prompt
            timeout=300.0,     # 5 min hard cap; uninstall is fast
            on_line=on_line,
            direct=direct,
        )

        # Whether the script's exit code says "ok" or not, drop the
        # PiTun-side ServerDeployment row when the script reported
        # final-state cleanup. The script is idempotent — re-runs on
        # already-clean systems also exit 0. Keep the deploy row only
        # if the SSH invocation itself failed (so the user can retry
        # without losing config).
        deployment_id_for_log: Optional[int] = None
        if result.ok:
            async with AsyncSession(get_async_engine()) as runner_session:
                dep = (await runner_session.exec(
                    select(ServerDeployment)
                    .where(ServerDeployment.server_id == srv_id)
                    .where(ServerDeployment.protocol == protocol)
                )).first()
                if dep is not None:
                    deployment_id_for_log = dep.id
                    # WG: orphan exported Nodes (`client_orphan=True`)
                    # before deleting the DC rows + the deployment.
                    # Mirrors `api/server_clients.remove_client`.
                    if protocol == "wireguard":
                        dcs = (await runner_session.exec(
                            select(DeploymentClient)
                            .where(DeploymentClient.deployment_id == dep.id)
                        )).all()
                        dc_ids = [dc.id for dc in dcs if dc.id is not None]
                        if dc_ids:
                            orphan_nodes = (await runner_session.exec(
                                select(Node).where(
                                    Node.from_deployment_client_id.in_(dc_ids)  # type: ignore[attr-defined]
                                )
                            )).all()
                            for n in orphan_nodes:
                                n.client_orphan = True
                                runner_session.add(n)
                    # FK on DeploymentClient cascades on deployment
                    # delete (migration 012). Naive's last_node_id
                    # back-reference doesn't cascade — the Node row
                    # stays, just the deployment row goes.
                    await runner_session.delete(dep)
                    await runner_session.commit()
                    await on_line(
                        "stdout",
                        f"[pitun] Removed ServerDeployment row #{deployment_id_for_log}.",
                    )

                # xui: also drop the XuiServer side-table row (which
                # cascades XuiClient rows + any chain rows that
                # referenced this panel). Not tied to ServerDeployment
                # — XuiServer.server_id → Server.id is the only FK
                # — so removing the deployment row alone leaves the
                # panel "registered but unreachable" in PiTun, which
                # is exactly the bug the user hit ("removed but still
                # showing in X-ui sidebar").
                if protocol == "xui":
                    from app.models import (
                        XuiServer,
                        XuiClient as XuiClientModel,
                        ProxyChain,
                        ChainChannel,
                        ChainClient,
                        ChainClientChannel,
                        Node,
                    )
                    from app.core.xui_chain import orchestrate_delete
                    xs = (await runner_session.exec(
                        select(XuiServer)
                        .where(XuiServer.server_id == srv_id)
                    )).first()
                    if xs is not None:
                        xs_id = xs.id
                        # Collect every exported Node row tied to this
                        # panel BEFORE we tear chains down. The FK from
                        # XuiClient / ChainClientChannel to Node is
                        # ON DELETE SET NULL (reverse-only), so a panel
                        # uninstall would otherwise leave orphan Node
                        # entries in /nodes that can never authenticate
                        # (their UUIDs are gone with the VPS).
                        orphan_node_ids: set[int] = set()
                        # 1. Inbound clients exported via X-ui page.
                        xui_clients = (await runner_session.exec(
                            select(XuiClientModel)
                            .where(XuiClientModel.xui_server_id == xs_id)
                            .where(XuiClientModel.exported_node_id.is_not(None))
                        )).all()
                        for c in xui_clients:
                            if c.exported_node_id:
                                orphan_node_ids.add(c.exported_node_id)
                        # 2. Chain clients exported via the Chains tab.
                        chains = list((await runner_session.exec(
                            select(ProxyChain)
                            .where(
                                (ProxyChain.exit_xui_server_id == xs_id)
                                | (ProxyChain.relay_xui_server_id == xs_id)
                            )
                        )).all())
                        for ch in chains:
                            pairs = (await runner_session.exec(
                                select(ChainClientChannel)
                                .join(
                                    ChainClient,
                                    ChainClient.id == ChainClientChannel.chain_client_id,
                                )
                                .where(ChainClient.chain_id == ch.id)
                                .where(ChainClientChannel.exported_node_id.is_not(None))
                            )).all()
                            for pair in pairs:
                                if pair.exported_node_id:
                                    orphan_node_ids.add(pair.exported_node_id)
                        for nid in orphan_node_ids:
                            node_row = await runner_session.get(Node, nid)
                            if node_row is not None:
                                await runner_session.delete(node_row)
                        if orphan_node_ids:
                            await runner_session.commit()
                            await on_line(
                                "stdout",
                                f"[pitun] Cascade-removed {len(orphan_node_ids)} "
                                "orphan Node row(s) tied to the panel.",
                            )

                        # 3. Tear every chain down via the orchestrator
                        # BEFORE deleting the XuiServer row. The
                        # orchestrator deletes panel-side inbounds on
                        # BOTH sides and rebuilds the relay template,
                        # so the SURVIVING peer panel (the one we're
                        # not uninstalling) gets its leftover chain
                        # inbounds cleaned. The disappearing panel
                        # fails silently (best-effort try/except in
                        # orchestrate_delete) — which is exactly what
                        # we want, since its VPS is being wiped anyway.
                        # Without this step the relay would still serve
                        # the chain inbound until the operator notices,
                        # and the exit panel would carry orphan exit
                        # inbounds matching deleted chains.
                        for ch in chains:
                            channels = list((await runner_session.exec(
                                select(ChainChannel)
                                .where(ChainChannel.chain_id == ch.id)
                            )).all())
                            try:
                                await orchestrate_delete(
                                    chain=ch, channels=channels,
                                    session=runner_session,
                                )
                            except Exception as exc:  # noqa: BLE001
                                logger.warning(
                                    "uninstall_xui: orchestrate_delete chain=%s "
                                    "failed: %s — DB rows will be cascaded by the "
                                    "XuiServer delete below",
                                    ch.id, exc,
                                )
                        if chains:
                            await on_line(
                                "stdout",
                                f"[pitun] Tore down {len(chains)} chain(s) — "
                                "removed inbounds on the peer panel.",
                            )

                        await runner_session.delete(xs)
                        await runner_session.commit()
                        await on_line(
                            "stdout",
                            f"[pitun] Removed XuiServer row #{xs_id} "
                            "(panel + clients + chain refs cascaded).",
                        )

        return {
            "deployment_id": deployment_id_for_log,
            "node_id": None,
            "client_id": None,
            "status": "uninstalled" if result.ok else "failed",
            "exit_code": result.exit_code,
            "duration_sec": result.duration_sec,
            "parsed_uri": None,
            "error": result.error,
            "connect_latency_ms": result.connect_latency_ms,
        }

    try:
        job_id = await job_manager.start_deploy(
            server_id=srv_id,
            server_name=srv_name,
            protocol=protocol,
            config={"action": "uninstall"},
            runner=runner,
            kind="uninstall",
        )
    except SlotBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    return DeployJobAccepted(
        job_id=job_id,
        server_id=srv_id,
        protocol=protocol,
    )


@router.post("/test-all", response_model=ServerTestAllResult)
async def test_all_servers(session: AsyncSession = Depends(get_session)):
    """Run the SSH probe against every server in parallel.

    Each probe gets its own short connect timeout (~8s) so a dead server
    doesn't drag the request past ~10s total. Probes are awaited via
    gather; we re-use the same session sequentially when persisting
    results to keep things simple (SQLite write-serialised anyway).
    """
    rows = (await session.exec(select(Server).order_by(Server.id))).all()

    async def _run(s: Server):
        # Open a fresh probe — but persist via the outer session in order,
        # below, to avoid concurrent SQLite writes.
        return s, await test_ssh_connection(
            host=s.host,
            port=s.port,
            username=s.user,
            password=s.password if s.auth_type == "password" else None,
            private_key=s.private_key if s.auth_type == "key" else None,
            passphrase=s.passphrase if s.auth_type == "key" else None,
        )

    probed = await asyncio.gather(*[_run(s) for s in rows], return_exceptions=False)

    # Build result objects up front (snapshot ids before commit expires
    # attributes — same reason as _probe_one).
    results: List[ServerTestResult] = []
    now = datetime.now(timezone.utc)
    for server, ssh in probed:
        results.append(ServerTestResult(
            server_id=server.id,
            ok=ssh.ok,
            latency_ms=ssh.latency_ms,
            error=ssh.error,
            remote_info=ssh.remote_info,
        ))
        server.status = "online" if ssh.ok else "offline"
        server.last_check = now
        server.last_check_error = None if ssh.ok else (ssh.error or "unknown error")
        server.latency_ms = ssh.latency_ms if ssh.ok else None
        session.add(server)
    await session.commit()
    return ServerTestAllResult(results=results)


# ── Naive install-script generator ───────────────────────────────────────────
#
# The user pastes their domain + email and we emit a self-contained bash
# one-liner that fetches `scripts/setup-naive-server.sh` from the public
# repo and runs it with the right env vars pre-filled. Nothing is sent
# over SSH — the user copies the script and runs it on their VPS
# themselves. This is the "I don't want to give PiTun my SSH key" path.
#
# Two endpoints share the underlying generator:
#   - `/servers/{id}/naive-install-script` — script tagged with the
#     specific server's name/id (more useful when the user has registered
#     the VPS in PiTun ahead of time).
#   - `/scripts/naive-install` (in `app/api/scripts.py`) — server-agnostic
#     version available even when no servers exist yet. Same body shape,
#     just a generic header.
#
# `build_naive_install_script` is the only place that knows the script's
# layout, so the two endpoints stay in lock-step automatically.


def build_naive_install_script(
    *,
    domain: str,
    email: str,
    naive_user: Optional[str] = None,
    naive_pass: Optional[str] = None,
    server_label: Optional[str] = None,
    suggested_filename: str = "naive-install.sh",
    template_id: Optional[str] = None,
    install_php: bool = False,
    ssh_port: Optional[int] = None,
) -> str:
    """Render the bash bootstrap that fetches setup-naive-server.sh from
    the PiTun repo and runs it with credentials pre-filled.

    `server_label` is woven into the header comment when given (typically
    `"<server.name> (id=<id>)"`). Skipped for the manual endpoint where
    the user hasn't registered a server yet.
    """
    user = naive_user or "pitun"
    pwd = naive_pass or secrets.token_urlsafe(24)
    label_line = (
        f"# PiTun — NaiveProxy install bootstrap for server '{server_label}'\n"
        if server_label
        else "# PiTun — NaiveProxy install bootstrap (manual / unregistered server)\n"
    )

    # shlex.quote everything user-controlled so a malicious or just messy
    # value can't break out of the env-var assignment. This is defence in
    # depth — admin trust boundary already gates this endpoint, but it
    # keeps the generated script well-formed even if someone pastes weird
    # characters into the form.
    # Resolve the optional decoy-template id to a single env line
    # so the generated script doesn't carry empty / commented vars
    # for the unselected mode. See `core.templates.resolve_to_env`
    # for which env var each template kind maps to.
    from app.core.templates import resolve_to_env as _tpl_env, get_template
    template_env_lines = "\n".join(
        f"export {k}={shlex.quote(v)}" for k, v in _tpl_env(template_id).items()
    )

    # Mirror `build_naive_env`'s rule: a template with `requires_php=True`
    # forces INSTALL_PHP=yes regardless of the explicit flag, so the
    # downloaded script never silently deploys a PHP-needing decoy onto
    # a static-only Caddy.
    php_required_by_template = False
    if template_id:
        tpl = get_template(template_id)
        if tpl is not None and getattr(tpl, "requires_php", False):
            php_required_by_template = True
    install_php_value = "yes" if (install_php or php_required_by_template) else "no"

    # SSH port — empty string when unset / invalid; setup-naive-server.sh
    # treats empty as no-op so this is safe to always export.
    ssh_port_value = ""
    if ssh_port is not None:
        try:
            n = int(ssh_port)
            if 1 <= n <= 65535 and n != 22:
                ssh_port_value = str(n)
        except (TypeError, ValueError):
            pass

    return f"""#!/usr/bin/env bash
{label_line}# Generated {datetime.now(timezone.utc).isoformat(timespec='seconds')}.
#
# Run on the target VPS as root:
#
#   sudo bash {suggested_filename}
#
# What it does:
#   1. Fetches scripts/setup-naive-server.sh from the PiTun repo
#   2. Runs it with the credentials pre-filled
#   3. Prints the naive+https:// URI to import into PiTun -> Nodes
#
# Re-run safe: setup-naive-server.sh is idempotent for the package install
# step; on a domain mismatch or port-in-use it will abort instead of
# corrupting state.

set -euo pipefail

export DOMAIN={shlex.quote(domain)}
export EMAIL={shlex.quote(email)}
export NAIVE_USER={shlex.quote(user)}
export NAIVE_PASS={shlex.quote(pwd)}
export INSTALL_PHP={shlex.quote(install_php_value)}
export SSH_PORT={shlex.quote(ssh_port_value)}
{template_env_lines}

curl -fsSL https://raw.githubusercontent.com/DaveBugg/PiTun/master/scripts/setup-naive-server.sh \\
  | sudo -E bash
"""


@router.get("/{server_id:int}/naive-install-script", response_class=PlainTextResponse)
async def naive_install_script(
    server_id: int,
    domain: str = Query(..., description="DNS A-record pointing at the VPS"),
    email: str = Query(..., description="Let's Encrypt registration email"),
    naive_user: Optional[str] = Query(None, description="Defaults to 'pitun'"),
    naive_pass: Optional[str] = Query(None, description="Auto-generated if absent"),
    template_id: Optional[str] = Query(None, description="Decoy template id (see /api/templates)"),
    install_php: bool = Query(False, description="Provision hardened php-fpm for dynamic decoys"),
    ssh_port: Optional[int] = Query(None, description="Move SSH listener to this port (1-65535, 22=no-op)"),
    session: AsyncSession = Depends(get_session),
):
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    filename = f"naive-install-{server.id}.sh"
    script = build_naive_install_script(
        domain=domain,
        email=email,
        naive_user=naive_user,
        naive_pass=naive_pass,
        server_label=f"{server.name} (id={server.id})",
        suggested_filename=filename,
        template_id=template_id,
        install_php=install_php,
        ssh_port=ssh_port,
    )
    return PlainTextResponse(
        content=script,
        media_type="text/x-shellscript",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── WireGuard manual-install bootstrap (since v1.3.0-beta.5) ────────────────
#
# Sister to `build_naive_install_script` for users who don't want to give
# PiTun their SSH key. Wraps `scripts/setup-wireguard-server.sh` (env-var
# driven, sub-command dispatched) with the right exports baked in for
# the `install` sub-command, which bootstraps the server AND adds the
# first peer in one go. Subsequent peer add/remove still happens via the
# Clients modal (which talks to the server over SSH) — we don't ship a
# separate "add a single client" manual script because it's only useful
# in the no-SSH world, and in that world the user can re-run this same
# install script with a different `CLIENT_NAME` (the script is idempotent
# on already-installed wg-quick + only adds the new peer).


def build_wireguard_install_script(
    *,
    client_name: Optional[str] = None,
    server_port: Optional[int] = None,
    dns_1: Optional[str] = None,
    dns_2: Optional[str] = None,
    allowed_ips: Optional[str] = None,
    server_label: Optional[str] = None,
    suggested_filename: str = "wireguard-install.sh",
    ssh_port: Optional[int] = None,
) -> str:
    """Render the bash bootstrap that fetches setup-wireguard-server.sh
    from the PiTun repo and runs it with credentials pre-filled.

    All fields optional — the underlying script has sensible defaults
    (port 51820, networks 10.66.66.0/24 + fd42:42:42::/64, DNS 1.1.1.1
    + 1.0.0.1, AllowedIPs 0.0.0.0/0,::/0). We only export values the
    caller explicitly set, so the user can override later via env vars
    on the command line if they want.
    """
    label_line = (
        f"# PiTun — WireGuard install bootstrap for server '{server_label}'\n"
        if server_label
        else "# PiTun — WireGuard install bootstrap (manual / unregistered server)\n"
    )

    # Build the env-var assignments dynamically so the script doesn't
    # ship empty-string overrides that would shadow the underlying
    # script's defaults. shlex.quote everything user-controlled.
    exports: list[str] = []
    if client_name:
        exports.append(f"export CLIENT_NAME={shlex.quote(client_name)}")
    else:
        exports.append('export CLIENT_NAME="client1"')
    if server_port is not None:
        exports.append(f"export SERVER_PORT={int(server_port)}")
    if dns_1:
        exports.append(f"export DNS_1={shlex.quote(dns_1)}")
    if dns_2:
        exports.append(f"export DNS_2={shlex.quote(dns_2)}")
    if allowed_ips:
        exports.append(f"export ALLOWED_IPS={shlex.quote(allowed_ips)}")
    if ssh_port is not None:
        try:
            n = int(ssh_port)
            if 1 <= n <= 65535 and n != 22:
                exports.append(f"export SSH_PORT={n}")
        except (TypeError, ValueError):
            pass
    # Sub-command dispatch — install bootstraps + adds first peer.
    exports.append('export PITUN_WG_SUBCOMMAND="install"')

    exports_block = "\n".join(exports)

    return f"""#!/usr/bin/env bash
{label_line}# Generated {datetime.now(timezone.utc).isoformat(timespec='seconds')}.
#
# Run on the target VPS as root:
#
#   sudo bash {suggested_filename}
#
# What it does:
#   1. Fetches scripts/setup-wireguard-server.sh from the PiTun repo
#   2. Runs the `install` sub-command — installs wireguard-tools,
#      enables IP forwarding via sysctl, generates the server keypair,
#      writes /etc/wireguard/wg0.conf, enables wg-quick@wg0, and adds
#      the first peer ($CLIENT_NAME).
#   3. Prints `URI=wireguard://...` plus a `PITUN-CLIENT-CONF-BEGIN
#      <name> ... -END <name>` block — copy the latter into a `.conf`
#      file on the device that should connect (or hand the URI to PiTun
#      → Nodes → Import URI).
#
# Re-run safe: setup-wireguard-server.sh skips the bootstrap parts on
# subsequent runs and just adds another peer with the new CLIENT_NAME.

set -euo pipefail

{exports_block}

curl -fsSL https://raw.githubusercontent.com/DaveBugg/PiTun/master/scripts/setup-wireguard-server.sh \\
  -o /tmp/setup-wireguard-server.sh
chmod +x /tmp/setup-wireguard-server.sh
sudo -E bash /tmp/setup-wireguard-server.sh "$PITUN_WG_SUBCOMMAND"
"""


@router.get(
    "/{server_id:int}/wireguard-install-script", response_class=PlainTextResponse
)
async def wireguard_install_script(
    server_id: int,
    client_name: Optional[str] = Query(None, description="First peer name (defaults to 'client1')"),
    server_port: Optional[int] = Query(None, description="UDP port (default 51820)"),
    dns_1: Optional[str] = Query(None, description="Primary DNS for clients (default 1.1.1.1)"),
    dns_2: Optional[str] = Query(None, description="Secondary DNS for clients (default 1.0.0.1)"),
    allowed_ips: Optional[str] = Query(None, description="Default 0.0.0.0/0,::/0"),
    ssh_port: Optional[int] = Query(None, description="Move SSH listener to this port (1-65535, 22=no-op)"),
    session: AsyncSession = Depends(get_session),
):
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    filename = f"wireguard-install-{server.id}.sh"
    script = build_wireguard_install_script(
        client_name=client_name,
        server_port=server_port,
        dns_1=dns_1,
        dns_2=dns_2,
        allowed_ips=allowed_ips,
        server_label=f"{server.name} (id={server.id})",
        suggested_filename=filename,
        ssh_port=ssh_port,
    )
    return PlainTextResponse(
        content=script,
        media_type="text/x-shellscript",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Deployments ──────────────────────────────────────────────────────────────
#
# A "deployment" persists the credentials the user picked when generating
# a per-protocol install script for a Server. Frontend saves before
# downloading the script so:
#   1. Re-opening the modal pre-fills with last values
#   2. Auto-generated naive password isn't lost when the modal closes
#   3. Click "Create Node" instantiates a Node row from the saved values
#
# Keyed by (server_id, protocol) — one plan per protocol per server.
# Re-saving with the same protocol updates the existing row.

def _deployment_to_read(d: ServerDeployment) -> ServerDeploymentRead:
    return ServerDeploymentRead(
        id=d.id,
        server_id=d.server_id,
        protocol=d.protocol,
        config=json.loads(d.config_json) if d.config_json else {},
        status=d.status,
        last_node_id=d.last_node_id,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


async def _get_server_or_404(server_id: int, session: AsyncSession) -> Server:
    server = await session.get(Server, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    return server


@router.get("/{server_id:int}/deployments", response_model=List[ServerDeploymentRead])
async def list_deployments(
    server_id: int, session: AsyncSession = Depends(get_session)
):
    await _get_server_or_404(server_id, session)
    rows = (
        await session.exec(
            select(ServerDeployment)
            .where(ServerDeployment.server_id == server_id)
            .order_by(ServerDeployment.id)
        )
    ).all()
    return [_deployment_to_read(d) for d in rows]


@router.put(
    "/{server_id:int}/deployments/{protocol}",
    response_model=ServerDeploymentRead,
)
async def upsert_deployment(
    server_id: int,
    protocol: str,
    data: ServerDeploymentUpsert,
    session: AsyncSession = Depends(get_session),
):
    """Create-or-update a deployment plan keyed by (server_id, protocol).

    The protocol in the URL path is the canonical key; the body's
    `protocol` field must match (defence in depth — keeps the URL the
    primary identifier).
    """
    if data.protocol != protocol:
        raise HTTPException(
            status_code=400,
            detail=f"path protocol={protocol!r} does not match body protocol={data.protocol!r}",
        )
    await _get_server_or_404(server_id, session)

    existing = (
        await session.exec(
            select(ServerDeployment)
            .where(ServerDeployment.server_id == server_id)
            .where(ServerDeployment.protocol == protocol)
        )
    ).first()

    config_json = json.dumps(data.config)
    now = datetime.now(timezone.utc)

    if existing:
        existing.config_json = config_json
        existing.updated_at = now
        # Re-saving while we previously created a node → mark as
        # 'configured' again. User likely re-running with new params.
        if existing.status == "deployed" and existing.last_node_id is None:
            existing.status = "configured"
        session.add(existing)
        target = existing
    else:
        target = ServerDeployment(
            server_id=server_id,
            protocol=protocol,
            config_json=config_json,
            status="configured",
            created_at=now,
            updated_at=now,
        )
        session.add(target)

    await session.commit()
    await session.refresh(target)
    return _deployment_to_read(target)


@router.delete("/{server_id:int}/deployments/{protocol}", status_code=204)
async def delete_deployment(
    server_id: int,
    protocol: str,
    session: AsyncSession = Depends(get_session),
):
    await _get_server_or_404(server_id, session)
    existing = (
        await session.exec(
            select(ServerDeployment)
            .where(ServerDeployment.server_id == server_id)
            .where(ServerDeployment.protocol == protocol)
        )
    ).first()
    if not existing:
        raise HTTPException(status_code=404, detail="Deployment not found")
    await session.delete(existing)
    await session.commit()


@router.post(
    "/{server_id:int}/deployments/{protocol}/create-node",
    response_model=NodeRead,
)
async def create_node_from_deployment(
    server_id: int,
    protocol: str,
    force: bool = False,
    session: AsyncSession = Depends(get_session),
):
    """Instantiate a Node entry from a saved deployment plan.

    Reads the config that was persisted when the user last generated the
    install script, and creates a Node pre-filled with the right
    credentials and the server's host/port. The new node is linked back
    to the Server (via `node.server_id`) and to the Deployment (via
    `deployment.last_node_id`).

    This is the "I ran the script on the VPS, now turn this into a real
    node" button. Doesn't talk to the VPS at all — purely a database
    convenience built around values the user already typed.

    **Idempotent by default** — if `deployment.last_node_id` already
    points at a live Node row, that one is returned instead of
    creating a duplicate. Pass `?force=true` to bypass the check
    (intentional re-creation, e.g. after the user manually deleted
    the prior Node and wants the link rebuilt).
    """
    server = await _get_server_or_404(server_id, session)
    deployment = (
        await session.exec(
            select(ServerDeployment)
            .where(ServerDeployment.server_id == server_id)
            .where(ServerDeployment.protocol == protocol)
        )
    ).first()
    if not deployment:
        raise HTTPException(status_code=404, detail="Deployment not found")

    # Idempotency — if we've already created a Node from this deployment
    # and that Node is still around, just return it. Avoids the previous
    # bug where double-clicking the "Create node" button silently
    # produced duplicate Naive sidecars + duplicate Node rows.
    if not force and deployment.last_node_id is not None:
        existing = await session.get(Node, deployment.last_node_id)
        if existing is not None:
            return existing

    config = json.loads(deployment.config_json) if deployment.config_json else {}

    if protocol == "naive":
        domain = config.get("domain") or server.host
        node = Node(
            name=f"{server.name} (naive)",
            enabled=True,
            protocol="naive",
            address=domain,
            port=443,
            uuid=config.get("naive_user") or "pitun",
            password=config.get("naive_pass") or "",
            transport="tcp",
            tls="tls",
            sni=domain,
            allow_insecure=False,
            naive_padding=True,
            server_id=server.id,
            order=0,
        )
    else:
        # Defensive — schema validator should have caught this earlier.
        raise HTTPException(
            status_code=400,
            detail=f"create-node not implemented for protocol={protocol!r}",
        )

    session.add(node)
    await session.commit()
    await session.refresh(node)

    deployment.last_node_id = node.id
    deployment.status = "deployed"
    deployment.updated_at = datetime.now(timezone.utc)
    session.add(deployment)
    await session.commit()

    await _start_deployed_naive_node(node, session)

    # Final refresh so FastAPI's response serialization can access all
    # node attributes without triggering a lazy DB load (which would
    # raise MissingGreenlet — async session expires attrs on every
    # commit, and we did several commits above).
    await session.refresh(node)
    return node


# ── JSON export / import (full-fidelity backup) ──────────────────────────────
#
# Same envelope shape as /api/nodes/export-json so the UI can use one
# generic file-picker. Secrets handling differs from the Nodes flow
# because servers carry SSH credentials, which are sensitive enough to
# warrant explicit opt-in: by default the export STRIPS password,
# private_key, passphrase. Setting `include_secrets=true` writes them
# in plain — the user accepts responsibility for the resulting file.
# Either way, secrets remain plain at rest in SQLite (per LAN-only
# threat model in SECURITY.md), so the export doesn't change the
# security posture, it just gives the user a portable copy.

@router.get("/export-json")
async def export_servers_json(
    include_secrets: bool = Query(False, description="Include password/private_key/passphrase"),
    session: AsyncSession = Depends(get_session),
):
    """Bundle envelope `version: 2` (since v1.2.5) — includes nested
    `deployments` per server. v1 envelope (without deployments) is still
    accepted by the import endpoint for backward compatibility, so an
    older PiTun reading our export gracefully falls back to "servers
    only".

    Why deployments are nested under their server: a deployment row is
    keyed by `(server_id, protocol)`; the only stable identity across
    instances is the parent server, not the autoincrement id. Nesting
    avoids a separate id-mapping table on the import side.
    """
    from datetime import datetime as _dt, timezone as _tz
    from app.config import APP_VERSION as _APP_VERSION
    from fastapi.responses import JSONResponse as _JSON

    rows = (await session.exec(select(Server).order_by(Server.id))).all()

    # Pull all deployments in one query, then bucket by server_id —
    # avoids N+1 round-trips when the user has many servers.
    deployments = (await session.exec(
        select(ServerDeployment).order_by(ServerDeployment.id)
    )).all()
    by_server: dict[int, list[ServerDeployment]] = {}
    for d in deployments:
        by_server.setdefault(d.server_id, []).append(d)

    # The panel registration lives in its own table, and without it a
    # restored server arrives with x-ui plainly installed and the X-ui page
    # empty — the operator has to reconnect it by hand on every migration.
    from app.models import XuiServer as _XuiServer
    panels = (await session.exec(select(_XuiServer))).all()
    panel_by_server = {p.server_id: p for p in panels}

    servers_out: List[dict] = []
    for s in rows:
        item = {
            "name": s.name,
            "description": s.description,
            "host": s.host,
            "port": s.port,
            "user": s.user,
            "auth_type": s.auth_type,
        }
        if include_secrets:
            item["password"] = s.password
            item["private_key"] = s.private_key
            item["passphrase"] = s.passphrase

        # Nested deployments. We DON'T export `last_node_id` — node ids
        # don't survive instance migration, and the linkage will be
        # re-established on the next "Create Node" click. We DO export
        # `status` so a "deployed" deployment stays "deployed" after
        # restore, otherwise the user would see the install script
        # button again on a server where they already ran the script.
        deps = by_server.get(s.id, [])
        item["deployments"] = [
            {
                "protocol": d.protocol,
                "config": json.loads(d.config_json) if d.config_json else {},
                "status": d.status,
                "created_at": d.created_at.isoformat() if d.created_at else None,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
            for d in deps
        ]

        # The panel, when there is one. Its shape travels either way so a
        # secret-stripped bundle still says "this server had a panel here";
        # the token and password follow the same opt-in as the SSH
        # credentials above, because they are exactly as sensitive.
        panel = panel_by_server.get(s.id)
        if panel is not None:
            panel_out = {
                "panel_port": panel.panel_port,
                "panel_basepath": panel.panel_basepath,
                "domain": panel.domain,
                "mode": panel.mode,
                "panel_user": panel.panel_user,
            }
            if include_secrets:
                panel_out["api_token"] = panel.api_token
                panel_out["panel_pass"] = panel.panel_pass
            item["panel"] = panel_out

        servers_out.append(item)

    payload = {
        "kind": "pitun-servers-export",
        "version": 3,
        "exported_at": _dt.now(_tz.utc).isoformat(timespec="seconds"),
        "pitun_version": _APP_VERSION,
        "include_secrets": include_secrets,
        "count": len(servers_out),
        "servers": servers_out,
    }
    suffix = "with-secrets" if include_secrets else "no-secrets"
    return _JSON(
        content=payload,
        headers={
            "Content-Disposition": (
                f'attachment; filename="pitun-servers-{_dt.now().strftime("%Y%m%d-%H%M%S")}-{suffix}.json"'
            ),
        },
    )


async def _restore_panel(session: AsyncSession, server_id: int, panel_in: object) -> Optional[bool]:
    """Register the x-ui panel carried by an import bundle on `server_id`.

    Returns True when a panel was added, False when the bundle said there was
    one but carried nothing to authenticate with (a secret-stripped export),
    None when there is nothing to do (no panel in the bundle, or the server
    already has one — an existing registration is never overwritten).
    Not probed: a bundle is a copy of state that already worked, and the box
    restoring it may not have a route to the panel yet.
    """
    if not isinstance(panel_in, dict):
        return None
    from app.models import XuiServer as _XuiServer
    already = (await session.exec(
        select(_XuiServer).where(_XuiServer.server_id == server_id)
    )).first()
    if already is not None:
        # Registered earlier without its "x-ui configured" mark? Repair that.
        from app.core.xui_deployment import ensure_xui_deployment
        await ensure_xui_deployment(session, already)
        return None
    token = panel_in.get("api_token") or ""
    p_user = panel_in.get("panel_user") or ""
    p_pass = panel_in.get("panel_pass") or ""
    # Either is enough to reach the panel later: the token directly, or the
    # login the backend can fetch one with.
    port = int(panel_in.get("panel_port") or 0)
    # Without a port the panel cannot be reached, whatever else the bundle has.
    if not port or not (token or (p_user and p_pass)):
        return False
    xs = _XuiServer(
        server_id=server_id,
        api_token=token,
        panel_user=p_user,
        panel_pass=p_pass,
        panel_port=port,
        panel_basepath=panel_in.get("panel_basepath") or "/",
        domain=panel_in.get("domain") or None,
        mode=panel_in.get("mode") or "bare",
    )
    session.add(xs)
    await session.flush()
    from app.core.xui_deployment import ensure_xui_deployment
    await ensure_xui_deployment(session, xs)
    return True


async def _overwrite_server(session: AsyncSession, srv: Server, validated: ServerCreate, sd: dict) -> None:
    """Bring an existing server (same name+host+port) to the bundle's state, in place.

    The row keeps its id, so panels, clients and node links hanging off it
    survive. Credentials the bundle does not carry (a secret-stripped export)
    are left as they are rather than blanked.
    """
    srv.description = validated.description
    srv.user = validated.user
    srv.auth_type = validated.auth_type
    for field in ("password", "private_key", "passphrase"):
        value = getattr(validated, field, None)
        if value:
            setattr(srv, field, value)
    session.add(srv)

    deps_in = sd.get("deployments") or []
    if not isinstance(deps_in, list):
        return
    have = {d.protocol: d for d in (await session.exec(
        select(ServerDeployment).where(ServerDeployment.server_id == srv.id)
    )).all()}
    for dep in deps_in:
        if not isinstance(dep, dict) or "protocol" not in dep:
            continue
        cfg = dep.get("config") or {}
        if not isinstance(cfg, dict):
            cfg = {}
        proto = str(dep["protocol"])
        row = have.get(proto)
        if row is None:
            session.add(ServerDeployment(
                server_id=srv.id, protocol=proto, config_json=json.dumps(cfg),
                status=str(dep.get("status") or "configured"),
            ))
        else:
            row.config_json = json.dumps(cfg)
            row.status = str(dep.get("status") or row.status)
            session.add(row)


@router.post("/import-json")
async def import_servers_json(
    payload: dict,
    replace: bool = Query(False, description="Overwrite servers that already exist (same name+host+port); others are never touched"),
    session: AsyncSession = Depends(get_session),
):
    """Restore servers from a previously-exported JSON bundle.

    Returns `{imported, skipped, errors, has_secrets}`. `has_secrets`
    reflects whether the bundle's `include_secrets` flag was set —
    helpful for the UI to remind the user "you'll need to re-enter
    passwords for these N servers" if the bundle was secret-stripped.
    """
    if not isinstance(payload, dict):
        raise HTTPException(400, "Invalid bundle: expected a JSON object at the top level")
    if payload.get("kind") != "pitun-servers-export":
        raise HTTPException(400, "Not a PiTun servers export bundle (kind mismatch)")
    bundle_version = payload.get("version")
    # Accept v1 (servers only — pre-1.2.5) and v2 (servers + nested
    # deployments — since 1.2.5). v1 imports skip deployments restoration
    # entirely. Anything else is rejected so we don't silently lose data
    # if a future v3 introduces structural changes.
    # v3 adds the nested x-ui panel registration. Older bundles simply
    # don't carry one, which restores exactly as before.
    if bundle_version not in (1, 2, 3):
        raise HTTPException(400, f"Unsupported export version: {bundle_version}")
    servers_in = payload.get("servers")
    if not isinstance(servers_in, list):
        raise HTTPException(400, "Bundle missing 'servers' array")
    has_secrets = bool(payload.get("include_secrets", False))

    imported = 0
    skipped = 0
    overwritten = 0
    deployments_restored = 0
    panels_restored = 0
    panels_without_credentials = 0
    errors: List[str] = []
    for sd in servers_in:
        try:
            allowed = {"name", "description", "host", "port", "user", "auth_type",
                       "password", "private_key", "passphrase"}
            clean = {k: v for k, v in sd.items() if k in allowed}
            # Validate via the Pydantic ServerCreate schema to enforce
            # auth_type / port ranges.
            validated = ServerCreate(**clean)

            # Dedup by (name, host, port). Two servers at the same endpoint
            # with the same display name collapse — a "name collision but
            # different host" still inserts. Nothing outside the bundle is
            # ever deleted: `replace` only decides what happens to a match.
            stmt = (
                select(Server)
                .where(Server.name == validated.name)
                .where(Server.host == validated.host)
                .where(Server.port == validated.port)
            )
            existing_srv = (await session.exec(stmt)).first()
            if existing_srv is not None:
                if replace:
                    await _overwrite_server(session, existing_srv, validated, sd)
                    overwritten += 1
                else:
                    skipped += 1
                # A panel the server does not have yet still comes along —
                # otherwise importing onto a box that already lists the
                # server loses the registration.
                restored = await _restore_panel(session, existing_srv.id, sd.get("panel"))
                if restored is True:
                    panels_restored += 1
                elif restored is False:
                    panels_without_credentials += 1
                continue

            server = Server(**validated.model_dump())
            session.add(server)
            # Need the autoincrement id before we can FK deployments
            # to it. flush() pushes the INSERT but stays inside the
            # outer transaction — the whole import is still one commit.
            await session.flush()
            await session.refresh(server)
            imported += 1

            # v2 envelope: nested deployments. Quietly tolerate v1
            # bundles that don't have the key or have it as None.
            deps_in = sd.get("deployments") or []
            if isinstance(deps_in, list):
                for dep in deps_in:
                    if not isinstance(dep, dict) or "protocol" not in dep:
                        continue
                    cfg = dep.get("config") or {}
                    if not isinstance(cfg, dict):
                        cfg = {}
                    new_dep = ServerDeployment(
                        server_id=server.id,
                        protocol=str(dep["protocol"]),
                        config_json=json.dumps(cfg),
                        status=str(dep.get("status") or "configured"),
                        # last_node_id intentionally not restored —
                        # Node ids don't survive instance migration.
                        # User clicks "Create Node" again to re-link.
                    )
                    session.add(new_dep)
                    deployments_restored += 1

            # v3 envelope: the panel registration. Restored WITHOUT probing
            # it — a bundle is a copy of state that already worked, and a
            # box restoring one may not have a route to the panel yet
            # (fresh install, node not up, VPS still booting). Refusing the
            # row for that would lose the credentials the operator has, and
            # the existing probe on the X-ui page surfaces a dead panel
            # anyway.
            restored = await _restore_panel(session, server.id, sd.get("panel"))
            if restored is True:
                panels_restored += 1
            elif restored is False:
                panels_without_credentials += 1
        except Exception as exc:  # noqa: BLE001 — per-row error reporting
            # Three colliding concerns (CWE-209/532/117) — see
            # api/nodes.py for the full layered defence rationale.
            # Pre-extract `row_name` as a typed `str` so CodeQL's
            # taint analysis stops flagging dict.get() accesses as
            # tainted just because the parent dict has sensitive
            # sibling fields (password, private_key, passphrase).
            row_name = sd.get("name", "?")
            if not isinstance(row_name, str):
                row_name = "?"
            import logging
            logging.getLogger(__name__).warning(
                "Server import row failed: name=%r err_type=%s",
                row_name, type(exc).__name__,
            )
            errors.append(
                f"{row_name}: import failed ({type(exc).__name__})"
            )

    await session.commit()
    return {
        "imported": imported,
        "skipped": skipped,
        "overwritten": overwritten,
        "deployments_restored": deployments_restored,
        "panels_restored": panels_restored,
        "panels_without_credentials": panels_without_credentials,
        "errors": errors,
        "has_secrets": has_secrets,
    }
