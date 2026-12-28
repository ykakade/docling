# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize(
    ("message", "version"),
    [
        ("docs: update examples", None),
        ("fix(pdf): preserve captions (#42)", "2.3.5"),
        ("perf: reduce allocations", "2.3.5"),
        ("feat: support new format", "2.4.0"),
        ("feat!: remove legacy API", "3.0.0"),
    ],
)
def test_release_preview(tmp_path: Path, message: str, version: str | None) -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/cd.yml").read_text())
    steps = workflow["jobs"]["pre-release-check"]["steps"]
    preview = next(step["run"] for step in steps if step.get("id") == "version_check")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    git("remote", "add", "origin", "https://github.com/example/project.git")
    shutil.copy(root / "pyproject.toml", tmp_path)
    git("add", "pyproject.toml")
    git("commit", "-m", "feat: previous feature")
    git("tag", "v2.3.4")
    git("commit", "--allow-empty", "-m", message)
    head = git("rev-parse", "HEAD")

    output = tmp_path.parent / f"{tmp_path.name}.outputs"
    subprocess.run(
        ["bash", "-e", "-c", preview],
        cwd=tmp_path,
        env={
            **os.environ,
            "GITHUB_OUTPUT": str(output),
            "GIT_ALLOW_PROTOCOL": "",
            "UV_PROJECT_ENVIRONMENT": sys.prefix,
        },
        check=True,
    )
    assert git("rev-parse", "HEAD") == head
    assert git("tag") == "v2.3.4"
    assert not git("status", "--porcelain")
    result = output.read_text()
    if version is None:
        assert "released=false" in result
    else:
        assert "released=true" in result
        assert f"version={version}\n" in result
        notes = result.split("release_notes<<", 1)[1]
        assert message.split(": ")[1].split(" (#")[0].lower() in notes.lower()
        assert "previous feature" not in notes.lower()
