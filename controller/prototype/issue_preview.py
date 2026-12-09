"""Sign the three preview CSRs on an operator workstation. All issuers are ephemeral."""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization.pkcs12 import serialize_key_and_certificates
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


PANEL = "preview-panel.home.arpa"


def certificate(subject, public_key, issuer, issuer_key):
    now = datetime.now(timezone.utc)
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
            .public_key(public_key).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=2)).not_valid_after(now + timedelta(days=14))
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), False))


def name(value):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])


def authority(label, directory):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = name(label)
    builder = certificate(subject, key.public_key(), subject, key)
    builder = (builder.add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
               .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True))
    if label == "panel-ca":
        builder = builder.add_extension(x509.NameConstraints([x509.DNSName(PANEL)], None), True)
    cert = builder.sign(key, hashes.SHA256())
    (directory / (label + ".crt")).write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert, key


def issue(issuer, label, public_key, usage, dns=None):
    ca, signing_key = issuer
    builder = certificate(name(label), public_key, ca.subject, signing_key)
    builder = (builder.add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
               .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), True)
               .add_extension(x509.ExtendedKeyUsage([usage]), False))
    if dns:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(dns)]), False)
    return builder.sign(signing_key, hashes.SHA256())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requests", type=Path, help="directory containing panel.csr, relay.csr and agent.csr")
    parser.add_argument("output", type=Path, help="new directory under an operator-private parent")
    args = parser.parse_args()
    keys = {}
    for role in ("panel", "relay", "agent"):
        csr = x509.load_pem_x509_csr((args.requests / (role + ".csr")).read_bytes())
        key = csr.public_key()
        if not (csr.is_signature_valid and isinstance(key, ec.EllipticCurvePublicKey)
                and isinstance(key.curve, ec.SECP256R1)):
            parser.error(f"Expected a signed P-256 request for {role}")
        keys[role] = key
    if len({k.public_numbers() for k in keys.values()}) != len(keys):
        parser.error("Use a separate key on each endpoint")

    args.output.mkdir(mode=0o700)
    public = args.output / "public"
    operator = args.output / "operator"
    public.mkdir()
    operator.mkdir(mode=0o700)
    panel = authority("panel-ca", public)
    transport = authority("transport-ca", public)
    browser = authority("browser-ca", public)
    for role, issuer, usage, dns in (
        ("panel", panel, ExtendedKeyUsageOID.SERVER_AUTH, PANEL),
        ("relay", transport, ExtendedKeyUsageOID.SERVER_AUTH, "relay"),
        ("agent", transport, ExtendedKeyUsageOID.CLIENT_AUTH, None),
    ):
        cert = issue(issuer, role, keys[role], usage, dns)
        (public / (role + ".crt")).write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    client_key = ec.generate_private_key(ec.SECP256R1())
    cert = issue(browser, "PiTun preview operator", client_key.public_key(), ExtendedKeyUsageOID.CLIENT_AUTH)
    password = secrets.token_urlsafe(24).encode()
    (operator / "browser.p12").write_bytes(serialize_key_and_certificates(
        b"PiTun preview operator", client_key, cert, [browser[0]], serialization.BestAvailableEncryption(password)))
    (operator / "password.txt").write_bytes(password)
    (operator / "panel-ca.crt").write_bytes(panel[0].public_bytes(serialization.Encoding.PEM))


if __name__ == "__main__":
    main()
