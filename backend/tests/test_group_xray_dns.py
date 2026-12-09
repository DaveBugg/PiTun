"""Wire-level test with the installed Xray binary (set FLEET_XRAY_BINARY)."""
import json
import ipaddress
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import unittest

from app.core.config_gen import _build_dns_section


@unittest.skipUnless(os.getenv("FLEET_XRAY_BINARY"), "requires the appliance Xray binary")
class TestGroupDns(unittest.TestCase):
    def test_group_names_on_real_resolver(self):
        from app.fleet_agent.local_dns import SETTING
        group = {"https://192.0.2.7": {"zone": "panels.home.arpa", "addresses": ["192.0.2.7"]}}
        dns = _build_dns_section({SETTING: json.dumps(group), "fakedns_enabled": "true"})
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        config = {"dns": dns, "fakedns": dns.pop("fakedns"),
                  "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "dokodemo-door",
                                "settings": {"network": "udp", "address": "127.0.0.1", "port": 53}}],
                  "outbounds": [{"protocol": "dns"}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(config))
            proc = subprocess.Popen([os.environ["FLEET_XRAY_BINARY"], "run", "-c", str(path)],
                                    stdout=subprocess.DEVNULL)
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                    client.settimeout(.3)
                    for name in ("office.panels.home.arpa", "second.panels.home.arpa", "other.example.test"):
                        qname = b"".join(bytes([len(part)]) + part.encode() for part in name.split(".")) + b"\0"
                        packet = struct.pack("!6H", 57, 256, 1, 0, 0, 0) + qname + struct.pack("!2H", 1, 1)
                        for _ in range(20):
                            self.assertIsNone(proc.poll(), "Xray failed to start")
                            client.sendto(packet, ("127.0.0.1", port))
                            try:
                                response = client.recv(4096)
                                break
                            except socket.timeout:
                                time.sleep(.05)
                        else:
                            self.fail(f"No DNS response for {name}")
                        self.assertGreater(struct.unpack_from("!H", response, 6)[0], 0)
                        ip = socket.inet_ntoa(response[-4:])
                        if name.endswith(".panels.home.arpa"):
                            self.assertEqual(ip, "192.0.2.7")
                        else:
                            self.assertIn(ipaddress.IPv4Address(ip), ipaddress.IPv4Network("198.18.0.0/15"))
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
