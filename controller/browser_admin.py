"""Authorize an existing registered box to manage browser access from its local UI."""
import argparse

from sqlmodel import Session, select

from .app.browser_access import BrowserCertificate
from .app.registration import RegisteredDevice, database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device_id")
    args = parser.parse_args()
    engine = database()
    BrowserCertificate.metadata.create_all(engine)
    with Session(engine) as db:
        box = db.exec(select(RegisteredDevice).where(
            RegisteredDevice.device_id == args.device_id).with_for_update()).first()
        if not box or box.revoked:
            parser.error("Choose an active registered box")
        box.role = "admin"
        db.commit()


if __name__ == "__main__":
    main()
