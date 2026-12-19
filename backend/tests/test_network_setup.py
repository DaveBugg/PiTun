"""Only the explicit setup scan should inspect routes, profiles and the panel SAN."""

import datetime
import ipaddress
import json
import subprocess
from unittest import mock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.core import dhcp, network_config as nc, network_setup as setup


def test_setup_scan_is_opt_in(client, admin_user, auth_headers, monkeypatch):
    scan = mock.Mock(return_value={"networks": [], "panel_ips": None})
    monkeypatch.setattr(setup, "setup_inventory", scan)
    monkeypatch.setattr(nc, "list_interfaces", lambda: [])
    monkeypatch.setattr(nc, "unclaimed_network_devices", lambda: [])
    url = "/api/network/interfaces"
    assert "setup" not in client.get(url, headers=auth_headers).json()
    scan.assert_not_called()
    assert client.get(url + "?setup=true", headers=auth_headers).json()["setup"] == scan.return_value
    scan.assert_called_once_with()


def test_setup_includes_virtual_links_policy_routes_and_offline_profiles(monkeypatch):
    links = [{"ifname": "br-lan", "addr_info": [
        {"family": "inet", "local": "192.168.50.1", "prefixlen": 24},
        {"family": "inet", "local": "192.0.2.7", "prefixlen": 25},
    ]}]
    routes = [
        {"dst": "default", "dev": "wan0"}, {"type": "local", "dst": "0.0.0.0/0"},
        {"dst": "192.168.42.0/23", "dev": "wg0", "table": 101},
        {"dst": "192.168.42.0/23", "dev": "wg0"},
        {"dst": "198.51.100.2", "dev": "wan0"},
        {"type": "broadcast", "dst": "192.0.2.127"},
    ]

    def run(argv, **kwargs):
        assert argv[:3] == ["ip", "-j", "-4"]
        assert argv[3:] in (["addr", "show"], ["route", "show", "table", "all"])
        return subprocess.CompletedProcess(argv, 0, json.dumps(links if "addr" in argv else routes))

    monkeypatch.setattr(nc, "host_run", run)
    monkeypatch.setattr(nc, "ethernet_profiles", lambda: [{
        "connection.interface-name": "lan1", "ipv4.addresses": "192.168.40.1/24, 203.0.113.1/26",
        "connection.uuid": "never return profile metadata",
    }])
    monkeypatch.setattr(nc, "host_read_file", lambda path: "invalid")
    assert setup.setup_inventory() == {"panel_ips": None, "networks": [
        {"source": "address", "device": "br-lan", "cidr": "192.0.2.7/25"},
        {"source": "address", "device": "br-lan", "cidr": "192.168.50.1/24"},
        {"source": "route", "device": "wan0", "cidr": "198.51.100.2/32"},
        {"source": "route", "device": "wg0", "cidr": "192.168.42.0/23"},
        {"source": "saved", "device": "lan1", "cidr": "192.168.40.1/24"},
        {"source": "saved", "device": "lan1", "cidr": "203.0.113.1/26"},
    ]}


@pytest.mark.parametrize("result", [
    subprocess.CompletedProcess([], 1, ""),
    subprocess.CompletedProcess([], 0, "bad"),
    subprocess.CompletedProcess([], 0, '[{"dst": "not-a-prefix"}]'),
    subprocess.CompletedProcess([], 0, "[]"),  # profile lookup failed
])
def test_incomplete_scan_cannot_report_free_networks(monkeypatch, result):
    monkeypatch.setattr(nc, "host_run", lambda *a, **kw: result)
    monkeypatch.setattr(nc, "ethernet_profiles", lambda: None)
    assert setup.setup_inventory() is None


def test_panel_ips_only_read_the_leaf_and_ignore_dns_names(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "example.test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .serial_number(1).public_key(key.public_key())
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName("example.test"), x509.IPAddress(ipaddress.ip_address("192.0.2.5")),
            ]), critical=False).sign(key, hashes.SHA256()))
    read = mock.Mock(return_value=cert.public_bytes(serialization.Encoding.PEM).decode())
    monkeypatch.setattr(nc, "host_read_file", read)
    assert setup._panel_ips() == ["192.0.2.5"]
    read.assert_called_once_with("/etc/pitun/certs/pitun.crt")


@pytest.mark.parametrize("cidr,ip,start,end", [
    ("192.168.42.0/24", "192.168.42.1", "192.168.42.128", "192.168.42.254"),
    ("192.168.50.0/24", "192.168.50.254", "192.168.50.2", "192.168.50.127"),
    ("192.0.2.128/29", "192.0.2.129", "192.0.2.132", "192.0.2.134"),
    ("10.0.0.0/8", "10.0.0.1", "10.128.0.0", "10.255.255.254"),
])
def test_pool_for_router_network_does_not_enumerate_hosts(monkeypatch, cidr, ip, start, end):
    monkeypatch.setattr(ipaddress.IPv4Network, "hosts", mock.Mock(side_effect=AssertionError))
    assert dhcp.default_pool_for(cidr, ip) == (start, end)


@pytest.mark.parametrize("start,end", [("192.168.42.0", "192.168.42.2"),
                                       ("192.168.42.100", "192.168.42.255")])
def test_pool_excludes_network_and_broadcast(start, end):
    cfg = dhcp.DhcpConfig("lan0", "192.168.42.0/24", "192.168.42.1", start, end)
    with pytest.raises(dhcp.DhcpConfigError, match="network or broadcast"):
        dhcp.render_dnsmasq_conf(cfg)
