"""Regression test for exception leakage with the bundled Xray. No public DNS."""
from contextlib import ExitStack
import json
import os
import socket
import struct
import subprocess
import threading
import time
import unittest

from app.core.config_gen import _build_dns_section
from app.models import DNSRule


@unittest.skipUnless(os.getenv("FLEET_XRAY_BINARY"), "requires the appliance Xray binary")
class TestDnsIsolation(unittest.TestCase):
    def test_scoped_resolver_never_receives_unmatched_names(self):
        for strict in ("true", "false"):
            with self.subTest(strict=strict), ExitStack() as stack:
                settings = {"dns_upstream": "192.0.2.1", "dns_fallback": "192.0.2.2",
                            "dns_disable_fallback": strict}
                rule = DNSRule(domain_match="domain:private.test", dns_server="192.0.2.3",
                               dns_type="plain", enabled=True, order=1)
                dns = _build_dns_section(settings, [rule])
                received = []
                stopped = threading.Event()

                def answer(sock, label):
                    while not stopped.is_set():
                        try:
                            packet, peer = sock.recvfrom(1024)
                        except TimeoutError:
                            continue
                        except OSError:
                            return
                        name = packet[12:packet.index(b"\0", 12) + 1]
                        received.append((label, name))
                        data = packet[:2] + struct.pack("!5H", 0x8180, 1, 1, 0, 0)
                        data += name + struct.pack("!2H", 1, 1)
                        data += struct.pack("!HHHIH", 0xC00C, 1, 1, 5, 4) + socket.inet_aton(label)
                        sock.sendto(data, peer)

                for server in dns["servers"]:
                    sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                    sock.bind(("127.0.0.1", 0))
                    sock.settimeout(.1)
                    thread = threading.Thread(target=answer, args=(sock, server["address"]), daemon=True)
                    thread.start()
                    stack.callback(thread.join, .3)
                    server.update(address="127.0.0.1", port=sock.getsockname()[1])
                stack.callback(stopped.set)
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reserve:
                    reserve.bind(("127.0.0.1", 0))
                    port = reserve.getsockname()[1]
                config = {
                    "dns": dns,
                    "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "dokodemo-door",
                                  "settings": {"network": "udp", "address": "127.0.0.1", "port": 53}}],
                    "outbounds": [{"protocol": "freedom"}, {"protocol": "dns", "tag": "dns-out"}],
                }
                config["inbounds"][0]["tag"] = "test-dns"
                config["routing"] = {"rules": [{"type": "field", "inboundTag": ["test-dns"],
                                                "outboundTag": "dns-out"}]}
                proc = stack.enter_context(subprocess.Popen(
                    [os.environ["FLEET_XRAY_BINARY"], "run", "-c", "stdin:"],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ))
                stack.callback(proc.terminate)
                assert proc.stdin is not None
                proc.stdin.write(json.dumps(config).encode())
                proc.stdin.close()
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                    client.settimeout(.25)
                    for name, expected in (("normal.test", "192.0.2.1"), ("a.private.test", "192.0.2.3")):
                        wire = b"".join(bytes([len(c)]) + c.encode() for c in name.split(".")) + b"\0"
                        packet = struct.pack("!6H", 57, 256, 1, 0, 0, 0) + wire + struct.pack("!2H", 1, 1)
                        for _ in range(10):
                            self.assertIsNone(proc.poll(), "Xray failed to start")
                            client.sendto(packet, ("127.0.0.1", port))
                            try:
                                response = client.recv(4096)
                                break
                            except TimeoutError:
                                time.sleep(.05)
                        else:
                            self.fail(f"No response for {name}")
                        self.assertEqual(socket.inet_ntoa(response[-4:]), expected)
                        self.assertEqual({server for server, q in received if q == wire}, {expected})


if __name__ == "__main__":
    unittest.main()
