"""Every knob is documented: each field of `InfraSettings` appears in
`.env.example` under its prefix, so a knob added to the settings and not
written down fails the fast gate. The file is read as text, the way a
developer reads it; a commented-out line documents a knob too."""

import re
from pathlib import Path

from acme.infra.impl.settings import SECRET_ENV_PREFIX, InfraSettings

PREFIX = InfraSettings.model_config.get("env_prefix", "")

NOT_A_KNOB = {
    "secret_overrides": f"the {SECRET_ENV_PREFIX}<ORG>_<NAME> family, shown by its example line",
}


def repository_root() -> Path:
    """The checkout this test runs in: the nearest folder above it with an
    `.env.example`, so a copy that is not yet a repository reads its own."""
    here = Path(__file__).resolve().parent
    return next(p for p in (here, *here.parents) if (p / ".env.example").is_file())


def documented_knobs(env_example: str) -> set[str]:
    """The names on `NAME=` and `#NAME=` lines."""
    return set(re.findall(r"^#?([A-Z][A-Z0-9_]*)=", env_example, flags=re.MULTILINE))


def test_every_infra_setting_is_in_env_example() -> None:
    documented = documented_knobs((repository_root() / ".env.example").read_text())
    # The override family is a tenant's: its example names the org in hex.
    assert any(
        re.fullmatch(rf"{SECRET_ENV_PREFIX}[0-9A-F]{{32}}_EXAMPLE_TOKEN", knob)
        for knob in documented
    )
    missing = sorted(
        f"{PREFIX}{field.upper()}"
        for field in InfraSettings.model_fields
        if field not in NOT_A_KNOB and f"{PREFIX}{field.upper()}" not in documented
    )
    assert not missing, f"settings fields absent from .env.example: {missing}"


def shown_numbers(env_example: str) -> dict[str, float]:
    """The number each `NAME=` or `#NAME=` line shows, by name."""
    return {
        name: float(value)
        for name, value in re.findall(
            r"^#?([A-Z][A-Z0-9_]*)=(-?[0-9]+(?:\.[0-9]+)?)\s*$", env_example, flags=re.MULTILINE
        )
    }


def test_every_number_env_example_shows_is_its_default() -> None:
    """`.env.example` is the one copy of a default that cannot read it, and a
    copied `.env` pins what it shows: a number there that is not its
    setting's default would change the setting it documents."""
    shown = shown_numbers((repository_root() / ".env.example").read_text())
    drifted = sorted(
        f"{knob}={shown[knob]:g}, default {info.default!r}"
        for field, info in InfraSettings.model_fields.items()
        if (knob := f"{PREFIX}{field.upper()}") in shown and shown[knob] != info.default
    )
    assert not drifted, f".env.example shows a number that is not its setting's default: {drifted}"
