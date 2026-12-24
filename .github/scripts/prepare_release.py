"""Supply release notes only when creating a new draft for a tag."""

import json
import os
from pathlib import Path
import subprocess


def prepare(repo: str, tag: str, prerelease: bool) -> tuple[int, bool]:
    endpoint = f"repos/{repo}/releases"
    # A tag lookup alone can miss drafts. Include all pages and let API
    # failures abort the job before any upload or metadata change.
    pages = json.loads(subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", f"{endpoint}?per_page=100"]
    ))
    matches = [r for page in pages for r in page if r["tag_name"] == tag]
    if matches:
        if len(matches) != 1:
            raise SystemExit("Multiple releases match this tag. Check the drafts before retrying.")
        if matches[0]["draft"]:
            print("::warning::Existing draft will stay unpublished. Review it after upload.")
        return matches[0]["id"], False

    data = {
        "tag_name": tag,
        "name": tag,
        "draft": True,
        "prerelease": prerelease,
        "body": Path("RELEASE_NOTES.md").read_text(encoding="utf-8"),
        "generate_release_notes": True,
    }
    release = json.loads(subprocess.check_output(
        ["gh", "api", "--method", "POST", endpoint, "--input", "-"],
        input=json.dumps(data).encode(),
    ))
    if release["tag_name"] != tag or release["draft"] is not True:
        raise SystemExit("GitHub did not return the expected draft.")
    return release["id"], True


if __name__ == "__main__":
    release_id, created = prepare(
        os.environ["GITHUB_REPOSITORY"],
        os.environ["GITHUB_REF_NAME"],
        os.environ["PRERELEASE"] == "true",
    )
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"id={int(release_id)}", file=output)
        print(f"created={str(created).lower()}", file=output)
