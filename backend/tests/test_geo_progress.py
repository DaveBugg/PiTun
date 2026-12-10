"""Tests for the geo-update live progress endpoint (since v1.3.0-beta.6).

Verifies the in-process state singleton, the API surface, and the
per-file error containment (one file failing doesn't abort the others).
"""
from __future__ import annotations

import asyncio
import os
import time
from datetime import timezone
from unittest.mock import AsyncMock, patch

import pytest


class TestGeoProgressState:
    """Direct tests against the singleton — no FastAPI involved."""

    def setup_method(self):
        # Module-level state leaks across tests; reset by starting a
        # fresh empty job and immediately marking it finished.
        from app.core import geo_progress
        geo_progress._state = geo_progress.GeoUpdateState()

    def test_initial_state_is_inactive(self):
        from app.core import geo_progress
        s = geo_progress.get_state()
        assert s.active is False
        assert s.files == {}

    def test_start_job_seeds_queued_files(self):
        from app.core import geo_progress
        job_id = geo_progress.start_job(["geoip", "geosite"])
        s = geo_progress.get_state()
        assert s.job_id == job_id
        assert s.active is True
        assert set(s.files.keys()) == {"geoip", "geosite"}
        assert all(f.stage == "queued" for f in s.files.values())

    def test_lifecycle_transitions(self):
        from app.core import geo_progress
        geo_progress.start_job(["geoip"])
        geo_progress.set_stage("geoip", "downloading", source_url="http://x/y")
        geo_progress.update_bytes("geoip", 1024, 4096)
        geo_progress.set_stage("geoip", "verifying")
        geo_progress.mark_done("geoip")
        geo_progress.mark_tag_cache_refreshed()
        geo_progress.finish()

        s = geo_progress.get_state()
        f = s.files["geoip"]
        assert f.stage == "done"
        assert f.bytes_downloaded == 1024
        assert f.bytes_total == 4096
        assert f.source_url == "http://x/y"
        assert f.started_at is not None
        assert f.finished_at is not None
        assert s.tag_cache_refreshed is True
        assert s.active is False  # finished_at set

    def test_set_error_isolates_file(self):
        from app.core import geo_progress
        geo_progress.start_job(["geoip", "geosite"])
        geo_progress.set_stage("geoip", "downloading")
        geo_progress.set_error("geoip", "HTTPStatusError: 404")
        geo_progress.mark_done("geosite")

        s = geo_progress.get_state()
        assert s.files["geoip"].stage == "failed"
        assert "404" in s.files["geoip"].error
        assert s.files["geosite"].stage == "done"

    def test_unknown_file_name_is_noop(self):
        # Defensive — accidental typos in caller code shouldn't crash
        # the running download.
        from app.core import geo_progress
        geo_progress.start_job(["geoip"])
        geo_progress.set_stage("geosite", "downloading")  # not in job
        geo_progress.update_bytes("mmdb", 1, 2)            # not in job
        s = geo_progress.get_state()
        assert "geosite" not in s.files
        assert "mmdb" not in s.files


class TestGeoProgressEndpoint:
    """End-to-end through FastAPI — the read endpoint + the trigger
    endpoint's state-seeding behaviour."""

    def test_progress_endpoint_returns_idle_at_boot(
        self, client, admin_user, auth_headers,
    ):
        # Fresh `client` fixture means a fresh backend process (per
        # conftest), so the singleton is at its zero state.
        from app.core import geo_progress
        geo_progress._state = geo_progress.GeoUpdateState()

        resp = client.get("/api/geodata/update/progress", headers=auth_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["active"] is False
        assert body["files"] == {}

    def test_update_endpoint_seeds_progress_state_synchronously(
        self, client, admin_user, auth_headers,
    ):
        # Mock the actual download to a no-op so the test doesn't try
        # to fetch from GitHub. The endpoint should still seed the
        # progress state SYNCHRONOUSLY (before returning 202) so the
        # immediate poll right after .mutate() sees `active=true`.
        with (
            patch("app.core.geo.update_geoip", new=AsyncMock(return_value=None)),
            patch("app.core.geo.update_geosite", new=AsyncMock(return_value=None)),
            patch("app.core.geo.update_mmdb", new=AsyncMock(return_value=None)),
            patch("app.core.geo.refresh_tag_cache", new=lambda: None),
        ):
            resp = client.post(
                "/api/geodata/update",
                json={"type": "geoip"},
                headers=auth_headers,
            )
            assert resp.status_code == 202
            assert resp.json()["job_id"]

            # Immediately check progress — must already have the geoip
            # row with `queued` (or beyond, if the background task
            # already raced ahead). Either way, the file MUST be
            # present and the job_id MUST match.
            prog = client.get(
                "/api/geodata/update/progress", headers=auth_headers,
            ).json()
            assert prog["job_id"] == resp.json()["job_id"]
            assert "geoip" in prog["files"]
            # Should be 'queued' or any later stage; NOT empty.
            assert prog["files"]["geoip"]["stage"] in (
                "queued", "downloading", "verifying", "applying", "done",
            )

    def test_custom_sources_survive_preset_switches(self, client, auth_headers):
        path = "/api/system/settings"

        def save(**fields):
            assert client.patch(path, json=fields, headers=auth_headers).status_code == 204

        custom = {"geoip_url": "https://example.test/own.dat?key=private",
                  "geosite_url": "https://example.test/sites.dat",
                  "geoip_mmdb_url": "https://example.test/own.mmdb"}
        preset = {key: f"https://example.test/preset/{key}" for key in custom}
        save(**custom)
        version = client.get(path, headers=auth_headers).json()["geo_sources_version"]
        save(geo_profile_action="remember", expected_geo_version=version, **preset)
        stale = client.patch(path, headers=auth_headers, json={
            **preset, "geoip_url": "https://example.test/stale.dat",
            "geo_profile_action": "remember", "expected_geo_version": version,
        })
        assert stale.status_code == 409
        assert client.get(path, headers=auth_headers).json()["geoip_url"] == preset["geoip_url"]
        save(geoip_url="https://example.test/next.dat")
        response = client.get(path, headers=auth_headers)
        assert response.json()["has_custom_geo_profile"] is True
        assert "key=private" not in response.text
        save(geo_profile_action="restore")
        settings = client.get(path, headers=auth_headers).json()
        assert {k: settings[k] for k in custom} == custom
        save(geosite_url="https://example.test/revised.dat", geoip_mmdb_url="")
        save(geo_profile_action="remember", **preset)
        save(geo_profile_action="restore")
        settings = client.get(path, headers=auth_headers).json()
        assert settings["geosite_url"] == "https://example.test/revised.dat"
        assert settings["geoip_mmdb_url"] is None

    def test_custom_restore_rejects_missing_mixed_or_invalid_data(self, client, auth_headers, session):
        from app.models import Settings
        path = "/api/system/settings"

        def save(**fields):
            return client.patch(path, json=fields, headers=auth_headers).status_code

        url = "https://example.test/unchanged.dat"
        assert save(geoip_url=url) == 204
        assert save(geo_profile_action="restore") == 409
        assert save(geo_profile_action="restore", geosite_url=url) == 400
        assert save(geo_profile_action="remember", geoip_url="") == 400
        assert save(geo_profile_action="unknown") == 422
        session.add(Settings(key="custom_geo_sources", value='{"operating_mode":"router"}'))
        session.commit()
        assert save(geo_profile_action="restore") == 409
        settings = client.get(path, headers=auth_headers).json()
        assert settings["geoip_url"] == url
        assert settings["has_custom_geo_profile"] is False
        assert settings["operating_mode"] == "gateway"

    def test_manual_updates_use_saved_sources_and_allow_one_off_override(
        self, client, auth_headers,
    ):
        saved = {
            "geoip_url": "https://example.test/geoip.dat",
            "geosite_url": "https://example.test/geosite.dat",
            "geoip_mmdb_url": "https://example.test/country.mmdb",
        }
        override = "https://example.test/alternate.mmdb"
        response = client.patch("/api/system/settings", json=saved, headers=auth_headers)
        assert response.status_code == 204
        all_sources = {
            "geoip": saved["geoip_url"],
            "geosite": saved["geosite_url"],
            "mmdb": saved["geoip_mmdb_url"],
        }

        with (
            patch("app.core.geo._download_file", new_callable=AsyncMock) as download,
            patch("app.core.geo.refresh_tag_cache"),
        ):
            for payload, expected in (
                ({}, all_sources),
                ({"type": "mmdb", "mmdb_url": override}, {"mmdb": override}),
                ({"type": "mmdb"}, {"mmdb": saved["geoip_mmdb_url"]}),
            ):
                download.reset_mock()
                response = client.post("/api/geodata/update", json=payload, headers=auth_headers)
                assert response.status_code == 202
                actual = {call.kwargs["progress_name"]: call.args[0] for call in download.await_args_list}
                assert actual == expected

    def test_concurrent_update_returns_409(
        self, client, admin_user, auth_headers,
    ):
        """A second `POST /api/geodata/update` while a previous job is
        still active must return 409 with the existing job_id, NOT
        start a second background task. Without this guard, double-
        clicking the UI's "Update" button raced two downloads on the
        same `.tmp` path → first one renamed → second tried to rename
        a now-gone file → `FileNotFoundError`.

        TestClient runs FastAPI's BackgroundTasks synchronously after
        each response, so we can't realistically time two POSTs to
        overlap. Instead we manually drive `geo_progress` into the
        active state and verify the endpoint refuses entry. That's
        what the real "second click while first is running" scenario
        looks like at the geo_progress layer."""
        from app.core import geo_progress

        # Simulate "first job already kicked off and downloading"
        job_id = geo_progress.start_job(["geoip"])
        geo_progress.set_stage("geoip", "downloading")
        assert geo_progress.get_state().active, "test setup invariant failed"

        try:
            r = client.post(
                "/api/geodata/update",
                json={"type": "geoip"},
                headers=auth_headers,
            )
            assert r.status_code == 409, (
                f"expected 409 Conflict on concurrent update, got "
                f"{r.status_code}: {r.text!r}"
            )
            body = r.json()
            detail = body.get("detail")
            # The error body is a dict — assert job_id is reported back
            # so the UI can poll the existing job's progress instead of
            # spinning up a duplicate.
            assert isinstance(detail, dict), f"detail not dict: {detail!r}"
            assert detail.get("job_id") == job_id
            assert "in progress" in detail.get("error", "").lower()
        finally:
            # Clean up so we don't leak active state into other tests
            geo_progress.finish()


@pytest.mark.parametrize("initial_download", [True, False])
def test_scheduled_updates_use_saved_sources(initial_download, engine, session, tmp_path, monkeypatch):
    from app.core import geo_scheduler
    from app.models import Settings

    geoip_file = tmp_path / "geoip.dat"
    if not initial_download:
        geoip_file.touch()
        expired = time.time() - 3 * 86_400
        os.utime(geoip_file, (expired, expired))

    saved = {
        "geoip_url": "https://example.test/geoip.dat",
        "geosite_url": "https://example.test/geosite.dat",
        "geoip_mmdb_url": "https://example.test/country.mmdb",
        "geo_update_interval_days": "1",
        "geo_update_window_start": "0",
        "geo_update_window_end": "24",
    }
    session.add_all(Settings(key=key, value=value) for key, value in saved.items())
    session.commit()
    monkeypatch.setattr(geo_scheduler.settings, "xray_geoip_path", str(geoip_file))
    monkeypatch.setattr(geo_scheduler, "get_async_engine", lambda: engine[1])
    monkeypatch.setattr(geo_scheduler, "ZoneInfo", lambda _: timezone.utc)

    with (
        patch("app.core.geo._download_file", new_callable=AsyncMock) as download,
        patch("app.core.events.record_event", new_callable=AsyncMock),
    ):
        asyncio.run(geo_scheduler.GeoScheduler()._tick())

    assert {call.kwargs["progress_name"]: call.args[0] for call in download.await_args_list} == {
        "geoip": saved["geoip_url"],
        "geosite": saved["geosite_url"],
        "mmdb": saved["geoip_mmdb_url"],
    }
