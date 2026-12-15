"""The repository's own workflows sign in to Docker Hub for a pull alone.

Docker Hub refuses an anonymous pull past a limit the runner's address
shares, so each job that starts a compose stack or builds an image signs in
first. The sign-in leaves the token in the runner's Docker config, where any
process of the job reads it. So the job pulls what it needs and signs out
before a step runs the repository's code.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
SIGNED_IN = "env.DOCKERHUB_SIGN_IN == 'true'"
SIGN_IN_FLAG = "${{ vars.DOCKERHUB_USERNAME != '' && secrets.DOCKERHUB_TOKEN != '' }}"
PULL = "docker compose -f scaffold/acme_root/deployment/local/docker-compose.yml pull --quiet"
BUILD = re.compile(r"docker build \S.*")
STARTS_A_CONTAINER = ("make infra-up", "release_before.sh", "docker build", "docker/build-push-action@")


def docker_jobs() -> list[tuple[str, dict]]:
    """Each job of each workflow that starts a stack or builds an image."""
    yaml = pytest.importorskip("yaml")
    found = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            steps = [str(s.get("run", "")) + str(s.get("uses", "")) for s in job.get("steps", [])]
            if any(mark in step for step in steps for mark in STARTS_A_CONTAINER):
                found.append((f"{path.name}:{name}", job))
    return found


def test_a_job_that_pulls_an_image_is_signed_in_to_docker_hub_for_the_pull_alone():
    jobs = docker_jobs()
    assert [name for name, _ in jobs] == [
        "benchmark.yml:benchmark",
        "ci.yml:scaffold-integration",
        "ci.yml:scaffold-release-before",
    ]
    for name, job in jobs:
        steps = job["steps"]
        sign_in = [i for i, s in enumerate(steps) if "docker/login-action@" in s.get("uses", "")]
        sign_out = [i for i, s in enumerate(steps) if s.get("run") == "docker logout"]
        assert len(sign_in) == 1 and len(sign_out) == 1, name
        assert job["env"]["DOCKERHUB_SIGN_IN"] == SIGN_IN_FLAG, name
        assert steps[sign_in[0]]["if"] == SIGNED_IN, name
        # The username is a variable: a job output that holds a secret's
        # value is dropped.
        assert steps[sign_in[0]]["with"] == {
            "username": "${{ vars.DOCKERHUB_USERNAME }}",
            "password": "${{ secrets.DOCKERHUB_TOKEN }}",
        }, name
        assert steps[sign_out[0]]["if"] == f"always() && {SIGNED_IN}", name
        between = steps[sign_in[0] + 1 : sign_out[0]]
        assert len(between) == 1, name
        if name.startswith("benchmark.yml"):
            # The build's steps run inside BuildKit, with no registry credential.
            assert BUILD.fullmatch(between[0]["run"]), name
        else:
            # The pull comes before every other step but the checkout, so no
            # package the job installs is there to read the token.
            assert sign_in[0] == 1 and "actions/checkout@" in steps[0]["uses"], name
            assert between[0]["run"] == PULL and between[0]["if"] == SIGNED_IN, name
    text = "".join(path.read_text(encoding="utf-8") for path in sorted(WORKFLOWS.glob("*.yml")))
    assert "secrets.DOCKERHUB_USERNAME" not in text
    assert text.count("secrets.DOCKERHUB_TOKEN") == 2 * len(jobs)
    assert text.count("DOCKERHUB_TOKEN") == text.count("secrets.DOCKERHUB_TOKEN") + text.count("the secret DOCKERHUB_TOKEN")
