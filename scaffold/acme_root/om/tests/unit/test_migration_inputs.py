"""The files that decide what the migrate task does to a database.

The deploy runs the migrate task only when a fingerprint of these files
changes (deployment/migration-inputs.json, read by the environment module).
A file that shapes the migration and is missing from the list would let a
release skip a migration the database lacks, so the list is held here to
the code: every migration file, and every module of this repository the
migrate command imports.
"""

import json
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[3]
INPUTS = ROOT / "deployment" / "migration-inputs.json"


def patterns() -> list[str]:
    return json.loads(INPUTS.read_text())["paths"]


def covered(path: str) -> bool:
    """Terraform's `fileset` semantics: `*` within one segment, `**` across
    any number, none included."""
    return any(PurePosixPath(path).full_match(pattern) for pattern in patterns())


def migration_files(root: Path) -> list[str]:
    """The files under om/migrations. Where the tree has git history, git
    lists them: tracked or not yet, since a copy fresh from its scaffold has
    staged nothing, and none its ignore rules hide. A tree with no history,
    such as one exported to run a check, is read from disk, less the bytecode
    Python writes beside a migration it imports."""
    try:
        subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"], cwd=root, capture_output=True, check=True
        )
    except OSError, subprocess.CalledProcessError:
        return sorted(
            path.relative_to(root).as_posix()
            for path in (root / "om" / "migrations").rglob("*")
            if path.is_file() and "__pycache__" not in path.relative_to(root).parts
        )
    return sorted(
        subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "om/migrations"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    )


def test_every_migration_file_is_an_input() -> None:
    files = migration_files(ROOT)
    assert files, "no migration files listed"
    missing = [path for path in files if not covered(path)]
    assert missing == [], f"migration files outside deployment/migration-inputs.json: {missing}"


@pytest.mark.parametrize("history", [True, False], ids=["a clone", "a tree with no history"])
def test_a_migration_file_outside_the_inputs_is_listed_with_history_or_without(
    tmp_path: Path, history: bool
) -> None:
    """Both listings find the file no input covers, and neither lists bytecode."""
    for name, text in {
        ".gitignore": "__pycache__/\n",
        "om/migrations/env.py": "",
        "om/migrations/__pycache__/env.cpython-314.pyc": "",
        "om/migrations/data/seed.json": "{}\n",
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    if history:
        subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    files = migration_files(tmp_path)
    assert files == ["om/migrations/data/seed.json", "om/migrations/env.py"]
    assert [path for path in files if not covered(path)] == ["om/migrations/data/seed.json"]


def test_every_module_the_migrate_command_imports_is_an_input() -> None:
    """The runner, the logins, the roles, and the settings the URLs come
    from; the migrations directory's env.py imports nothing beyond them. A
    fresh interpreter, so what other tests imported does not count."""
    probe = (
        "import json, sys\n"
        "import acme.om.storage.migrate\n"
        "print(json.dumps([m.__file__ for m in list(sys.modules.values())"
        " if getattr(m, '__file__', None)]))\n"
    )
    files = json.loads(
        subprocess.run(
            [sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout
    )
    ours = sorted(
        str(Path(f).resolve().relative_to(ROOT))
        for f in files
        if Path(f).resolve().is_relative_to(ROOT) and ".venv" not in Path(f).parts
    )
    assert "om/src/acme/om/storage/migrate.py" in ours
    missing = [path for path in ours if not covered(path)]
    assert missing == [], f"modules the migrate command imports, outside the inputs: {missing}"


def test_the_inputs_hold_no_compiled_or_stray_files() -> None:
    """A pattern by extension, so a developer's __pycache__ never changes the
    fingerprint a plan from a laptop computes."""
    for pattern in patterns():
        assert not pattern.endswith("**"), f"{pattern} would match compiled files"
