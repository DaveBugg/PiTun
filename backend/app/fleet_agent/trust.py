import os
from pathlib import Path
import ssl
import tempfile

from cryptography import x509


def pin_ca(directory: Path, pem: str):
    cert = x509.load_pem_x509_certificate(pem.encode())
    if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
        raise ValueError("Expected a group CA")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / "group.crt"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(pem.encode())
    try:
        try:
            os.link(temp.name, target)
        except FileExistsError:
            if x509.load_pem_x509_certificate(target.read_bytes()) != cert:
                raise ValueError("Controller trust changed")
    finally:
        Path(temp.name).unlink(missing_ok=True)


def trust_context(directory):
    ca = directory / "group.crt"
    return ssl.create_default_context(cafile=str(ca) if ca.exists() else None)
