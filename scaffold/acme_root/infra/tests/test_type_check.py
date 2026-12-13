"""The type check refuses each kind of error the workspace leans on it for.

Each file under `type_probes/` holds one error of one kind, written against
the workspace's own types, and `ty.toml` keeps the folder out of
`make typecheck`. One run of `ty check` over the probes, with the
workspace's configuration, names each probe's rule. A probe that passes
means the check no longer refuses its kind; a probe that names another
rule means its kind moved, or the workspace's imports no longer resolve."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROBES = Path(__file__).with_name("type_probes")

# Each probe, by its file's name, and the one rule ty names for it.
KINDS = {
    "missing_attribute": "missing-attribute",
    "wrong_argument_type": "invalid-argument-type",
    "missing_import": "import-not-found",
    "optional_unnarrowed": "missing-union-attribute",
    "wrong_return_type": "invalid-explicit-return",
    "abstract_instantiated": "abstract-class-instantiation",
    "frozen_model_assigned": "invalid-assignment",
    "unsupported_operator": "unsupported-operator",
    "not_subscriptable": "not-subscriptable",
    "invalid_type_form": "invalid-type-form",
}

DIAGNOSTIC = re.compile(r"^(?P<path>[^:\s]+\.py):\d+:\d+: \w+\[(?P<rule>[a-z-]+)\]", re.MULTILINE)


@pytest.fixture(scope="module")
def named() -> dict[str, set[str]]:
    """The rules `ty check` names in each probe, from one run over all of them."""
    probes = sorted(PROBES.glob("*.py"))
    ran = subprocess.run(
        [sys.executable, "-m", "ty", "check", "--output-format", "concise", "--no-progress"]
        + [str(probe.relative_to(ROOT)) for probe in probes],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert ran.returncode == 1, ran.stdout + ran.stderr
    rules: dict[str, set[str]] = {probe.stem: set() for probe in probes}
    for found in DIAGNOSTIC.finditer(ran.stdout):
        rules.setdefault(Path(found["path"]).stem, set()).add(found["rule"])
    return rules


def test_every_probe_is_a_kind_and_every_kind_has_a_probe() -> None:
    assert {probe.stem for probe in PROBES.glob("*.py")} == KINDS.keys()


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_type_check_refuses_each_kind(named: dict[str, set[str]], kind: str) -> None:
    assert named.get(kind) == {KINDS[kind]}
