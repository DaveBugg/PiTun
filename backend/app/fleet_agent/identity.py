"""Installation-local keys. Publish the entire identity atomically before use."""

import base64
import json
import os
import tempfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, x25519
from cryptography.x509.oid import NameOID


class DeviceIdentity:
    def __init__(self, wg: x25519.X25519PrivateKey, signing: ed25519.Ed25519PrivateKey,
                 tls: ec.EllipticCurvePrivateKey):
        self.wg = wg
        self.signing = signing
        self.tls = tls

    @classmethod
    def load_or_create(cls, directory: Path) -> "DeviceIdentity":
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / "identity.json"
        if not path.exists():
            candidate = cls(x25519.X25519PrivateKey.generate(), ed25519.Ed25519PrivateKey.generate(),
                            ec.generate_private_key(ec.SECP256R1()))
            private = {name: key.private_bytes(serialization.Encoding.PEM,
                                               serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()).decode("ascii")
                       for name, key in vars(candidate).items()}
            with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as temp:
                temporary = Path(temp.name)
                try:
                    json.dump(private, temp)
                    temp.flush()
                    os.fsync(temp.fileno())
                except BaseException:
                    temp.close()
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
            finally:
                temporary.unlink(missing_ok=True)
        return cls.load(directory)

    @classmethod
    def load(cls, directory: Path) -> "DeviceIdentity":
        data = json.loads((directory / "identity.json").read_text(encoding="ascii"))
        keys = {name: serialization.load_pem_private_key(data[name].encode("ascii"), password=None)
                for name in ("wg", "signing", "tls")}
        wg, signing, tls = keys["wg"], keys["signing"], keys["tls"]
        if not (isinstance(wg, x25519.X25519PrivateKey) and
                isinstance(signing, ed25519.Ed25519PrivateKey) and
                isinstance(tls, ec.EllipticCurvePrivateKey)):
            raise ValueError("Invalid group identity")
        return cls(wg, signing, tls)

    def enrollment_request(self, device_id: str) -> dict[str, str]:
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, device_id)])
        csr = x509.CertificateSigningRequestBuilder().subject_name(subject).sign(self.tls, hashes.SHA256())
        return {
            "device_id": device_id,
            "csr": csr.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            "wg_public_key": base64.b64encode(self.wg.public_key().public_bytes_raw()).decode("ascii"),
            "signing_public_key": base64.b64encode(self.signing.public_key().public_bytes_raw()).decode("ascii"),
        }
