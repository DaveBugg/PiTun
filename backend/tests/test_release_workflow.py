"""Regression tests for the publication steps skipped by manual builds."""
import json
import os
from pathlib import Path
import runpy
import subprocess
from unittest.mock import patch

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
PREPARE = ROOT / ".github/scripts/prepare_release.py"
WORKFLOW = ROOT / ".github/workflows/release.yml"
TAG = "v2.0.0"
STEPS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["bundle"]["steps"]


@pytest.fixture
def prepare(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/project")
    monkeypatch.setenv("GITHUB_REF_NAME", TAG)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))

    def run(*responses, prerelease=False):
        monkeypatch.setenv("PRERELEASE", str(prerelease).lower())
        with patch("subprocess.check_output", side_effect=responses) as gh:
            runpy.run_path(str(PREPARE), run_name="__main__")
        return gh.call_args_list, Path("output").read_text().splitlines()

    return run


@pytest.mark.parametrize("prerelease", [False, True])
def test_new_release_gets_notes_once(prepare, prerelease):
    notes = "## v2.0.0\n\nRelease highlights\n"
    Path("RELEASE_NOTES.md").write_text(notes, encoding="utf-8")
    draft = {"id": 42, "tag_name": TAG, "draft": True}
    calls, output = prepare(b"[[]]", json.dumps(draft), prerelease=prerelease)
    assert len(calls) == 2
    assert "POST" in calls[1].args[0]
    assert json.loads(calls[1].kwargs["input"]) == {
        "tag_name": TAG, "name": TAG, "draft": True, "prerelease": prerelease,
        "body": notes, "generate_release_notes": True,
    }
    assert output == ["id=42", "created=true"]


@pytest.mark.parametrize("draft,body", [(False, "Edited"), (False, ""), (True, "Draft")])
def test_existing_release_only_requires_a_lookup(prepare, draft, body):
    pages = [
        [{"tag_name": "v2.0.00"}],
        [{"id": 17, "tag_name": TAG, "draft": draft, "body": body}],
    ]
    calls, output = prepare(json.dumps(pages))
    assert len(calls) == 1
    assert "--paginate" in calls[0].args[0]
    assert output == ["id=17", "created=false"]


def test_failed_or_ambiguous_lookup_stops_publication(prepare):
    with pytest.raises(subprocess.CalledProcessError):
        prepare(subprocess.CalledProcessError(1, "gh"))
    with pytest.raises(SystemExit, match="Multiple releases"):
        prepare(json.dumps([[{"tag_name": TAG}, {"tag_name": TAG}]]))
    assert not Path("output").exists()


def test_upload_cannot_supply_notes_or_publish_an_existing_draft():
    lookup = next(step for step in STEPS if step.get("id") == "release")
    assert "github.event_name == 'push'" in lookup["if"]
    assert "refs/tags/v" in lookup["if"]
    assert lookup["run"] == "python3 .github/scripts/prepare_release.py"
    upload = next(step for step in STEPS if step.get("id") == "assets")
    assert upload["if"] == "steps.release.outputs.id != ''"
    assert upload["with"] == {
        "tag_name": "${{ github.ref_name }}", "draft": True,
        "fail_on_unmatched_files": True, "files": "release/*",
    }
    publish = STEPS[STEPS.index(upload) + 1]
    assert publish["env"]["CREATED"] == "${{ steps.release.outputs.created }}"
    assert publish["env"]["UPLOAD_ID"] == "${{ steps.assets.outputs.id }}"


@pytest.mark.skipif(os.name == "nt", reason="The publication step runs in Bash on Linux")
@pytest.mark.parametrize("latest", ["true", "false"])
def test_only_publish_a_new_draft_after_matching_upload(latest):
    upload = next(step for step in STEPS if step.get("id") == "assets")
    script = STEPS[STEPS.index(upload) + 1]["run"]

    def run(created, upload_id):
        return subprocess.run(
            ["/bin/bash", "-eu", "-c", 'gh() { echo "$*"; }\n' + script],
            env={"GITHUB_REPOSITORY": "example/project", "CREATED": created,
                 "RELEASE_ID": "42", "UPLOAD_ID": upload_id, "MAKE_LATEST": latest},
            text=True, capture_output=True,
        )

    existing = run("false", "42")
    assert existing.returncode == 0 and not existing.stdout
    mismatch = run("true", "17")
    assert mismatch.returncode != 0 and "PATCH" not in mismatch.stdout
    new = run("true", "42")
    assert new.returncode == 0
    assert new.stdout.strip() == (
        "api --method PATCH repos/example/project/releases/42 "
        f"-F draft=false -f make_latest={latest} --silent"
    )
