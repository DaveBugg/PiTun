"""Render the host wg-quick configuration using the enrolled installation's key."""
import argparse
import base64
import json
from pathlib import Path

from app.fleet_common.wireguard import address, config_header, endpoint, key, write_config
from .identity import DeviceIdentity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    profile = json.loads(args.profile.read_text())
    folder = Path("data/fleet")
    record = json.loads((folder / "registration.json").read_text())
    wg = DeviceIdentity.load(folder).wg
    if (profile["device_id"] != record["device_id"] or
            profile["box_key"] != base64.b64encode(wg.public_key().public_bytes_raw()).decode()):
        parser.error("Profile does not belong to this installation")
    local, hub = address(profile["address"]), address(profile["hub"])
    if local == hub:
        parser.error("Hub and box addresses overlap")
    rule = f'iifname "%i" ip saddr {hub} ip daddr {local} tcp dport 80 accept;'
    lines = config_header(base64.b64encode(wg.private_bytes_raw()).decode(), local, rule)
    lines.extend(["", "[Peer]", "PublicKey = " + key(profile["hub_key"]), f"AllowedIPs = {hub}/32",
                  "Endpoint = " + endpoint(profile["endpoint"]), "PersistentKeepalive = 25"])
    write_config(args.config, lines)


if __name__ == "__main__":
    main()
