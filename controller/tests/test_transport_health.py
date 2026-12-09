import asyncio

from controller.app.transport import Transports


def test_transient_probe_failure_preserves_stream_and_unstable_recovery_stays_on_backup():
    routes = Transports()
    stream = asyncio.Event()
    routes.wg_streams["office"] = {stream}

    routes.wg_unavailable("office")
    routes.wg_healthy("office")
    routes.wg_unavailable("office")
    assert not stream.is_set()
    assert "office" not in routes.recovery

    routes.wg_unavailable("office")
    assert stream.is_set()
    routes.wg_healthy("office")
    routes.wg_healthy("office")
    routes.wg_unavailable("office")
    routes.wg_healthy("office")
    routes.wg_healthy("office")
    assert "office" in routes.recovery
    routes.wg_healthy("office")
    assert "office" not in routes.recovery
