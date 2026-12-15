""".github/workflows/release.yml: how the publish job moves `release`.

The push step's script runs here against a `git` that records its call,
so the tests hold what the step pushes, with what, and what it leaves.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "release.yml"
SHA = "0123456789abcdef0123456789abcdef01234567"
KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nnot-a-key\n-----END OPENSSH PRIVATE KEY-----"

# Records its arguments and the ssh command, copies the identity file
# while it exists, and exits as GIT_EXIT says.
FAKE_GIT = """#!/bin/bash
printf '%s\\n' "$@" > "$RECORD/args"
printf '%s' "${GIT_SSH_COMMAND:-}" > "$RECORD/ssh"
identity="$(printf '%s' "${GIT_SSH_COMMAND:-}" | sed -n 's/^ssh -i \\([^ ]*\\) .*/\\1/p')"
if [ -n "$identity" ]; then
  printf '%s' "$identity" > "$RECORD/identity"
  cat "$identity" > "$RECORD/key"
  stat -c %a "$identity" > "$RECORD/mode" 2>/dev/null || stat -f %Lp "$identity" > "$RECORD/mode"
fi
exit "${GIT_EXIT:-0}"
"""


def _steps() -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = yaml.safe_load(WORKFLOW.read_text())["jobs"]["publish"]["steps"]
    return steps


def _push_step() -> dict[str, Any]:
    (step,) = [s for s in _steps() if s.get("name") == "fast-forward release"]
    return step


def _run(tmp_path: Path, *, key: str, git_exit: int = 0) -> tuple[subprocess.CompletedProcess[str], Path]:
    record = tmp_path / "record"
    record.mkdir()
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text(FAKE_GIT)
    (fake / "git").chmod(0o755)
    env = {
        "PATH": f"{fake}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path),
        "RECORD": str(record),
        "GIT_EXIT": str(git_exit),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "SHA": SHA,
        "RELEASE_DEPLOY_KEY": key,
        "REPOSITORY": "acme/guidelines",
    }
    # The runner's shell for a `run` step.
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", _push_step()["run"]],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, record


def test_with_the_key_the_push_is_the_keys_and_a_plain_fast_forward(tmp_path: Path) -> None:
    result, record = _run(tmp_path, key=KEY)
    assert result.returncode == 0, result.stderr
    assert (record / "args").read_text().splitlines() == [
        "push",
        "ssh://git@github.com/acme/guidelines.git",
        f"{SHA}:refs/heads/release",
    ]
    assert "IdentitiesOnly=yes" in (record / "ssh").read_text()
    assert (record / "key").read_text() == KEY + "\n"
    assert (record / "mode").read_text().strip() == "600"
    assert "deploy key" in (tmp_path / "summary").read_text()


@pytest.mark.parametrize("git_exit", [0, 1])
def test_the_key_is_not_printed_and_its_file_is_gone_when_the_step_ends(tmp_path: Path, git_exit: int) -> None:
    result, record = _run(tmp_path, key=KEY, git_exit=git_exit)
    assert result.returncode == git_exit
    assert not Path((record / "identity").read_text()).exists()
    assert "not-a-key" not in result.stdout + result.stderr
    summary = tmp_path / "summary"
    assert not summary.exists() or "not-a-key" not in summary.read_text()


def test_without_the_key_the_push_is_the_jobs_token(tmp_path: Path) -> None:
    result, record = _run(tmp_path, key="")
    assert result.returncode == 0, result.stderr
    assert (record / "args").read_text().splitlines() == ["push", "origin", f"{SHA}:refs/heads/release"]
    assert (record / "ssh").read_text() == ""
    assert not (record / "identity").exists()
    assert "job's token" in (tmp_path / "summary").read_text()


def test_the_key_reaches_the_push_step_alone() -> None:
    text = WORKFLOW.read_text()
    assert text.count("secrets.RELEASE_DEPLOY_KEY") == 1
    assert "secrets: inherit" not in text
    push = _push_step()
    assert push["env"]["RELEASE_DEPLOY_KEY"] == "${{ secrets.RELEASE_DEPLOY_KEY }}"
    assert [s for s in _steps() if "RELEASE_DEPLOY_KEY" in str(s)] == [push]


def _rule_check(job: dict[str, Any]) -> dict[str, Any]:
    (step,) = [s for s in job["steps"] if "protection_rules" in s.get("run", "")]
    return step


def test_the_job_that_reads_the_key_waits_in_the_approval_environment() -> None:
    """The key is the `human-approval` environment's secret, so the job
    that reads it declares that environment, and nothing else names it:
    no run reads the key before a reviewer approves."""
    jobs: dict[str, dict[str, Any]] = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert [name for name, job in jobs.items() if "RELEASE_DEPLOY_KEY" in str(job)] == ["publish"]
    assert jobs["publish"]["environment"] == "human-approval"
    for workflow in sorted(WORKFLOW.parent.glob("*.y*ml")):
        text = workflow.read_text()
        assert "secrets: inherit" not in text, workflow.name
        if workflow != WORKFLOW:
            # A comment may name the key; no expression or script does.
            code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            assert "RELEASE_DEPLOY_KEY" not in code, workflow.name


def test_one_release_asks_one_approval_and_the_rule_is_checked_first() -> None:
    """Only `publish` waits, and the job it needs refuses first while the
    environment has no required reviewer, with human-approval.yml's own
    check: without the rule the wait would pass with nobody asked."""
    jobs: dict[str, dict[str, Any]] = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert [name for name, job in jobs.items() if "environment" in job] == ["publish"]
    assert not [name for name, job in jobs.items() if "uses" in job]
    assert jobs["publish"]["needs"] == "version"
    check = _rule_check(jobs["version"])
    assert check["env"]["ENVIRONMENT"] == jobs["publish"]["environment"]
    assert "if" not in check
    assert jobs["version"]["permissions"]["actions"] == "read"
    approval = yaml.safe_load((WORKFLOW.parent / "human-approval.yml").read_text())["jobs"]
    assert check["run"] == _rule_check(approval["rule"])["run"]


def test_no_push_of_the_workflow_is_forced() -> None:
    pushes = re.findall(r"^\s*git push .*$", WORKFLOW.read_text(), flags=re.MULTILINE)
    assert len(pushes) == 2
    for push in pushes:
        assert "--force" not in push and " -f" not in push and "+" not in push
        assert push.rstrip().endswith('"$SHA:refs/heads/release"')
