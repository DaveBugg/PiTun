"""xray gRPC API client — add/remove outbounds and routing rules at runtime."""
import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

_API_ADDR = f"127.0.0.1:{settings.xray_api_port}"


async def _run_api(*args: str) -> tuple[int, str, str]:
    """Run xray api command and return (rc, stdout, stderr)."""
    cmd = [settings.xray_binary, "api"] + list(args[:1]) + [f"--server={_API_ADDR}"] + list(args[1:])
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5)
        return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")
    except asyncio.TimeoutError:
        logger.warning("xray api command timed out: %s", " ".join(args))
        return 1, "", "timeout"
    except (FileNotFoundError, OSError) as exc:
        logger.warning("xray api command failed: %s", exc)
        return 1, "", str(exc)


async def add_outbound(outbound: Dict[str, Any]) -> bool:
    """Add an outbound to running xray via API (writes temp file).

    Idempotent: if xray reports "existing tag found", we remove the old
    outbound and retry once. This matters for NodeCircle rotations — the
    tag may already exist from the previous incarnation.
    """
    import tempfile, os
    tag = outbound.get("tag")
    payload = json.dumps({"outbounds": [outbound]})
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        f.write(payload)
        tmp_path = f.name
    try:
        rc, out, err = await _run_api("ado", tmp_path)
        if rc != 0 and tag and "existing tag found" in err:
            logger.debug("xray api: tag %s already exists — removing and retrying", tag)
            await remove_outbound(tag)
            rc, out, err = await _run_api("ado", tmp_path)
        if rc != 0:
            logger.warning("xray api ado failed: %s", err.strip())
            return False
        logger.debug("xray api: added outbound %s", tag)
        return True
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


async def remove_outbound(tag: str) -> bool:
    """Remove an outbound from running xray by tag."""
    rc, out, err = await _run_api("rmo", tag)
    if rc != 0:
        logger.debug("xray api rmo failed for %s: %s", tag, err.strip())
        return False
    logger.debug("xray api: removed outbound %s", tag)
    return True


async def add_routing_rules(rules: List[Dict[str, Any]]) -> bool:
    """Add routing rules to running xray."""
    payload = json.dumps({"rule": rules})
    rc, out, err = await _run_api("adrules", f"--json={payload}")
    if rc != 0:
        logger.warning("xray api adrules failed: %s", err.strip())
        return False
    return True


async def remove_routing_rules(rule_tags: List[str]) -> bool:
    """Remove routing rules by their tags."""
    for tag in rule_tags:
        rc, out, err = await _run_api("rmrules", tag)
        if rc != 0:
            logger.debug("xray api rmrules failed for %s: %s", tag, err.strip())
    return True


async def balancer_is_pinned(balancer_tag: str, expected_tag: str) -> bool:
    """Read the override itself, never a similarly named entry in Selects."""
    rc, out, _ = await _run_api("bi", balancer_tag)
    if rc:
        return False
    _, marker, tail = out.partition("Selecting Override:")
    if not marker:
        return False
    rows = tail.partition("- Selects:")[0].strip().splitlines()
    return len(rows) == 1 and rows[0].split() == ["1", expected_tag]


async def override_balancer(balancer_tag: str, outbound_tags: List[str]) -> bool:
    """Override which outbound a balancer selects (bo = balancer override).

    xray 26.x usage: `xray api bo [--server=…] -b <balancer> <outboundTag…>`
    — the balancer tag MUST be passed via the `-b` flag, not positionally
    (a bare positional gives "balancer tag not specified"). This pins the
    balancer to a specific member, which is how NodeCircle rotation hot-swaps
    the active node with zero restart (live connections keep their current
    outbound; only new ones use the override target).
    """
    # Xray accepts an override even when its target was never loaded. That
    # produces a successful CLI exit and broken traffic on every connection.
    if len(outbound_tags) != 1:
        return False
    target = outbound_tags[0]
    rc, raw, _ = await _run_api("lso")
    if rc:
        return False
    try:
        # The complete inventory can contain credentials. Never log it.
        if not any(item.get("tag") == target for item in json.loads(raw)["outbounds"]):
            return False
    except (ValueError, KeyError, TypeError, AttributeError):
        return False
    rc, _, err = await _run_api("bo", "-b", balancer_tag, target)
    if rc != 0:
        logger.debug("xray api bo failed: %s", err.strip())
        return False
    return await balancer_is_pinned(balancer_tag, target)


async def pin_when_ready(balancer: str, target: str, *, wait: float = 8.0) -> bool:
    """Wait for the new Xray process to finish loading its routing service."""
    end = asyncio.get_running_loop().time() + wait
    delay = 0.2
    while True:
        if await is_api_available() and await override_balancer(balancer, [target]):
            return True
        if asyncio.get_running_loop().time() >= end:
            logger.warning("%s not pinned to %s via API, retaining configured fallback", balancer, target)
            return False
        await asyncio.sleep(delay)
        delay = min(delay * 2, 1.0)


async def is_api_available() -> bool:
    """Check if xray stats API is reachable."""
    rc, out, err = await _run_api("statssys")
    return rc == 0
