"""Resolve a group's credentials using only locally configured controller origins."""
import hashlib
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from app.config import settings


def validate_origin(origin):
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password or url.path
            or url.query or url.fragment or not origin.isascii() or any(c.isspace() for c in origin)
            or "\\" in origin):
        raise ValueError("Expected an HTTPS controller origin")
    # Accessing port validates the numeric range before persisting configuration.
    if url.port == 0:
        raise ValueError("Invalid controller port")
    return origin


def add_controller(origin):
    origin = validate_origin(origin.strip().rstrip("/"))
    root = Path("data/fleet/controllers")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Each controller has its own file so concurrent additions cannot replace others.
    path = root / hashlib.sha256(origin.encode()).hexdigest()
    with tempfile.NamedTemporaryFile(mode="w", dir=root, prefix=".", delete=False) as file:
        temporary = Path(file.name)
        file.write(origin)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return origin


def group_directories():
    primary = settings.fleet_controller_origin.rstrip("/")
    origins = [primary, *(s.strip().rstrip("/") for s in settings.fleet_additional_origins.split(","))]
    root = Path("data/fleet")
    legacy_record = root / "registration.json"
    legacy_origin = primary
    if legacy_record.exists():
        legacy_origin = json.loads(legacy_record.read_text(encoding="utf-8"))["controller"]
    for entry in sorted((root / "controllers").glob("[0-9a-f]" * 64)):
        origins.append(entry.read_text(encoding="ascii"))
    groups = {}
    for origin in filter(None, origins):
        validate_origin(origin)
        groups[origin] = root if origin == legacy_origin else root / "groups" / hashlib.sha256(origin.encode()).hexdigest()
    return groups


def membership(origin=None):
    origin = settings.fleet_controller_origin.rstrip("/") if origin is None else origin
    groups = group_directories()
    if origin not in groups:
        raise ValueError("Unknown group controller")
    return origin, groups[origin]
