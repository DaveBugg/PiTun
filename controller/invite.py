"""Issue a box invitation from the trusted controller host."""
import argparse
import ipaddress
import json
import os
from pathlib import Path

from sqlmodel import Session

from .app.invitations import invitation_document
from .app.registration import database, get_issuer
from .app.browser_access import BrowserCertificate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device_id")
    parser.add_argument("wg_address", type=ipaddress.IPv4Interface)
    parser.add_argument("output", type=Path)
    parser.add_argument("--role", choices=["user", "admin"], default="user")
    args = parser.parse_args()
    get_issuer()
    engine = database()
    BrowserCertificate.metadata.create_all(engine)
    with Session(engine) as session:
        try:
            document = invitation_document(session, args.device_id, str(args.wg_address), args.role, "controller-console")
        except ValueError as exc:
            parser.error(str(exc))
        with os.fdopen(os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            json.dump(document, out)
        session.commit()


if __name__ == "__main__":
    main()
