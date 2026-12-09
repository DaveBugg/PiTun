"""Render the dedicated hub interface and a public profile for an enrolled box."""
import argparse
import base64
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from sqlmodel import Session, select

from backend.app.fleet_common.wireguard import address, config_header, endpoint, key, write_config
from .app.registration import RegisteredDevice, database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-key-file", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--hub", default="10.77.0.1/32")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--device")
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    if bool(args.device) != bool(args.profile):
        parser.error("Provide --device and --profile together to export a box profile")
    paths = [args.config.resolve(), args.private_key_file.resolve()]
    if args.profile:
        paths.append(args.profile.resolve())
    if len(set(paths)) != len(paths):
        parser.error("Choose distinct key, config and public profile paths")
    private = key(args.private_key_file.read_text().strip())
    public = X25519PrivateKey.from_private_bytes(base64.b64decode(private)).public_key().public_bytes_raw()
    hub = address(args.hub)
    target = endpoint(args.endpoint)
    rule = f'iifname "%i" ip daddr {hub} ct state established,related accept;'
    lines = config_header(private, hub, rule) + ["ListenPort = " + target.rsplit(":", 1)[1]]
    profile = None
    with Session(database()) as db:
        for box in db.exec(select(RegisteredDevice).where(RegisteredDevice.revoked == False)):
            if box.wg_address is None:
                continue
            ip = address(box.wg_address)
            if ip == hub:
                parser.error("Hub and box addresses overlap")
            lines.extend(["", "[Peer]", "PublicKey = " + key(box.wg_public_key), f"AllowedIPs = {ip}/32"])
            if box.device_id == args.device:
                profile = dict(device_id=box.device_id, box_key=box.wg_public_key, address=ip + "/32",
                               hub=hub + "/32", hub_key=base64.b64encode(public).decode(), endpoint=target)
    if args.device and profile is None:
        parser.error("Box is unknown, revoked or has no overlay address")
    write_config(args.config, lines)
    if args.profile:
        args.profile.write_text(json.dumps(profile), encoding="ascii")


if __name__ == "__main__":
    main()
