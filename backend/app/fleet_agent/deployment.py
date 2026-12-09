"""Build the controller payload from the installed checkout and enroll its owner."""
import asyncio
import io
import ipaddress
import json
from pathlib import Path
import re
import tarfile
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .groups import add_controller, membership
from .identity import DeviceIdentity
from .registration import register
from .trust import pin_ca, trust_context

Label = Annotated[str, Field(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")]
Port = Annotated[int, Field(ge=1024, le=65535)]


class DeployGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["deploy-group"]
    fingerprint: Annotated[str, Field(pattern=r"^SHA256:[A-Za-z0-9+/]{43}$")]
    hostname: str = Field(max_length=253)
    zone: str = Field(max_length=187)
    owner: Label
    https_port: Port = 9443
    panel_port: Port = 19443
    wg_port: Port = 51820
    subnet: ipaddress.IPv4Network = ipaddress.IPv4Network("10.77.0.0/24")
    enable_firewall: bool = False

    @model_validator(mode="after")
    def validate_network(self):
        for host in (self.hostname, self.zone):
            if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split(".")):
                raise ValueError("Invalid group hostname")
        private_ranges = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        if (self.https_port == self.panel_port or self.subnet.prefixlen != 24 or
                not any(self.subnet.subnet_of(ipaddress.IPv4Network(net)) for net in private_ranges)):
            raise ValueError("Choose distinct TCP ports and a private /24")
        return self

    @property
    def origin(self):
        return f"https://{self.hostname}:{self.https_port}"


def bundle(plan, owner_key):
    app = Path(__file__).resolve().parents[1]
    controller = next((p / "controller" for p in app.parents if (p / "controller/managed").is_dir()), None)
    if controller is None:
        raise RuntimeError("The controller payload is missing from this installation")
    managed = controller / "managed"
    files = {f"controller/app/{p.name}": p.read_bytes() for p in (controller / "app").glob("*.py")}
    files.update({f"controller/managed/{name}": (managed / name).read_bytes()
                  for name in ("runtime.py", "start.sh", "nginx.conf")})
    files["controller/managed/nginx.conf"] = files["controller/managed/nginx.conf"].replace(
        b"@ZONE@", re.escape(plan.zone).encode())
    for name in ("browser", "streams", "wireguard"):
        files[f"backend/app/fleet_common/{name}.py"] = (app / f"fleet_common/{name}.py").read_bytes()
    for name in ("Dockerfile", "requirements.txt", "compose.yml", "install.sh"):
        files[name] = (managed / name).read_bytes()
    files["prepare.sh"] = Path(__file__).with_name("prepare_relay.sh").read_bytes()
    try:
        san = "IP:" + str(ipaddress.IPv4Address(plan.hostname))
    except ValueError:
        san = "DNS:" + plan.hostname
    files["settings"] = ("\n".join(f"{k}={v}" for k, v in {
        "FLEET_CONTROLLER_ORIGIN": plan.origin, "FLEET_SAN": san, "FLEET_ZONE": plan.zone,
        "FLEET_HUB": plan.subnet[1], "FLEET_WG_PORT": plan.wg_port, "HTTPS_PORT": plan.https_port,
        "FLEET_PANEL_PORT": plan.panel_port}.items()) + "\n").encode()
    files["owner.json"] = json.dumps({"device_id": plan.owner, "address": str(plan.subnet[2]) + "/32",
                                      "signing_public_key": owner_key, "origin": plan.origin,
                                      "zone": plan.zone, "panel_port": plan.panel_port,
                                      "wg_port": plan.wg_port}, sort_keys=True).encode()
    files["tcp-ports"] = f"{plan.https_port} {plan.panel_port}".encode()
    files["udp-port"] = str(plan.wg_port).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            data = data.replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


async def run_installer(ssh, command, payload, log):
    """Stream installation diagnostics; bootstrap stdout contains a one-time credential."""
    async with asyncio.timeout(900):
        async with ssh.create_process(command, input=payload) as process:
            last_line = ""
            async def diagnostics():
                nonlocal last_line
                async for raw in process.stderr:
                    line = raw.decode(errors="replace").strip()
                    if not line:
                        continue
                    line = re.sub(r"(https?://)[^/\s@]+@", r"\1[redacted]@", line)
                    line = re.sub(r"(https?://[^?\s]+)\?\S+", r"\1?[redacted]", line)
                    last_line = line[:1024]
                    await log("stderr" if line.startswith(("Failed", "ERROR", "E:")) else "stdout", last_line)
            stdout, _ = await asyncio.gather(process.stdout.read(), diagnostics())
            await process.wait_closed()
            return process.exit_status, stdout, last_line


async def deploy(ssh, plan, server, log):
    from .managed_box import connect_box
    from .local_dns import preflight
    await preflight(plan.origin, plan.zone)
    add_controller(plan.origin)
    _, directory = membership(plan.origin)
    identity = await asyncio.to_thread(DeviceIdentity.load_or_create, directory)
    public = identity.enrollment_request(plan.owner)
    payload = bundle(plan, public["signing_public_key"])
    await log("stdout", "Installing group controller, WireGuard and WSS")
    args = f"{int(server.port)} " + ("enable" if plan.enable_firewall else "keep")
    command = ('set -eu; d=$(mktemp -d); trap \'rm -rf -- "$d"\' EXIT; tar -xzf - -C "$d"; '
               f'if [ "$(id -u)" = 0 ]; then bash "$d/install.sh" "$d" {args}; else sudo -n bash "$d/install.sh" "$d" {args}; fi')
    status, private_result, last_line = await run_installer(ssh, command, payload, log)
    if status != 0:
        raise RuntimeError({31: "Existing PiTun group installation or data on VPS; deployment blocked", 32: "A requested port is occupied", 33: "Enable UFW before publishing the group", 34: "Unable to verify VPS group state"}
                           .get(status, f"VPS installer exited with code {status}: {last_line or 'SSH session ended'}"))
    setup = json.loads(private_result)
    pin_ca(directory, setup["ca"])
    enrollment = setup["enrollment"]
    if "certificate" not in enrollment:
        async with httpx.AsyncClient(verify=trust_context(directory), trust_env=False, timeout=20) as client:
            await register(directory, plan.origin, plan.owner, enrollment["enrollment_id"],
                           enrollment["enrollment_token"], client)
    elif not (directory / "registration.json").exists():
        from .registration import save_certificate
        save_certificate(directory, plan.origin, plan.owner, identity, enrollment["certificate"])
    await log("stdout", "Connecting the administrator box")
    await connect_box(plan.origin, expected_zone=plan.zone)
    return {"controller": plan.origin, "device": plan.owner}
