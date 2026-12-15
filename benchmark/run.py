#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml==6.0.3",
#   "jsonschema==4.26.0",
#   "pydantic==2.13.5",
#   "anthropic==1.7.0",
#   "openai==3.17.0",
#   "google-genai==2.24.0",
#   "websockets==16.1.1",
# ]
# ///
# Pinned exactly: the harness installs in a step that holds no key, and the
# step that holds the keys runs what was installed there, never a newer one.
"""Run one scenario and have the frontier models judge what came out.

    uv run benchmark/run.py --scenario explain-tenancy --providers 7 --effort medium --repeat 1 --build
    uv run benchmark/run.py --scenario explain-tenancy --max-spend-usd 10 --build --preflight
    uv run benchmark/run.py --scenario create-full-system --runtime-config benchmark/runtime/lima/runtime-config.yaml \
      --rehearsal --out /tmp/rehearsals
    uv run benchmark/run.py --scenario create-full-system --runtime-config benchmark/runtime/lima/runtime-config.yaml \
      --with extras
    uv run benchmark/run.py judge --source benchmark/runs/<scenario>/<run folder> --dry-run
    uv run benchmark/run.py resume --source benchmark/runs/<scenario>/<run folder> --after scaffold --dry-run
    uv run benchmark/run.py list

Everything a run produced lands in one run folder, in its scenario's
folder under `--out`, the runs root: the resolved scenario, the streams
as they were written, the artifact, one file per judgement, and an
agentic judge's transcript beside it, `results.json` in the schema, and
`report.md`.

`--preflight` resolves the run as `--dry-run` does, then checks what it
needs, where it runs, before it spends anything (`harness/preflight.py`).
`--rehearsal` runs the scenario as it will really run, with every bound
cut small, after its preflight (`harness/rehearsal.py`). `--with <group>`
takes an optional group of the scenario's phases, which a run takes none
of by default.

`judge --source <run folder>` judges an earlier run's archived output
again with this checkout's judges, and runs no subject: the judgement
lands in a new run folder beside the source.

A run that judges or resumes another continues it: its `results.json`
and its report carry the chain it ends, each run folder from the first
with every stage it ran and what it spent, and the total
(`harness/chain.py`).

`resume --source <run folder> [--after <phase>]` starts a new run from
a phase's milestone: it restores what that phase left into a fresh
workspace, runs the phases after it, then the gates, the archive, and
the judges, and carries the earlier phases' records. A resume of a run
whose phases all ran resumes its judges: it runs those `--judges` names,
or by default those that did not answer, on the source's archived
output, and carries the other judgements.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import posixpath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

BENCHMARK = Path(__file__).resolve().parent
ROOT = BENCHMARK.parent
if str(BENCHMARK) not in sys.path:
    sys.path.insert(0, str(BENCHMARK))

from harness import archive as A  # noqa: E402
from harness import chain as CH  # noqa: E402
from harness import evidence as E  # noqa: E402
from harness import judge as J  # noqa: E402
from harness import phases as PH  # noqa: E402
from harness import preflight as PF  # noqa: E402
from harness import providers as P  # noqa: E402
from harness import redact as X  # noqa: E402
from harness import references as RF  # noqa: E402
from harness import rehearsal as RH  # noqa: E402
from harness import results as R  # noqa: E402
from harness import runtime as RT  # noqa: E402
from harness import scenario as S  # noqa: E402
from harness import versions as V  # noqa: E402
from harness.capture import CliStream, FrameSink  # noqa: E402

SCENARIOS = BENCHMARK / "scenarios"
SCHEMA = BENCHMARK / "schema" / "result.schema.json"
MODELS = BENCHMARK / "models.yaml"
DEFAULT_OUT = BENCHMARK / "runs"
# What a subject inherits beyond its private HOME and TMPDIR and its key.
PASSTHROUGH = ["PATH", "LANG", "LC_ALL", "SHELL", "TERM", "USER"]
# The paths of the checkout whose content decides a score: the plugin
# payload the subject reads, and the harness, its scenarios, and its
# fixtures. The run folders are the record, not an input.
VERSIONED = (*RT.PLUGIN_PAYLOAD, "benchmark", ":(exclude)benchmark/runs")
# The exit status of a run on a runtime its scenario does not list. Nothing
# was made or spent, and the benchmark workflow reads it as a scenario to
# skip, not one that failed.
NOT_LISTED = 7
# The exit status of a preflight that failed a check. Nothing was run and
# no paid endpoint was called.
PREFLIGHT_FAILED = 8
# The exit status of a rehearsal that did not prove the pipeline to its end:
# the run's spend cap cut it short, or a step it exists to prove did not happen.
REHEARSAL_UNPROVEN = 9
# The exit status of a run a repeat of which is marked: its subject named
# the benchmark's run folders in a tool call. The record is written, and a
# marked run folder is never checked in.
READ_RUNS = 10
# How long a command the harness runs where the subject runs may take: a
# checkpoint, the archive.
HELPER_TIMEOUT_S = 600
# The name a subject that runs no phases of its own gives its one session.
ONE_PHASE = "subject"
# The session the harness's own commands run in, a name no phase can take.
HARNESS_SESSION = "_harness"
# The folder of a repeat's artifacts that holds each phase's milestone, one folder per phase.
MILESTONES = "milestones"
# One run of a subject is an anecdote, so a run repeats it this many times
# when neither `--repeat` nor the scenario's `repeat` says otherwise.
REPEAT = 3
# What a skill subject's Claude Code runs with, on every runtime: its
# subagents and the commands it starts run in the foreground, so each
# result returns to the session that asked for it. In print mode, a task
# left in the background ends the main agent's turn, and the session
# never gives it back. The runtimes carry the subject's environment each
# their own way, so these reach it through `env` in its command, which
# every runtime runs as it is.
SUBJECT_ENV = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}
# What `make arch-check` runs in a tree a skill subject builds: arch-check
# from the staged plugin's checkers. The scaffold's Makefile sets
# `ARCH_CHECK ?=` to a uvx command that fetches this repository whole, at
# the release the tree pins, into the subject's HOME. A release can hold
# run folders: every finished tree of a scenario, the judges' gaps, and
# the review's report. `?=` lets the environment win, so no subject is
# handed them. The value is the scaffold's own line with its source
# changed, so arch-check still runs on the tree's Python. `$(shell ...)`
# is make's, and make is what reads the variable.
ARCH_CHECK = 'uvx --python "$(shell cat .python-version)" --from {checkers} arch-check'


def subject_vars(plugin: str | None) -> dict[str, str]:
    """The variables a skill subject's sessions, and the gates on its tree, run with: `SUBJECT_ENV` and `ARCH_CHECK`.

    `plugin` is the staged plugin as the subject sees it. With none, there
    is no `ARCH_CHECK`.
    """
    if not plugin:
        return dict(SUBJECT_ENV)
    checkers = shlex.quote(posixpath.join(plugin, "checkers"))
    return {**SUBJECT_ENV, "ARCH_CHECK": ARCH_CHECK.format(checkers=checkers)}


def subject_keys(scn: S.Scenario) -> list[str]:
    """The key names the subject's command reads. A `qa` subject runs no command."""
    return [] if scn.kind == "qa" else list(RT.SUBJECT_KEYS)


def subject_env(scn: S.Scenario, source: dict[str, str] | None = None) -> dict[str, str]:
    """The environment the subject is spawned from: no judge's key is ever in it.

    `claude -p` reads ANTHROPIC_API_KEY. The subject's value for it comes
    from SUBJECT_ANTHROPIC_API_KEY, a key of its own, so no judge's key is
    copied into the subject's environment, on any runtime.
    """
    source = dict(os.environ) if source is None else source
    env = RT.passthrough_env(PASSTHROUGH, source)
    for name in subject_keys(scn):
        value = source.get(RT.SUBJECT_KEYS[name])
        if value:
            env[name] = value
    return RT.scrub(env, source)[0]


def new_run_dir(folder: Path, scenario: str) -> tuple[str, Path]:
    """A run folder no other run has, made in `folder`, and its name.

    The name starts with the second and the scenario, so the folders sort
    by time. A random suffix tells apart two runs of one scenario started
    in the same second, and the folder is created only when it is not
    there yet, so no run ever writes into another's.
    """
    folder.mkdir(parents=True, exist_ok=True)
    while True:
        run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{scenario}-{uuid.uuid4().hex[:8]}"
        try:
            (folder / run_id).mkdir()
        except FileExistsError:
            continue
        return run_id, folder / run_id


def runs_folder(out: str | None, scenario: str, source: Path | None = None) -> Path:
    """The folder a new run folder goes in: its scenario's folder under the runs root `--out` names.

    With no `--out`, the root is `benchmark/runs`, and a run that judges or
    resumes another goes beside it, in its source's folder, so a chain
    stays in one folder.
    """
    if out:
        return Path(out).resolve() / scenario
    return source.parent if source is not None else DEFAULT_OUT / scenario


def refuse_fork(source: Path) -> int | None:
    """Exit 2, before anything is made or spent, when a run folder beside `source` already ran from it; None otherwise.

    A chain has one line, so it is one row; a run resumes or judges again
    from its newest folder (`harness.chain.fork`).
    """
    why = CH.fork(source)
    if why is None:
        return None
    print(f"{why}. No run folder was made, and nothing was spent", file=sys.stderr)
    return 2


def chain_of(source: Path, run: R.RunResult) -> dict[str, Any]:
    """The chain a run that continues `source` ends: the folders of the source's chain, then this run (`harness.chain`)."""
    folders, broken = CH.lineage(source)
    return CH.chain([*[(f.name, CH.record(f)) for f in folders], (run.run_id, run.as_dict())], broken)


def git_sha(path: Path) -> str:
    """The commit of a checkout, or an empty string when it is not one."""
    try:
        out = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def static_versions(target: Path | None, staged: Path | None, expected: Path | None) -> dict:
    """What a run can name before anything runs: the checkout, the target, and the expected findings.

    The target is hashed as the runtime staged it, the copy the subject
    reads; its recorded path is the one it was staged from.
    """
    return {
        "checkout": V.checkout(ROOT, VERSIONED),
        "claude_code": None,
        "image": None,
        "target": V.content(target, ROOT, staged),
        "expected": V.content(expected, ROOT),
    }


def probe_versions(scn: S.Scenario, rt: RT.BaseRuntime, claude: str) -> tuple[dict, list[str]]:
    """What only the runtime can answer: its Claude Code and its image. Returns them and the notes they call for.

    Claude Code is asked inside the runtime, because a container or another
    machine carries its own. Only a skill runs it. The image is asked only
    for a subject that runs a command: a qa subject never runs in it.
    """
    found: dict = {"claude_code": None, "image": rt.image_version() if scn.kind != "qa" else None}
    notes: list[str] = []
    if scn.kind == "skill":
        found["claude_code"] = rt.probe([claude, "--version"])
        if found["claude_code"] is None:
            notes.append(f"`{claude} --version` answered nothing in the {rt.name} runtime; the run does not know its Claude Code")
    if found["image"] is not None and found["image"]["id"] is None:
        notes.append(f"the image {found['image']['name']} has no id the engine reports")
    # The vm runtime copies what this machine staged, so the versions
    # describe what the subject read. An override replaces a copy with a
    # path the operator placed there, which no version describes.
    if isinstance(rt, RT.VmRuntime) and rt.plugin is not None and rt.vm.remote_plugin:
        notes.append(
            f"the plugin on the other machine is the one at {rt.vm.remote_plugin}, which the runtime config names; "
            "versions.checkout describes this machine's checkout, not that one"
        )
    if isinstance(rt, RT.VmRuntime) and rt.target is not None and rt.vm.remote_target:
        notes.append(
            f"the target on the other machine is the one at {rt.vm.remote_target}, which the runtime config names; "
            "versions.target and the judges' evidence describe the copy staged here, not that one"
        )
    return found, notes


def plugin_name(root: Path) -> str:
    """The plugin name of the checkout, which is how a skill is addressed."""
    manifest = root / ".claude-plugin" / "plugin.json"
    if manifest.exists():
        try:
            return str(json.loads(manifest.read_text(encoding="utf-8")).get("name") or "swe-guidelines")
        except json.JSONDecodeError:
            pass
    return "swe-guidelines"


def subject_prompt(scn: S.Scenario, target: str | None) -> str:
    """The prompt with the target in it, as the subject sees the target.

    `{target}` in the prompt is replaced with the path. A prompt that does
    not name it gets one sentence saying where the target is. The subject
    runs in its own empty workspace, so a target it is not told about is
    a target it never reads.
    """
    prompt = scn.subject.prompt
    if "{target}" in prompt:
        if not target:
            raise S.ScenarioError(f"scenario {scn.name}: the prompt names {{target}} and the run has no target")
        return prompt.replace("{target}", target)
    if target:
        return f"{prompt}\n\nThe checkout to work on is at {target}. Read it; do not change it."
    return prompt


def subject_model(scn: S.Scenario, flag: str | None, matrix: dict[str, Any]) -> str | None:
    """The model the subject runs on: the flag, else the scenario's, else the matrix's first.

    A skill runs `claude -p`, whose default model moves under the run; a
    score is only comparable to another on the same model, so the model is
    always pinned. A command subject runs what its argv says, and has no
    model unless the flag names one.
    """
    if flag:
        return flag
    if scn.subject.model:
        return scn.subject.model
    if scn.kind == "command":
        return None
    provider = "anthropic" if scn.kind == "skill" else P.name(P.parse(scn.subject.provider or "anthropic"))
    return J.models_for(matrix, provider)[0] or None


def phases_of(scn: S.Scenario) -> list[S.Phase]:
    """The sessions a skill subject runs: its phases, or one made of its prompt and its bounds."""
    if scn.subject.phases:
        return list(scn.subject.phases)
    return [
        S.Phase(
            name=ONE_PHASE,
            prompt=scn.subject.prompt,
            max_turns=scn.subject.max_turns,
            max_usd=scn.subject.max_usd or 0.0,
            timeout_s=scn.subject.timeout_s,
        )
    ]


def phase_prompt(scn: S.Scenario, phase: S.Phase, target: str | None) -> tuple[str, bool]:
    """A phase's prompt as the subject reads it, and whether it is given the target.

    A phase is told of the target only where its prompt names `{target}`,
    and nothing is added to its prompt but the handoff note's sentence
    when it is hinted. So a phase that is not told of the target, or of
    the note, reads only its prompt and what is in its working folder.
    """
    prompt = phase.prompt
    reads = "{target}" in prompt
    if reads:
        if not target:
            raise S.ScenarioError(f"scenario {scn.name}: phase {phase.name} names {{target}} and the run has no target")
        prompt = prompt.replace("{target}", target)
    if phase.hint:
        start = scn.subject.output if phase.cwd == "output" and scn.subject.output else "."
        prompt = f"{prompt.rstrip()}\n\n{PH.HINT.format(path=posixpath.relpath(PH.HANDOFF, start))}"
    return prompt, reads


def phase_argv(
    scn: S.Scenario,
    phase: S.Phase,
    name: str,
    plugin: str | None,
    target: str | None,
    claude: str = "claude",
    model: str | None = None,
    resume: str | None = None,
) -> list[str]:
    """The `claude -p` one session of a skill subject runs, with its bounds.

    The session writes every turn to stdout as a JSON line
    (`--output-format stream-json --verbose`). Claude Code holds the spend
    cap itself, and a turn cap only when the phase names one; it runs
    under `env` with `subject_vars`.
    A resumed session names the session it continues. A phase that starts
    in the output folder is started there by a shell, since the runtime
    starts every command in the workspace.

    `--max-budget-usd` counts only the spend of the call it is given to,
    so a resumed session's earlier spend is not counted against it, and a
    resumed phase's `max_usd` bounds that phase's own spend.
    `--include-partial-messages` is not passed. With it, Claude Code writes
    the main agent's raw stream events, whose `message_delta` carries its
    final output count, but never a helper agent's. The estimate would
    still miss the helpers' output, and the stream would take a line for
    every chunk the main agent streams.
    """
    if scn.subject.phases:
        prompt, reads = phase_prompt(scn, phase, target)
    else:
        # The workspace is the subject's working directory; the target is outside it.
        prompt, reads = f"/{name}:{scn.subject.skill} {subject_prompt(scn, target)}".strip(), bool(target)
    argv = [
        "env",
        *(f"{name}={value}" for name, value in subject_vars(plugin).items()),
        claude,
        "-p",
        prompt,
        "--plugin-dir",
        str(plugin),
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-budget-usd",
        f"{phase.max_usd:g}",
    ]
    # A turn count is no bound; a phase that names one passes it on.
    if phase.max_turns is not None:
        argv += ["--max-turns", str(phase.max_turns)]
    if model:
        argv += ["--model", model]
    if reads and target:
        argv += ["--add-dir", target]
    if scn.subject.allowed_tools:
        argv += ["--allowedTools", ",".join(scn.subject.allowed_tools)]
    if resume:
        argv += ["--resume", resume]
    if phase.cwd == "output" and scn.subject.output:
        argv = ["sh", "-c", PH.IN_FOLDER, "sh", scn.subject.output, *argv]
    return argv


def subject_argv(
    scn: S.Scenario, name: str, plugin: str | None, target: str | None, claude: str = "claude", model: str | None = None
) -> list[str]:
    """The command a subject of each kind runs; for a skill, its first session. `qa` runs no command.

    `plugin` and `target` are paths as the subject sees them, which the
    runtime answers: this machine's paths on the host, the mount points
    in a container, the copies in the run's folder on another machine.
    A command subject's `argv` has `{target}` and `{plugin}` filled in.
    """
    if scn.kind == "command":
        return [w.replace("{target}", target or "").replace("{plugin}", plugin or "") for w in scn.subject.argv]
    if scn.kind == "qa":
        return []
    return phase_argv(scn, phases_of(scn)[0], name, plugin, target, claude, model)


def envelope(stdout: str) -> dict[str, Any] | None:
    """The result of a `claude -p` session: its last `result` line, else the whole output read as one JSON object."""
    found = PH.final_result(stdout.split("\n"))
    if found is not None:
        return found
    try:
        data = json.loads(stdout.strip())
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def read_envelope(stdout: str) -> tuple[str, list[str], bool]:
    """The answer, the models, and the error flag of a `claude -p` session's result.

    The models are the keys of `modelUsage`: the models that answered, read
    back so a run records what ran and not only what it asked for. A
    result that a bound ended carries no answer. Output with no result is
    the answer as it is, with no model and no error.
    """
    data = envelope(stdout)
    if data is None or not (isinstance(data.get("result"), str) or data.get("type") == "result"):
        return stdout, [], False
    usage = data.get("modelUsage")
    models = sorted(str(m) for m in usage) if isinstance(usage, dict) else []
    answer = data["result"] if isinstance(data.get("result"), str) else ""
    return answer, models, data.get("is_error") is True


ENVELOPE_TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
# Each model's figures under a result's `modelUsage`, by the name its usage gives the same count.
MODEL_TOKENS = {
    "inputTokens": "input_tokens",
    "cacheCreationInputTokens": "cache_creation_input_tokens",
    "cacheReadInputTokens": "cache_read_input_tokens",
    "outputTokens": "output_tokens",
    "thinkingTokens": "thinking_tokens",
}


def token_count(value: Any) -> int | None:
    """A token count as an int, or None when the value is not one."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def envelope_thinking(usage: Any, models: Any) -> int | None:
    """The thinking tokens a session's result reports, or None when it reports none.

    The result's usage names them under `output_tokens_details`; each
    model in `modelUsage` names its own as `thinkingTokens`, so the sum is
    the fallback when the first is absent.
    """
    details = usage.get("output_tokens_details") if isinstance(usage, dict) else None
    total = token_count(details.get("thinking_tokens")) if isinstance(details, dict) else None
    if total is not None:
        return total
    per_model = (
        [token_count(m.get("thinkingTokens")) for m in models.values() if isinstance(m, dict)] if isinstance(models, dict) else []
    )
    found = [n for n in per_model if n is not None]
    return sum(found) if found else None


def model_usage_tokens(models: Any) -> dict[str, int]:
    """The tokens a result reports under `modelUsage`, summed over its models, by the names its usage gives them.

    Each model's figures count every agent of the session that ran on
    it, as its `costUSD` does. A count a model does not report is left
    out, and a result whose models report none gives nothing.
    """
    sums: dict[str, int] = {}
    for figures in (models if isinstance(models, dict) else {}).values():
        for key, name in MODEL_TOKENS.items():
            count = token_count(figures.get(key)) if isinstance(figures, dict) else None
            if count is not None:
                sums[name] = sums.get(name, 0) + count
    return sums


def read_envelope_spend(stdout: str) -> tuple[dict[str, int], float | None]:
    """The tokens and the cost in US dollars of a `claude -p` session's result.

    Claude Code prices its own run, caching included, as `total_cost_usd`;
    that figure is the subject's cost. The tokens are the ones it prices:
    each model's under `modelUsage`, summed, which count the session's
    helper agents as well as its main agent. The result's `usage` counts
    the main agent alone, so it is read only when no model reports a
    count. `input_tokens` is every input token, cached or not, with the
    cached ones also named on their own. `output_tokens` already counts
    the thinking, and `reasoning_tokens` names it, from the same figures:
    the sum of `thinkingTokens`; or, when `usage` is read, its
    `output_tokens_details.thinking_tokens`, else that sum. It has no key
    when the result reports neither. Output with no result spent nothing
    the run can see: no tokens, cost None.
    """
    data = envelope(stdout)
    if data is None:
        return {}, None
    counts = model_usage_tokens(data.get("modelUsage"))
    thinking = counts.pop("thinking_tokens", None)
    if not counts:
        raw = data.get("usage")
        counts = {k: v for k, v in (raw if isinstance(raw, dict) else {}).items() if token_count(v) is not None}
        thinking = envelope_thinking(raw, data.get("modelUsage"))
    usage: dict[str, int] = {}
    if counts:
        usage = {
            "input_tokens": sum(counts.get(k, 0) for k in ENVELOPE_TOKENS),
            "output_tokens": counts.get("output_tokens", 0),
            "cache_read_input_tokens": counts.get("cache_read_input_tokens", 0),
            "cache_creation_input_tokens": counts.get("cache_creation_input_tokens", 0),
        }
        if thinking is not None:
            usage["reasoning_tokens"] = thinking
    cost = data.get("total_cost_usd")
    return usage, (round(float(cost), 6) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None)


def stdout_of(stream_path: Path) -> str:
    """Everything the subject wrote to stdout, in order."""
    return "\n".join(r["line"] for r in CliStream.read(stream_path) if r.get("s") == "out")


def context_text(scn: S.Scenario) -> str:
    """The context files of a `qa` subject, each under its own heading.

    A path is read from the scenario file's folder, as every path of a
    scenario is. A file that is not there is a ScenarioError: a subject
    that silently lost its context answers a different question.
    """
    out = ""
    for value in scn.subject.context:
        file = scn.resolve(value)
        if file is None or not file.is_file():
            raise S.ScenarioError(f"scenario {scn.name}: subject.context {value!r} is not a file ({file})")
        out += f"\n\n## Context: {file.name}\n\n{file.read_text(encoding='utf-8')}"
    return out


def run_subject_qa(
    scn: S.Scenario, streams: CliStream, env: dict[str, str], matrix: dict[str, Any], effort: str, model: str
) -> tuple[RT.ExitStatus, str, dict[str, int]]:
    """A `qa` subject: one provider model answers the prompt itself, at the effort the run names, within `timeout_s`.

    Returns the exit status, the answer, and the answer's usage.
    """
    provider = P.parse(scn.subject.provider or "anthropic")
    key = P.key(provider, env)
    started = time.monotonic()
    if not key:
        streams.note(f"[qa] no key for {P.name(provider)}")
        return RT.ExitStatus(code=2, duration_s=time.monotonic() - started), "", {}
    prompt = scn.subject.prompt + context_text(scn)
    streams.note(f"[qa] {P.name(provider)} {model}")
    try:
        text, usage = J.ask(
            provider, model, prompt, key, J.effort_for(matrix, P.name(provider), effort), timeout_s=scn.subject.timeout_s
        )
    except Exception as exc:
        streams.note(f"[qa] {type(exc).__name__}: {exc}")
        return RT.ExitStatus(code=1, duration_s=time.monotonic() - started), "", {}
    for line in text.split("\n"):
        streams.write("out", line)
    streams.note(f"[qa] usage {json.dumps(usage)}")
    return RT.ExitStatus(code=0, duration_s=time.monotonic() - started), text, usage


def collect_files(rt: RT.BaseRuntime, files: list[Path], art_dir: Path, index: int) -> tuple[list[str], list[str]]:
    """Copy the collected files of one repeat, byte for byte, and return their paths and their text for the judges.

    A file keeps its path inside the workspace, under `workspace/` in the
    repeat's artifact folder: two files of the same name in two folders
    stay two files, and none of them overwrites the harness's own
    `answer.md` or `judge-prompt.md`. A file with a NUL byte in its first
    8 KiB is binary, as git counts it: it is copied as it is, and the
    judges are told its size, not its bytes.
    """
    paths: list[str] = []
    parts: list[str] = []
    for file in files:
        rel = file.relative_to(rt.workspace).as_posix()
        copy = art_dir / "workspace" / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, copy)
        data = copy.read_bytes()
        paths.append(f"artifacts/{index}/workspace/{rel}")
        if b"\0" in data[:8192]:
            parts.append(f"### File: {rel}\n\n(binary, {len(data)} bytes; not shown)")
        else:
            parts.append(f"### File: {rel}\n\n{data.decode('utf-8', errors='replace')}")
    return paths, parts


def keep_archive(zip_file: Path, art_dir: Path, run_dir: Path, commit: str | None) -> tuple[dict[str, Any] | None, str | None]:
    """Move the output's zip into the repeat's artifacts, redacted, with its manifest; its record, and a note if it is not whole.

    A zip redaction cannot read is replaced by a line that says so, and
    its record says it holds no file. An error here never ends the run:
    the results are written either way.
    """
    kept = art_dir / A.ZIP
    try:
        shutil.move(str(zip_file), str(kept))
        _, places = X.redact_file(kept, X.key_values())
        A.write_manifest(kept)
        record = {**A.record(kept, run_dir), "commit": commit}
    except (*X.READ_ERRORS, MemoryError) as exc:
        return None, f"the output's zip could not be kept: {type(exc).__name__}: {exc}"
    unread = [p for p in places if "(not scanned:" in p]
    if not A.readable(kept):
        why = f" and was replaced by a line that says so: {unread[0]}" if unread else ""
        return record, f"the output's zip does not open as a zip{why}; its record holds no file"
    if unread:
        return record, f"part of the output's zip could not be scanned for keys and was replaced: {', '.join(unread)}"
    return record, None


@dataclasses.dataclass
class Budget:
    """The run's spend cap over the subject and the judges, in US dollars, and what the run has spent.

    The cap is checked before each repeat and before each phase, and
    nothing more starts once the run has spent it. A repeat starts only
    when what is left covers the caps of every phase it runs, and a
    resumed repeat's judges too; otherwise it, and every repeat after it,
    does not start. The judges' spend counts once the last of them has
    answered. The cap stops nothing that is running: a phase that starts
    below it can spend up to its own `max_usd`, and a repeat's judges still
    judge it. So a run can end above the cap, by about one phase and one
    repeat's judges.
    """

    cap: float | None
    spent: float = 0.0

    def reached(self) -> bool:
        return self.cap is not None and self.spent >= self.cap

    def covers(self, need: float | None) -> bool:
        """Whether what is left of the cap covers `need`; a run with no cap, or a need no one knows, is covered."""
        # A hair of tolerance, so a cap that is the sum of the phases' caps covers them.
        return self.cap is None or need is None or self.cap - self.spent + 1e-9 >= need

    def says(self) -> str:
        return f"the run's spend cap of ${self.cap:g} was reached at ${self.spent:.4f}"


@dataclasses.dataclass
class Plan:
    """What every session of a skill subject runs with, as the subject sees it."""

    name: str
    plugin: str | None
    target: str | None
    claude: str
    model: str | None
    prices: dict[str, dict[str, float]]
    budget: Budget
    env: dict[str, str]


@dataclasses.dataclass
class SkillRepeat:
    """One repeat of a skill subject: how it ended, its answer, and what its sessions did."""

    status: RT.ExitStatus
    answer: str
    models: list[str]
    usage: dict[str, int]
    cost: float | None
    phases: list[dict[str, Any]]
    commit: str | None = None
    gates: list[dict[str, Any]] | None = None
    notes: list[str] = dataclasses.field(default_factory=list)
    # The phases the run's spend cap kept from running, when it cut the repeat short.
    cut_short: list[str] | None = None
    # Whether the archive command succeeded where the subject ran; None when there was no checkpoint to archive.
    archived: bool | None = None
    # The phase that ended the run early, why, and the phases after it, which did not run: `no_tree`, the
    # output folder held no file after it; `incomplete`, its session ended with an Agent call unanswered.
    # The repeat fails, and the run starts no later repeat.
    ended_early: dict[str, Any] | None = None


def harness_run(
    rt: RT.BaseRuntime, harness: CliStream, plan: Plan, argv: list[str], timeout_s: int = HELPER_TIMEOUT_S
) -> tuple[RT.ExitStatus, list[str]]:
    """Run a command of the harness's where the subject runs, in its workspace, with no key; its status and stdout.

    It gets a HOME of its own, never a session's: no phase's name starts with `_`.
    """
    rt.use_session(HARNESS_SESSION)
    mark = harness.count
    env = {k: v for k, v in plan.env.items() if k not in RT.SUBJECT_KEYS}
    status = rt.run(argv, rt.workspace, env, harness, timeout_s=timeout_s)
    return status, [r["line"] for r in CliStream.read(harness.path)[mark:] if r.get("s") == "out"]


def checkpoint(
    rt: RT.BaseRuntime, harness: CliStream, plan: Plan, folder: str, number: int, label: str
) -> tuple[str | None, str | None, bool | None]:
    """Commit the output folder's tree as the `number`th checkpoint.

    Returns the commit's id, or why there is none, and whether the folder
    holds a file the checkpoint commits: False when there is no folder or
    its tree is empty, None when git failed and no one can say. The label
    goes to the harness's own stream only: the commit says `checkpoint`
    and no more, so nothing in the repository names a phase.
    """
    harness.note(f"[checkpoint {number}] {label}")
    status, out = harness_run(rt, harness, plan, ["sh", "-c", PH.CHECKPOINT, "sh", folder, str(number)])
    commit = next((line.strip() for line in reversed(out) if re.fullmatch(r"[0-9a-f]{40,64}", line.strip())), None)
    if status.ok and commit:
        return commit, None, PH.EMPTY not in (line.strip() for line in out)
    if status.code == 3:
        return None, f"there is no output folder {folder} to commit", False
    return None, f"the checkpoint commit failed (exit {status.code}); see streams/harness.jsonl", None


def keep_milestone(
    rt: RT.BaseRuntime, harness: CliStream, plan: Plan, scn: S.Scenario, name: str, commit: str, index: int
) -> tuple[dict[str, Any] | None, str | None]:
    """Keep what phase `name` left in the run folder: its checkpoint as a zip, the files the scenario collects, the note.

    Returns the milestone's record, and a note when it is not whole. The
    checkpoint is archived into the workspace where the subject runs,
    brought back with the collected files as they stand, and removed from
    the workspace, so the next phase finds nothing of it there. The
    handoff note a hinted phase kept is hidden between phases, and kept as
    it stands too. It all goes under `artifacts/<repeat>/milestones/<phase>/`:
    `output.zip`, its manifest, the collected files under `workspace/`,
    and `HANDOFF.md`.
    """
    folder = str(scn.subject.output)
    zip_file = rt.workspace / PH.MILESTONE
    try:
        archived, _ = harness_run(rt, harness, plan, ["sh", "-c", PH.ARCHIVE_SCRIPT, "sh", folder, PH.MILESTONE, commit])
        note = rt.hidden_copy(PH.HANDOFF, PH.MILESTONE_NOTE) if archived.ok else None
        found = rt.collect([PH.MILESTONE, *scn.artifact.files]) if archived.ok else []
        if zip_file not in found:
            why = f"the archive failed (exit {archived.code})" if not archived.ok else "its zip did not come back"
            return None, f"its milestone was not kept: {why}"
        dest = rt.run_dir / "artifacts" / str(index) / MILESTONES / name
        dest.mkdir(parents=True, exist_ok=True)
        collected = []
        for file in found:
            if file == zip_file:
                continue
            rel = file.relative_to(rt.workspace).as_posix()
            (dest / "workspace" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, dest / "workspace" / rel)
            collected.append(rel)
        kept: dict[str, Any] = {"collected": collected}
        if note is not None and note.is_file():
            # Hidden where it lies, it stays there; a copy another machine's collection brought here goes.
            shutil.copyfile(note, dest / PH.HANDOFF)
            if note.is_relative_to(rt.workspace):
                note.unlink()
            kept["handoff"] = (dest / PH.HANDOFF).relative_to(rt.run_dir).as_posix()
        record, said = keep_archive(zip_file, dest, rt.run_dir, commit)
        return ({**record, **kept} if record else None), said
    finally:
        # Once it is back, or whatever went wrong, no later phase finds it in the workspace.
        harness_run(rt, harness, plan, ["sh", "-c", PH.DROP, "sh", posixpath.dirname(PH.MILESTONE)])


def run_skill(
    scn: S.Scenario, rt: RT.BaseRuntime, streams: CliStream, harness: CliStream | None, plan: Plan, index: int
) -> SkillRepeat:
    """Run a skill subject's sessions in one repeat: its phases, or its one prompt.

    Each phase runs with its bounds, watched through the stream. After
    each, the output folder is committed. A phase that fails ends the
    repeat; one that hits a bound ends it only when it says so. A phase
    whose session ended with an Agent call unanswered is `incomplete`,
    and it ends the repeat, as does one after which the output folder
    holds no file; the repeat fails. The run's spend cap is checked
    before each phase. A subject in phases keeps each phase's milestone,
    when its checkpoint holds a file.
    After the last phase, the harness archives the last commit and runs
    the gates on the tree.
    """
    folder = scn.subject.output
    phased = bool(scn.subject.phases)
    records: list[dict[str, Any]] = []
    notes: list[str] = []
    answers: list[str] = []
    models: set[str] = set()
    usage: dict[str, int] = {}
    cost = 0.0
    priced = False
    failed: RT.ExitStatus | None = None
    last = RT.ExitStatus(code=0)
    duration = 0.0
    sessions: dict[str, str | None] = {}
    homes: dict[str, str] = {}
    # Each session's running total so far, as its last result reported it or as the harness counted it,
    # and each model's cost in it, as the result's modelUsage gives it.
    running: dict[str, tuple[float, dict[str, int]]] = {}
    running_models: dict[str, dict[str, float]] = {}
    commit: str | None = None
    before: S.Phase | None = None
    cut_short: list[str] | None = None
    ended_early: dict[str, Any] | None = None
    every = phases_of(scn)
    for number, phase in enumerate(every, start=1):
        if plan.budget.reached():
            cut_short = [p.name for p in every[number - 1 :]]
            notes.append(
                f"repeat {index}: {plan.budget.says()}; phase {phase.name} and after did not run, and the repeat is not judged"
            )
            break
        home = phase.name if phase.session == "fresh" or before is None else homes[before.name]
        homes[phase.name] = home
        # A subject that builds an output shares its repeat with the harness's commands, so its HOME is named too.
        rt.use_session(home if phased or folder else None)
        resume = sessions.get(before.name) if phase.session == "resume" and before is not None else None
        if phase.session == "resume" and not resume:
            failed = RT.ExitStatus(code=2)
            notes.append(f"repeat {index}: phase {phase.name} resumes a session the phase before it did not report")
            records.append({"name": phase.name, "session": phase.session, "status": "failed", "capped": None})
            break
        if phase.hint:
            rt.show(PH.HANDOFF)
        argv = phase_argv(scn, phase, plan.name, plan.plugin, plan.target, plan.claude, plan.model, resume)
        watch = PH.Watch(phase.max_usd, plan.prices, scn.subject.gates, phase.max_gate_reruns)
        mark = streams.count
        turns = f"{phase.max_turns} turns, " if phase.max_turns is not None else ""
        streams.note(f"[phase {phase.name}] {phase.session}, at most {turns}${phase.max_usd:g} and {phase.timeout_s} s")
        streams.listener = watch.feed
        try:
            status = rt.run(argv, rt.workspace, plan.env, streams, timeout_s=phase.timeout_s, stop=watch.stop)
        finally:
            streams.listener = None
        lines = [r["line"] for r in CliStream.read(streams.path)[mark:] if r.get("s") == "out"]
        result = PH.final_result(lines)
        text = "\n".join(lines)
        answer, found, is_error = read_envelope(text) if result is not None else ("", [], False)
        spent_usage, spent = read_envelope_spend(text) if result is not None else ({}, None)
        if is_error:
            status = dataclasses.replace(status, is_error=True)
        # Money and time are the bounds: a session its timeout stopped ended at a bound, as one its spend cap did.
        cap = watch.capped or PH.cap_of(result) or ("time" if status.timed_out else None)
        outcome = "capped" if cap else "ok" if status.ok else "failed"
        if outcome == "ok" and watch.pending:
            # The session ended while a subagent it asked for had not answered: its work is not done.
            outcome = "incomplete"
        streams.note(f"[phase {phase.name}] {outcome}" + (f" at its {cap} cap" if outcome == "capped" else ""))
        if phase.hint:
            rt.hide(PH.HANDOFF)
        estimated = watch.estimated_usd
        # A resumed session's result carries the session's running total, the
        # phases before it included, so this phase's own is what it adds to it.
        earlier_cost, earlier_usage = running.get(homes[phase.name], (0.0, {})) if resume else (0.0, {})
        earlier_models = running_models.get(homes[phase.name], {}) if resume else {}
        by_model = PH.model_costs(result)
        if by_model:
            running_models[home] = dict(by_model)
            by_model = {m: round(max(c - earlier_models.get(m, 0.0), 0.0), 6) for m, c in by_model.items()}
        if spent is not None:
            running[home] = (spent, dict(spent_usage))
            spent = round(max(spent - earlier_cost, 0.0), 6)
            spent_usage = {k: max(v - earlier_usage.get(k, 0), 0) for k, v in spent_usage.items()}
        else:
            own_usage = watch.usage()
            running[home] = (
                earlier_cost + estimated,
                {k: earlier_usage.get(k, 0) + own_usage.get(k, 0) for k in {*earlier_usage, *own_usage}},
            )
        phase_cost = spent if spent is not None else estimated
        # A session with no result spent at least its estimate, which counts each message's output as the message
        # starts, and up to its phase's cap, as Claude Code's --max-budget-usd let it. The run's cap counts the most.
        counted = phase_cost if spent is not None else max(phase.max_usd, estimated)
        plan.budget.spent += counted
        cost += phase_cost
        priced = priced or spent is not None
        if spent is None:
            notes.append(
                f"repeat {index}: phase {phase.name} reported no cost; its spend is the harness's estimate, ${estimated:.4f}, "
                f"a lower bound, and the run's spend cap counts it at ${counted:.4f}"
            )
        for name, value in (spent_usage or watch.usage()).items():
            usage[name] = usage.get(name, 0) + value
        models.update(found)
        sessions[phase.name] = PH.session_id(lines)
        if answer.strip():
            answers.append(f"## {phase.name}\n\n{answer}" if phased else answer)
        record: dict[str, Any] = {
            "name": phase.name,
            "session": phase.session,
            "status": outcome,
            "capped": cap if outcome == "capped" else None,
            "exit_status": status.as_dict(),
            "session_id": sessions[phase.name],
            "turns": result.get("num_turns") if result and isinstance(result.get("num_turns"), int) else None,
            "models": sorted(found),
            "cost_usd": spent,
            "estimated_usd": estimated,
            "wall_s": round(status.duration_s, 3),
        }
        if spent is None:
            # Its cost is the estimate, which reads low.
            record["cost_lower_bound"] = True
        if by_model:
            # The models the session used and what each cost, so the run says what it measured.
            record["model_cost_usd"] = by_model
        if scn.subject.gates:
            record["gate_runs"] = watch.gate_runs()
        if watch.pending:
            record["pending_agents"] = list(watch.pending)
        if watch.unpriced:
            record["unpriced"] = sorted(watch.unpriced)
        if read := PH.runs_named(lines):
            # The subject named an earlier run's answers: the repeat is marked, and its run is never checked in.
            record["read_runs"] = read
            first = read[0]
            notes.append(
                f"repeat {index}: phase {phase.name} made {len(read)} tool call(s) naming the benchmark's run folders, "
                f"the first {first['tool']} with {first['key']} {first['value']!r}; the repeat is marked, "
                "and the run is never checked in"
            )
        holds: bool | None = None
        if folder and harness is not None:
            made, why, holds = checkpoint(rt, harness, plan, folder, number, f"after {phase.name}, {outcome}")
            record["checkpoint"] = made
            commit = made or commit
            if why:
                notes.append(f"repeat {index}: after phase {phase.name}, {why}")
            if phased and made and holds:
                # What the phase left, kept in the run folder, so a later run can start from it.
                milestone, why = keep_milestone(rt, harness, plan, scn, phase.name, made, index)
                if milestone:
                    record["milestone"] = milestone
                if why:
                    notes.append(f"repeat {index}: after phase {phase.name}, {why}")
        records.append(record)
        duration += status.duration_s
        last = status
        if outcome == "failed":
            failed = status
            if phased:
                notes.append(f"repeat {index}: phase {phase.name} failed; the phases after it did not run")
            break
        not_run = [p.name for p in every[number:]]
        left = f"; {', '.join(not_run)} did not run" if not_run else ""
        if outcome == "incomplete":
            # The phases after it would build on work the session never finished.
            ended_early = {"phase": phase.name, "reason": "incomplete", "not_run": not_run}
            calls = ", ".join(f"{a['id']} ({a['description']})" if a["description"] else a["id"] for a in watch.pending)
            notes.append(
                f"repeat {index}: phase {phase.name} ended with Agent calls that had no result: {calls}{left}, "
                "and the repeat is not judged"
            )
            break
        if holds is False:
            # Nothing to build on, archive, gate, or judge: the phases after it would spend on an empty tree.
            ended_early = {"phase": phase.name, "reason": "no_tree", "not_run": not_run}
            notes.append(f"repeat {index}: phase {phase.name} left no file in {folder}{left}, and the repeat is not judged")
            break
        if outcome == "capped" and phase.on_cap == "stop":
            notes.append(f"repeat {index}: phase {phase.name} ended at its {cap} cap, and it stops the repeat there")
            break
        before = phase
    gates: list[dict[str, Any]] | None = None
    archived_ok: bool | None = None
    if folder and harness is not None:
        if commit is None:
            notes.append(f"repeat {index}: no commit of {folder} to archive, and no tree to run the gates on")
        else:
            archived, _ = harness_run(rt, harness, plan, ["sh", "-c", PH.ARCHIVE_SCRIPT, "sh", folder, PH.ARCHIVE, commit])
            archived_ok = archived.ok
            if not archived.ok:
                notes.append(f"repeat {index}: the archive of {folder} failed (exit {archived.code})")
            gates = []
            # The gates run with the variables the sessions ran with, so `make arch-check` runs the staged checker.
            given = [f"{name}={value}" for name, value in subject_vars(plan.plugin).items()]
            for gate in scn.subject.gates:
                harness.note(f"[gate] {gate}")
                command = ["env", *given, "sh", "-c", PH.GATE, "sh", folder, gate]
                ran, _ = harness_run(rt, harness, plan, command, scn.subject.gate_timeout_s)
                gates.append(
                    {
                        "command": gate,
                        "passed": ran.ok,
                        "exit_code": ran.code,
                        "timed_out": ran.timed_out,
                        "duration_s": round(ran.duration_s, 3),
                    }
                )
    # One session ends the repeat as it ended; phases end it failed only when one failed.
    status = (failed or RT.ExitStatus(code=0, duration_s=duration)) if phased else last
    return SkillRepeat(
        status=status,
        answer="\n\n".join(answers),
        models=sorted(models),
        usage=usage,
        cost=round(cost, 6) if priced or cost else None,
        phases=records,
        commit=commit,
        gates=gates,
        notes=notes,
        cut_short=cut_short,
        archived=archived_ok,
        ended_early=ended_early,
    )


def repeat_need(scn: S.Scenario) -> float | None:
    """What one repeat's sessions may spend: the sum of the caps of every phase it runs; None for a subject with none."""
    return round(sum(p.max_usd for p in phases_of(scn)), 6) if scn.kind == "skill" else None


def subject_prices(matrix: dict[str, Any]) -> dict[str, dict[str, float]]:
    """The price of every Anthropic model the matrix prices, for the estimate a phase is watched by.

    A model whose cache hits are not billed at a tenth of its input price
    names its own, `cache_read`, and its price carries it.
    """
    names = matrix.get("anthropic", {}).get("prices", {})
    out: dict[str, dict[str, float]] = {}
    for model, spec in names.items():
        price = J.price_for(matrix, "anthropic", model)
        if price is None:
            continue
        hit = spec.get("cache_read")
        if isinstance(hit, (int, float)) and not isinstance(hit, bool) and 0 <= hit < float("inf"):
            price["cache_read"] = float(hit)
        out[model] = price
    return out


def planned_phases(
    scn: S.Scenario, name: str, plugin: str | None, target: str | None, claude: str, model: str | None
) -> list[dict[str, Any]]:
    """Each phase of a subject in phases as `run.json` records it, with the command it will run.

    A resumed session's id is known only once the phase before it has
    run, so the command names it by that phase.
    """
    out = []
    before: S.Phase | None = None
    for phase in scn.subject.phases:
        resume = f"<the session of {before.name}>" if phase.session == "resume" and before else None
        out.append({**phase.as_dict(), "argv": phase_argv(scn, phase, name, plugin, target, claude, model, resume)})
        before = phase
    return out


def subject_bounds(scn: S.Scenario) -> dict[str, Any]:
    """What `results.json` records of a skill subject's bounds and output, besides its prompt and turns."""
    if scn.kind != "skill":
        return {}
    out: dict[str, Any] = {"max_usd": scn.subject.max_usd, "output": scn.subject.output, "gates": list(scn.subject.gates)}
    if scn.subject.phases:
        out["phases"] = [p.as_dict() for p in scn.subject.phases]
    if scn.subject.groups:
        out["groups"] = S.taken_groups(scn)
    return out


def describe_subject(scn: S.Scenario, argv: list[str]) -> str:
    """The sentence the judge reads about what made the artifact."""
    if scn.kind == "skill" and scn.subject.phases:
        steps = "\n\n".join(f"{n}. {p.name} ({p.session} session):\n\n{p.prompt}" for n, p in enumerate(scn.subject.phases, 1))
        return f"A Claude Code subject with the guideline's skills ran these phases, in order:\n\n{steps}"
    if scn.kind == "skill":
        return f"The `{scn.subject.skill}` skill of the guideline answered this prompt:\n\n{scn.subject.prompt}"
    if scn.kind == "command":
        return "This command ran:\n\n" + " ".join(argv)
    return f"A model answered this prompt directly:\n\n{scn.subject.prompt}"


def judge_task(
    scn: S.Scenario, sandbox: Path, staged: RF.Staged, art_dir: Path, index: int, argv: list[str], notes: list[str]
) -> tuple[str, dict[str, Path]]:
    """What a repeat's agentic judges get: the task, and the roots they read, the output staged in the run's sandbox.

    It reads the repeat's artifacts in `art_dir` and writes nothing there.
    """
    output = sandbox / "judged" / str(index) / S.OUTPUT_ROOT
    holds, why = RF.stage_output(art_dir, output, archived=bool(scn.subject.output))
    if why:
        notes.append(f"repeat {index}: {why}")
    prompt = RF.build_prompt(scn.rubric, describe_subject(scn, argv), holds, scn.judges.references, staged.versions)
    return prompt, {S.OUTPUT_ROOT: output, **staged.roots}


def judge_agentic(
    scn: S.Scenario,
    sandbox: Path,
    staged: RF.Staged,
    art_dir: Path,
    run_dir: Path,
    index: int,
    argv: list[str],
    flags: P.Provider,
    effort: str,
    matrix: dict[str, Any],
    notes: list[str],
) -> list[RF.Judged]:
    """One repeat's agentic judgements: the output staged as a root beside the references, and every judge's loop.

    The output root is built in the run's sandbox from the repeat's
    artifacts, and the task every judge gets is kept as the repeat's
    `judge-prompt.md`.
    """
    prompt, roots = judge_task(scn, sandbox, staged, art_dir, index, argv, notes)
    (art_dir / "judge-prompt.md").write_text(prompt, encoding="utf-8")
    return RF.judge_all(
        flags, prompt, roots, run_dir / "judgements", index, effort, scn.judges.weights, scn.judges.budget, matrix
    )


def keep_judgements(run_dir: Path, index: int, judgements: list[R.AnyJudgement]) -> None:
    """Write each judgement of a repeat to `judgements/<repeat>-<provider>.json`, with its answer, and print its score."""
    for j in judgements:
        record = j.as_dict()
        if isinstance(j, RF.Judged):
            record["answer"] = j.answer
        else:
            record["raw"] = j.raw
        (run_dir / "judgements").mkdir(parents=True, exist_ok=True)
        (run_dir / "judgements" / f"{index}-{j.provider}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        carried = " (carried)" if isinstance(j, RF.Judged) and j.carried else ""
        print(f"  repeat {index} {j.provider:10} {j.model:24} {j.status:8} score {said(j)}{carried}")


def write_record(run: R.RunResult, run_dir: Path) -> tuple[dict[str, Any], list[str]]:
    """Write `results.json` and `report.md`, print the summary, and return the results and what the schema refused."""
    data = R.write_results(run, run_dir / "results.json")
    problems = R.validate(data, SCHEMA)
    if problems == [R.UNVALIDATED]:  # no validator here: say so, and claim nothing
        print(R.UNVALIDATED, file=sys.stderr)
        problems = []
    if problems:
        print("results.json does not match the schema:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
    R.write_report(run, run_dir / "report.md")

    summary = data["summary"]
    for provider, stats in summary["per_provider"].items():
        print(f"{provider:10} mean {stats['mean']} over {stats['n']} judgement(s), stdev {stats['stdev']}")
    for name, stats in (summary.get("references") or {}).items():
        gaps = ", ".join(f"{count} {severity}" for severity, count in stats["gaps"].items())
        print(f"{name:10} weight {stats['weight']:g}, mean {stats['mean']} over {stats['n']} score(s), gaps: {gaps}")
    if summary["self_judged"]:
        print(f"note: {summary['self_judged']}")
    spent = data["spend"]
    why = [f"no price for {', '.join(spent['unpriced'])}"] if spent["unpriced"] else []
    why += [f"{', '.join(spent['estimated'])} at the harness's estimate"] if spent.get("estimated") else []
    print(f"spend      ${spent['total_usd']:.4f}" + (f" (at least; {'; '.join(why)})" if why else ""))
    for fallback in summary["fallbacks"]:
        print(f"{fallback['provider']:10} {fallback['to']} answered in place of {fallback['from']} {fallback['count']} time(s)")

    for skipped in summary["skipped"]:
        print(f"{skipped['provider']:10} not answered: {skipped['reason']}")
    if run.rehearsal:
        print(RH.says(run.rehearsal))
    print(f"report: {run_dir / 'report.md'}")
    return data, problems


def marked(run: R.RunResult) -> int | None:
    """`READ_RUNS` when a repeat's subject named the benchmark's run folders, each such repeat said; None otherwise."""
    found = [r for r in run.repeats if r.read_runs()]
    if not found:
        return None
    for repeat in found:
        first = repeat.read_runs()[0]
        print(
            f"repeat {repeat.index} is marked: phase {first['phase']} named the benchmark's run folders, "
            f"{first['tool']} with {first['key']} {first['value']!r}; this run is never checked in",
            file=sys.stderr,
        )
    return READ_RUNS


def said(j: R.AnyJudgement) -> str:
    """A judgement's score as the console shows it: the verdict's, or the weighted one with each reference's."""
    if isinstance(j, RF.Judged):
        if j.score is None:
            return "-"
        return f"{j.score} (" + ", ".join(f"{n} {e['score']}" for n, e in j.references.items()) + ")"
    return str(j.verdict.score) if j.verdict else "-"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmark/run.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=["run", "judge", "resume", "list", "redact"],
        help="run a scenario, judge a run's archived output again, resume a run from a phase's milestone, "
        "list what there is, or redact every key and provider account id from the run folders under the runs root --out names",
    )
    parser.add_argument("--scenario", help="scenario name or path")
    parser.add_argument(
        "--source",
        default=None,
        help="for judge: the run folder whose archived output is judged again, with no subject run; "
        "for resume: the run folder a new run starts from",
    )
    parser.add_argument(
        "--after",
        default=None,
        metavar="PHASE",
        help="for resume: the phase whose milestone the new run starts from; the last phase with one by default",
    )
    parser.add_argument(
        "--with",
        dest="groups",
        action="append",
        default=None,
        metavar="GROUP",
        help="run an optional group of the scenario's phases as well; repeat it for more; a run takes none by default",
    )
    parser.add_argument("--providers", default=None, help="bit flag (3, 7, 15) or names (anthropic,openai)")
    parser.add_argument(
        "--judges",
        default=None,
        metavar="PROVIDERS",
        help="for resume of a run whose phases all ran: the judges to run again, as --providers names them; "
        "the other judgements are carried from the source. Those that did not answer in it by default",
    )
    parser.add_argument("--effort", default=None, choices=list(J.EFFORTS), help="judge effort")
    parser.add_argument(
        "--repeat",
        type=int,
        default=None,
        help=f"how many times the subject runs; the scenario's repeat, else {REPEAT}, since one run is an anecdote",
    )
    parser.add_argument(
        "--runtime",
        default=None,
        choices=list(RT.NAMES),
        help="where the subject runs: one of the scenario's runtimes, its first by default",
    )
    parser.add_argument("--runtime-config", default=None, help="JSON or YAML file with the runtime's settings")
    parser.add_argument("--target", default=None, help="a checkout the subject works on")
    parser.add_argument(
        "--out",
        default=None,
        help="the runs root: a run folder goes in <out>/<scenario>/; benchmark/runs by default, "
        "and judge and resume write beside the source when it is not given",
    )
    parser.add_argument(
        "--claude", default=os.environ.get("CLAUDE_BIN", "claude"), help="the Claude Code binary the subject runs"
    )
    parser.add_argument(
        "--subject-model", default=None, help="the model the subject runs on; the scenario's, else the matrix's first"
    )
    parser.add_argument(
        "--max-spend-usd",
        type=float,
        default=None,
        help="once the run has spent this many US dollars, subject and judges, it starts no further repeat or phase; "
        "the scenario's max_spend_usd when not given",
    )
    resolve_only = parser.add_mutually_exclusive_group()
    resolve_only.add_argument("--dry-run", action="store_true", help="resolve everything, write run.json, call nothing")
    resolve_only.add_argument(
        "--preflight",
        action="store_true",
        help="resolve as --dry-run does, then check what the run needs and stop at the first failure; call no paid endpoint",
    )
    parser.add_argument(
        "--rehearsal",
        action="store_true",
        help=f"run the scenario as it will really run, every bound cut small, after its preflight; "
        f"one repeat, the cheapest subject model, a spend cap of ${RH.MAX_SPEND_USD:g}; never checked in",
    )
    parser.add_argument("--strict", action="store_true", help="a provider without a key fails the run")
    parser.add_argument(
        "--build", action="store_true", help="build the container image before running, for a skill or command subject"
    )
    parser.add_argument(
        "--screencast-port", type=int, default=None, help="capture frames from a Chrome already listening on this port"
    )
    parser.add_argument("--screencast-seconds", type=float, default=10.0, help="how long to capture frames")
    return parser


def command_list(out: Path) -> int:
    print("scenarios:")
    for path in S.catalog(SCENARIOS):
        try:
            scn = S.load(path)
            # What a scenario requires, its optional groups, how many repeats it runs, and its run's spend cap,
            # each only when it names one.
            named = f" requires={','.join(scn.requires)}" if scn.requires else ""
            named += f" groups={','.join(g.name for g in scn.subject.groups)}" if scn.subject.groups else ""
            named += f" repeat={scn.repeat}" if scn.repeat else ""
            named += f" max_spend_usd={scn.max_spend_usd:g}" if scn.max_spend_usd else ""
            print(
                f"  {scn.name:18} kind={scn.kind:8} judges={scn.judges.providers} effort={scn.judges.effort} "
                f"runtimes={','.join(scn.runtimes)}{named}"
            )
        except S.ScenarioError as exc:
            print(f"  {path.stem:18} unreadable: {exc}")
    print("\nproviders:")
    for name, ready, keys in P.availability():
        flag = int(P.Provider[name.upper()])
        print(f"  {name:10} flag={flag:<3} key={'present' if ready else 'absent '} ({keys})")
    for source in RT.SUBJECT_KEYS.values():
        print(f"  {'subject':10} key={'present' if os.environ.get(source) else 'absent '} ({source})")

    print(f"\nruns folder: {out}")
    return 0


def command_redact(out: Path) -> int:
    """Redact every key value, key-shaped string, organization id, and limit's figures from the run folders, in place.

    A file that cannot be read or written is named, the rest are redacted
    still, and the command exits 1, so nothing unredacted is shown or
    uploaded after it.
    """
    failed: dict[Path, str] = {}
    found = X.redact_folder(out, X.key_values(), failed)
    for path, count in found.items():
        print(f"redacted {count} string(s) in {path.relative_to(out)}")
    print(f"redacted {sum(found.values())} string(s) in {len(found)} file(s) under {out}")
    for path, reason in failed.items():
        print(f"could not redact {path.relative_to(out)}: {reason}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = Path(args.out).resolve() if args.out else DEFAULT_OUT
    if args.command == "list":
        return command_list(out)
    if args.command == "redact":
        return command_redact(out)
    if args.max_spend_usd is not None and not 0 < args.max_spend_usd < float("inf"):
        print(f"--max-spend-usd is an amount in US dollars above 0, got {args.max_spend_usd}", file=sys.stderr)
        return 2
    if args.after and args.command != "resume":
        print("--after is for resume, which starts a new run from a phase's milestone", file=sys.stderr)
        return 2
    if args.judges is not None and args.command != "resume":
        print("--judges is for resume, which runs again the judges it names of a run whose phases all ran", file=sys.stderr)
        return 2
    if args.command == "judge":
        return command_judge(args)
    if args.command == "resume":
        return command_resume(args)
    if args.source:
        print("--source is for judge and resume; a run of a scenario runs its subject from its start", file=sys.stderr)
        return 2
    if not args.scenario:
        print("--scenario is required; `run.py list` shows the scenarios", file=sys.stderr)
        return 2
    if args.repeat is not None and args.repeat < 1:
        print(f"--repeat is a whole number of at least 1, got {args.repeat}", file=sys.stderr)
        return 2

    try:
        # The phases of no group, and those of each group --with takes.
        scn = S.select(S.load(S.find(args.scenario, SCENARIOS)), args.groups or [])
        flags = P.parse(args.providers if args.providers is not None else scn.judges.providers)
        if scn.kind == "qa":
            context_text(scn)  # a missing context file stops the run before anything is spent
    except (S.ScenarioError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    matrix = J.load_matrix(MODELS)
    if args.rehearsal:
        # A rehearsal cuts every bound small; a flag may cut one further, never raise it.
        if args.repeat not in (None, 1):
            print(f"a rehearsal runs one repeat, and --repeat asks for {args.repeat}", file=sys.stderr)
            return 2
        if args.max_spend_usd is not None and args.max_spend_usd > RH.MAX_SPEND_USD:
            print(
                f"a rehearsal spends at most ${RH.MAX_SPEND_USD:g}; --max-spend-usd can lower that, "
                f"and {args.max_spend_usd:g} would raise it",
                file=sys.stderr,
            )
            return 2
        scn = RH.scenario(scn, matrix, len(P.members(flags)))
    # A flag that is not given takes the scenario's value. From here on,
    # args.repeat and args.max_spend_usd are what the run takes.
    if args.repeat is None:
        args.repeat = scn.repeat or REPEAT
    if args.max_spend_usd is None:
        args.max_spend_usd = S.spend_cap(scn, args.repeat, len(P.members(flags)))
    # The scenario says where it runs. A runtime it does not list is refused
    # here, before a run folder is made.
    runtime = args.runtime or scn.runtimes[0]
    if runtime not in scn.runtimes:
        print(f"scenario {scn.name} runs on {', '.join(scn.runtimes)}, not on {runtime}", file=sys.stderr)
        return NOT_LISTED
    effort = args.effort or scn.judges.effort
    own_target = scn.resolve(scn.subject.target)
    target = Path(args.target).resolve() if args.target else own_target
    if target is not None and not target.is_dir():
        print(f"the target {target} is not a folder", file=sys.stderr)
        return 2

    run_id, run_dir = new_run_dir(runs_folder(args.out, scn.name), scn.name)

    config: dict = {}
    if args.runtime_config:
        path = Path(args.runtime_config)
        config = S.parse_text(path.read_text(encoding="utf-8"), path.suffix) or {}
    return launch(args, scn, runtime, config, run_dir, run_id, target, own_target, flags, effort, matrix)


def launch(
    args: argparse.Namespace,
    scn: S.Scenario,
    runtime: str,
    config: dict,
    run_dir: Path,
    run_id: str,
    target: Path | None,
    own_target: Path | None,
    flags: P.Provider,
    effort: str,
    matrix: dict[str, Any],
    resume: Resume | None = None,
) -> int:
    """Make the runtime, run everything in it, and tear it down whatever happens."""
    if runtime == "container":
        config.setdefault("keys", [n for n in subject_keys(scn) if os.environ.get(RT.SUBJECT_KEYS[n])])
    # The subject lives outside the checkout, with copies of the plugin
    # payload and of the target, so neither an answer key nor the
    # repository's CLAUDE.md is in its reach.
    rt = RT.build(runtime, run_dir, target, config, plugin=ROOT if scn.kind != "qa" else None, sandbox=RT.new_sandbox())
    try:
        # A run that can spend holds this machine awake until it ends; one that only resolves or checks does not.
        with PF.held_awake(not (args.dry_run or args.preflight)) as note:
            if note:
                print(note, file=sys.stderr)
            return execute(args, scn, rt, run_dir, run_id, target, own_target, config, flags, effort, matrix, resume)
    finally:
        rt.teardown()


def preflight(
    args: argparse.Namespace,
    scn: S.Scenario,
    rt: RT.BaseRuntime,
    run_dir: Path,
    resolved: dict[str, Any],
    staged: RF.Staged,
    stage_error: str | None,
    flags: P.Provider,
) -> int:
    """Check what the run needs, in order, up to the first failure; 0 when every check passed, else PREFLIGHT_FAILED.

    Every check that ran goes into `run.json` under `preflight`, with the
    names of those that did not run. Nothing runs a subject or asks a
    judge, and the keys are checked against the providers' model lists,
    which cost nothing.
    """
    ctx = PF.Context(
        scenario=scn,
        runtime=rt,
        sessions=phases_of(scn) if scn.kind == "skill" else [],
        max_spend_usd=args.max_spend_usd,
        providers=flags,
        claude=args.claude,
        build=args.build,
        release=V.plugin_version(ROOT),
        checkout=resolved["versions"]["checkout"],
        references=staged.versions,
        stage_error=stage_error,
        run_dir=run_dir,
        rehearsal=args.rehearsal,
    )
    print(f"preflight of {scn.name} on the {rt.name} runtime:")
    record = PF.run(ctx)
    resolved["preflight"] = record
    (run_dir / "run.json").write_text(json.dumps(resolved, indent=2) + "\n", encoding="utf-8")
    if record["passed"]:
        skipped = sum(1 for c in record["checks"] if c["status"] == PF.SKIP)
        passed = len(record["checks"]) - skipped
        print(f"preflight passed: {passed} checks passed and {skipped} did not apply; ", end="")
        print("nothing was run and no paid endpoint was called")
        return 0
    left = f"; not run: {', '.join(record['not_run'])}" if record["not_run"] else ""
    sys.stdout.flush()  # the checks first, then why the run may not start
    print(f"preflight failed at {record['failed']}{left}", file=sys.stderr)
    print("nothing was run and no paid endpoint was called", file=sys.stderr)
    return PREFLIGHT_FAILED


def execute(args, scn, rt, run_dir, run_id, target, own_target, config, flags, effort, matrix, resume=None) -> int:
    """Everything after the runtime exists: the caller tears the runtime down whatever happens here.

    A run that resumes an earlier one runs the phases after its milestone
    in `scn`. Each repeat starts from its milestone and carries the source's
    records of the phases before, and the judges are told of every phase
    the source took.
    """
    model = subject_model(scn, args.subject_model, matrix)
    # The scenario as the judges are told of it: a resumed run's phases are only the last of those that built the output.
    told = resume.scenario if resume is not None else scn
    try:
        # A runtime config that cannot run is refused here, before anything is spent.
        rt.stage()
        argv_subject = subject_argv(scn, plugin_name(ROOT), rt.plugin_path(), rt.target_path(), args.claude, model)
        planned = planned_phases(scn, plugin_name(ROOT), rt.plugin_path(), rt.target_path(), args.claude, model)
    except (S.ScenarioError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    # The agentic judges' references, staged in the sandbox: a path the
    # checkout does not hold, or a tag that cannot be fetched, is refused
    # here too. Fetching a public repository spends nothing, so a dry run
    # does it. A preflight records the refusal as its failed check instead.
    staged = RF.Staged()
    stage_error: str | None = None
    if scn.judges.agentic:
        try:
            staged = RF.stage(scn.judges.references, ROOT, rt.sandbox / "references", V.plugin_version(ROOT))
        except RF.StageError as exc:
            if not (args.preflight or args.rehearsal):
                print(exc, file=sys.stderr)
                return 2
            stage_error = str(exc)

    # The evidence the judges get. The source is read from the target as
    # the runtime staged it, the copy the subject reads, so the judges and
    # the subject see the same files. The expected findings describe the
    # scenario's own target; on any other target they would be wrong, so
    # they are dropped and the run says so. The source goes either way.
    source_text = E.source(rt.target, scn.evidence.files) if rt.target and scn.evidence.files else ""
    expected_path = scn.resolve(scn.evidence.expected)
    expected_note = None
    if expected_path and target != own_target:
        expected_note = f"expected findings dropped: they describe {own_target}, and the run is on {target}"
        expected_path = None
    expected_text: str | None = None
    expected_data = None
    if expected_path:
        expected_text = expected_path.read_text(encoding="utf-8")
        expected_data = S.parse_text(expected_text, expected_path.suffix)
    resolved = {
        "run_id": run_id,
        # The scenario's content is inline; its path is a reference, so it is
        # recorded as the other paths are, relative to the repository.
        "scenario": {**scn.as_dict(), "path": V.shown(scn.path, ROOT)},
        "runtime": {"name": rt.name, "config": config, "target": V.shown(target, ROOT)},
        "providers": {"flags": int(flags), "names": [P.name(p) for p in P.members(flags)]},
        "effort": effort,
        "repeat": args.repeat,
        "models": {P.name(p): J.models_for(matrix, P.name(p)) for p in P.members(flags)},
        "subject_argv": argv_subject,
        "subject_model": model,
        "max_spend_usd": args.max_spend_usd,
        "guideline_sha": git_sha(ROOT),
        "target_sha": git_sha(target) if target else None,
        "evidence": {
            "files": list(scn.evidence.files),
            "source_chars": len(source_text),
            "lenses": scn.evidence.lenses,
            "expected": V.shown(expected_path, ROOT),
            "note": expected_note,
        },
        "versions": static_versions(target, rt.target, expected_path),
        "started_at": R.now(),
    }
    if scn.judges.agentic:
        resolved["versions"]["references"] = staged.versions
        resolved["notes"] = list(staged.notes)
    if planned:
        resolved["phases"] = planned
    if scn.subject.groups:
        # The optional groups this run takes; none is the scenario's default.
        resolved["groups"] = S.taken_groups(told)
    if resume is not None:
        resolved["source"] = resume.origin
    if args.rehearsal:
        # Every bound above is the rehearsal's. A rehearsal is never checked in.
        resolved["rehearsal"] = True
    (run_dir / "run.json").write_text(json.dumps(resolved, indent=2) + "\n", encoding="utf-8")
    print(f"run folder: {run_dir}")
    if resume is not None:
        print(resume.says(scn, args.max_spend_usd))
    if expected_note:
        print(expected_note)
    for note in staged.notes:
        print(note)

    if args.dry_run:
        print(json.dumps(resolved, indent=2))
        print("dry run: nothing was executed and no provider was called")
        return 0
    if args.preflight or args.rehearsal:
        # A rehearsal runs its preflight first, and spends nothing when a check fails.
        checked = preflight(args, scn, rt, run_dir, resolved, staged, stage_error, flags)
        if args.preflight or checked != 0:
            return checked

    missing = [P.name(p) for p in P.members(flags) if not P.available(p)]
    if missing and args.strict:
        print(f"strict: no key for {', '.join(missing)}", file=sys.stderr)
        return 3
    no_subject_key = [RT.SUBJECT_KEYS[n] for n in subject_keys(scn) if not os.environ.get(RT.SUBJECT_KEYS[n])]
    if scn.kind == "skill" and no_subject_key and args.strict:
        print(f"strict: the subject has no key of its own; set {', '.join(no_subject_key)}", file=sys.stderr)
        return 3

    # A qa subject runs no command, so no image is built for it: a container
    # run of one needs no engine.
    if isinstance(rt, RT.ContainerRuntime) and args.build and scn.kind != "qa":
        with CliStream(run_dir / "streams" / "build.jsonl") as build_stream:
            status = rt.build(build_stream)
        if status.code != 0:
            print(f"the image build failed with {status.code}; see streams/build.jsonl", file=sys.stderr)
            return 4

    # A run whose runtime config makes it machines of its own clones and
    # starts one here, for what the run asks before its first repeat. Each
    # repeat then gets a clone of its own, and the runtime's teardown
    # deletes the one the run still holds.
    if isinstance(rt, RT.VmRuntime):
        down = rt.boot()
        if down is not None:
            print(f"{down[1]}; no subject ran and no provider was called", file=sys.stderr)
            return 4

    # The runtime is ready, so it can say what it carries. run.json is
    # written again with the answer, before the subject runs.
    probed, notes = probe_versions(scn, rt, args.claude)
    resolved["versions"].update(probed)
    (run_dir / "run.json").write_text(json.dumps(resolved, indent=2) + "\n", encoding="utf-8")
    notes[:0] = staged.notes
    if expected_note:
        notes.insert(0, expected_note)
    screencast = None
    if args.screencast_port:
        from harness.capture import CdpScreencast

        screencast = CdpScreencast(FrameSink(run_dir / "streams" / "browser"), port=args.screencast_port)
        screencast.start(seconds=args.screencast_seconds)

    run = R.RunResult(
        run_id=run_id,
        scenario=scn.name,
        runtime=rt.name,
        started_at=resolved["started_at"],
        guideline_sha=resolved["guideline_sha"],
        target_sha=resolved["target_sha"],
        versions=resolved["versions"],
        subject={
            "kind": scn.kind,
            "skill": scn.subject.skill,
            "prompt": scn.subject.prompt,
            "argv": argv_subject,
            "model": model,
            "provider": scn.subject.provider,
            "target": V.shown(target, ROOT),
            "plugin": rt.plugin_path(),
            "max_turns": scn.subject.max_turns,
            "allowed_tools": list(scn.subject.allowed_tools),
            **subject_bounds(scn),
        },
        weights=scn.judges.weights if scn.judges.agentic else {},
        source=resume.origin if resume is not None else None,
    )
    if scn.subject.groups:
        run.subject["groups"] = S.taken_groups(told)

    env = subject_env(scn)
    budget = Budget(args.max_spend_usd)
    plan = Plan(
        plugin_name(ROOT),
        rt.plugin_path(),
        rt.target_path(),
        args.claude,
        model,
        subject_prices(matrix),
        budget,
        env,
    )

    streams = CliStream(run_dir / "streams" / "cli.jsonl")
    # What the harness runs where the subject runs: the checkpoints, the archive, the gates.
    harness = CliStream(run_dir / "streams" / "harness.jsonl") if scn.subject.output else None
    failed_subjects: list[int] = []
    # Each repeat's archive command, for a rehearsal's outcome.
    archived: dict[int, bool | None] = {}
    # A repeat starts only when what is left of the cap covers every phase it runs, so the cap
    # never cuts short a repeat whose first phases it let spend. Judges count toward the spend.
    need = repeat_need(scn)
    spenders = "the phases"
    if resume is not None and need is not None:
        # A resumed repeat starts only when what is left covers its judges too.
        need = round(need + S.judges_budget(scn, len(P.members(flags))), 6)
        spenders = "the phases and the judges"
    # A resumed run's repeats keep the numbers they had in the source.
    order = sorted(resume.repeats) if resume is not None else list(range(args.repeat))
    held = False
    try:
        for position, index in enumerate(order):
            if budget.reached():
                notes.append(f"{budget.says()}; repeat {index} and after did not run")
                held = True
            elif not budget.covers(need):
                left = (budget.cap or 0.0) - budget.spent
                notes.append(
                    f"repeat {index} and after did not run: ${left:.4f} of the run's ${budget.cap:g} spend cap is left, "
                    f"and {spenders} of a repeat may spend ${need:g}"
                )
                held = True
            if held:
                if resume is not None:
                    resume.origin["capped"] = order[position:]
                break
            mark = streams.count
            streams.note(f"[repeat {index}] start")
            # Every repeat starts in a workspace of its own, empty, or holding the milestone a resumed run starts from.
            seed = resume.seed(index, rt.sandbox / "seed" / str(index), str(scn.subject.output)) if resume else None
            rt.prepare_repeat(index, seed)
            if resume is not None and resume.repeats[index].note is not None:
                # Hidden as the phases before left it: the next hinted phase is shown it, and no other phase sees it.
                rt.hide(PH.HANDOFF)
            done: SkillRepeat | None = None
            if scn.kind == "qa":
                status, artifact, subject_usage = run_subject_qa(scn, streams, dict(os.environ), matrix, effort, model or "")
                models = [model] if model else []
                qa_provider = P.name(P.parse(scn.subject.provider or "anthropic"))
                subject_cost = J.cost_usd(matrix, qa_provider, model or "", subject_usage) if subject_usage else None
                budget.spent += subject_cost or 0.0
            elif scn.kind == "skill":
                why = None
                if resume is not None and seed is not None and harness is not None:
                    # Nothing runs on a tree other than the milestone's.
                    why = restored(rt, harness, plan, str(scn.subject.output), files_in(seed / str(scn.subject.output)))
                if why:
                    failed_start = RT.ExitStatus(code=2)
                    done = SkillRepeat(failed_start, "", [], {}, None, [], notes=[f"repeat {index}: {why}; no phase ran"])
                else:
                    done = run_skill(scn, rt, streams, harness, plan, index)
                if resume is not None:
                    done.phases = [*resume.carry(index, run_dir), *done.phases]
                status, artifact, models = done.status, done.answer, done.models
                subject_usage, subject_cost = done.usage, done.cost
                notes.extend(done.notes)
                archived[index] = done.archived
            else:
                status = rt.run(argv_subject, rt.workspace, env, streams, timeout_s=scn.subject.timeout_s)
                lines = [r["line"] for r in CliStream.read(run_dir / "streams" / "cli.jsonl")[mark:] if r.get("s") == "out"]
                artifact, models, is_error = read_envelope("\n".join(lines))
                subject_usage, subject_cost = read_envelope_spend("\n".join(lines))
                budget.spent += subject_cost or 0.0
                if is_error:
                    status = dataclasses.replace(status, is_error=True)
            if scn.kind != "qa" and model and models and not any(m.startswith(model) for m in models):
                notes.append(f"repeat {index}: the subject was pinned to {model}, and its result reports {', '.join(models)}")
            streams.note(f"[repeat {index}] exit {status.code}")

            art_dir = run_dir / "artifacts" / str(index)
            art_dir.mkdir(parents=True, exist_ok=True)
            paths = []
            if scn.artifact.stdout:
                (art_dir / "answer.md").write_text(artifact + "\n", encoding="utf-8")
                paths.append(f"artifacts/{index}/answer.md")
            parts = [artifact] if scn.artifact.stdout else []
            # One collection, so another machine's workspace is fetched once: the files and the archive.
            wanted = [*scn.artifact.files, *([PH.ARCHIVE] if scn.subject.output else [])]
            found = rt.collect(wanted) if wanted else []
            if isinstance(rt, RT.VmRuntime):
                # The repeat is over there: its gates ran and its workspace came back. Its own machine
                # goes now, or what its subject's Docker made, so the next repeat starts beside none of it.
                notes.extend(f"repeat {index}: {note}" for note in rt.end_repeat())
            zip_file = rt.workspace / PH.ARCHIVE
            file_paths, file_parts = collect_files(rt, [f for f in found if f != zip_file], art_dir, index)
            paths += file_paths
            parts += file_parts
            archive = None
            if zip_file in found:
                archive, kept_note = keep_archive(zip_file, art_dir, run_dir, done.commit if done else None)
                if kept_note:
                    notes.append(f"repeat {index}: {kept_note}")
                if archive:
                    paths += [archive["path"], archive["manifest"]]
            blob = "\n\n".join(p for p in parts if p.strip()) or "(the subject produced nothing)"

            if done is not None and done.cut_short:
                # The run's spend cap kept phases from running. The output is
                # not the one the scenario measures, and a judge would spend
                # past the cap, so the repeat is kept and not judged.
                print(f"  repeat {index} cut short by the run's spend cap; not judged")
                run.repeats.append(
                    R.RepeatResult(
                        index=index,
                        exit_status=status.as_dict(),
                        artifact_paths=paths,
                        subject_models=models,
                        subject_usage=subject_usage,
                        subject_cost_usd=subject_cost,
                        phases=done.phases,
                        archive=archive,
                        gates=done.gates,
                        cut_short=done.cut_short,
                    )
                )
                continue

            ended = done.ended_early if done is not None else None
            if not status.ok or ended:
                # A subject that failed, ran out of time, left no tree, or
                # left a subagent unanswered produced nothing worth a
                # judge's money, and a score of it would be a score of the
                # failure. The repeat is recorded with no judgement.
                failed_subjects.append(index)
                reason = "timed out" if status.timed_out else "is_error" if status.is_error else f"exit {status.code}"
                if ended and status.ok:
                    why = "left no tree" if ended["reason"] == "no_tree" else "ended with an Agent call unanswered"
                    reason = f"phase {ended['phase']} {why}"
                print(f"  repeat {index} subject failed ({reason}); not judged")
                run.repeats.append(
                    R.RepeatResult(
                        index=index,
                        exit_status=status.as_dict(),
                        artifact_paths=paths,
                        subject_models=models,
                        subject_usage=subject_usage,
                        subject_cost_usd=subject_cost,
                        phases=done.phases if done else None,
                        archive=archive,
                        gates=done.gates if done else None,
                        ended_early=ended,
                    )
                )
                if ended and position + 1 < len(order):
                    notes.append(
                        f"repeat {index} ended early, so the run ends: repeat {order[position + 1]} and after did not run"
                    )
                    break
                continue

            expected = E.named(expected_data, blob)
            if expected is not None:
                print(f"  repeat {index} names {len(expected['named'])} of {expected['expected']} planted findings")
            judgements: list[R.AnyJudgement]
            if scn.judges.agentic:
                judgements = [
                    *judge_agentic(told, rt.sandbox, staged, art_dir, run_dir, index, argv_subject, flags, effort, matrix, notes)
                ]
            else:
                # The lenses are the ones this repeat's answer cites, read from this checkout.
                cited = E.cited(ROOT / "lenses", blob) if scn.evidence.lenses else ""
                evidence = E.render(expected_text, source_text, cited)
                prompt = J.build_prompt(scn.rubric, describe_subject(told, argv_subject), blob, evidence=evidence)
                (art_dir / "judge-prompt.md").write_text(prompt, encoding="utf-8")
                judgements = [*J.judge_all(flags, prompt, effort, matrix)]
            budget.spent += sum(j.cost_usd or 0.0 for j in judgements)
            keep_judgements(run_dir, index, judgements)
            run.repeats.append(
                R.RepeatResult(
                    index=index,
                    exit_status=status.as_dict(),
                    artifact_paths=paths,
                    judgements=judgements,
                    expected=expected,
                    subject_models=models,
                    subject_usage=subject_usage,
                    subject_cost_usd=subject_cost,
                    phases=done.phases if done else None,
                    archive=archive,
                    gates=done.gates if done else None,
                )
            )
    finally:
        streams.close()
        if harness is not None:
            harness.close()
        if screencast is not None:
            result = screencast.stop()
            notes.append(f"screencast: {result.frames} frame(s)" + (f", {result.error}" if result.error else ""))

    if failed_subjects:
        notes.append(f"subject failed in repeat(s) {', '.join(map(str, failed_subjects))}; not judged")
    if resume is not None:
        resume.origin["repeats"] = [r.index for r in run.repeats]
    if isinstance(rt, RT.VmRuntime):
        # The other machine is given back before the results are written,
        # so what it removed there, a folder that stayed, or a fetch that
        # failed, is noted.
        notes.extend(rt.release())
    run.notes = notes
    if args.rehearsal:
        run.rehearsal = RH.outcome(scn, run.repeats, bool(failed_subjects), budget.cap, archived, held=held)
    if resume is not None:
        run.chain = chain_of(resume.folder, run)
    data, problems = write_record(run, run_dir)
    summary = data["summary"]
    if problems:
        return 5
    if (code := marked(run)) is not None:
        return code
    if failed_subjects:
        print(f"the subject failed in {len(failed_subjects)} of {len(run.repeats)} repeat(s)", file=sys.stderr)
        return 6
    if run.rehearsal and run.rehearsal["status"] in ("capped", "incomplete"):
        why = (
            "the run's spend cap cut it short"
            if run.rehearsal["status"] == "capped"
            else "a step it exists to prove did not happen"
        )
        print(f"the rehearsal did not prove the pipeline to its end: {why}", file=sys.stderr)
        return REHEARSAL_UNPROVEN
    if args.strict and summary["skipped"]:
        return 3
    return 0


# Judging a run's output again ----------------------------------------------

# The flags `judge` does not take: the subject's and the runtime's, and the groups, which are the source run's.
NOT_FOR_JUDGE = {
    "scenario": "--scenario",
    "groups": "--with",
    "repeat": "--repeat",
    "runtime": "--runtime",
    "runtime_config": "--runtime-config",
    "target": "--target",
    "subject_model": "--subject-model",
    "preflight": "--preflight",
    "rehearsal": "--rehearsal",
    "build": "--build",
    "screencast_port": "--screencast-port",
}


@dataclasses.dataclass
class SourceRepeat:
    """A repeat of the run judged again: its index, the commit its archive holds, and why it is refused, when it is."""

    index: int
    commit: str | None = None
    refused: str | None = None
    # The phases the source run's results.json lists as run in this repeat, each with how it ended and no spend;
    # None when it lists none.
    phases: list[dict[str, Any]] | None = None

    @property
    def ran(self) -> list[str] | None:
        """The names of the phases that ran in the repeat; None when the source's record lists none."""
        return [p["name"] for p in self.phases] if self.phases else None


# What a run that judges another run's output again keeps of each phase its source's repeat ran. A phase's
# tool calls that named the benchmark's run folders are kept, so the output a marked subject made stays marked.
PHASE_KEPT = ("name", "session", "status", "capped", "read_runs")


def read_record(path: Path) -> dict[str, Any] | None:
    """A JSON object a run folder holds, or None when the file is not there or holds no object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def source_repeats(source: Path, results: dict[str, Any] | None) -> list[SourceRepeat]:
    """Every repeat the source run recorded or kept artifacts for, in order, each refused when its output cannot be judged.

    A repeat is refused when it kept no archive, when its archive does not
    open as a zip or holds no file, and when the archive's SHA-256 is not
    the one the source run recorded: that output is not the one the run
    made. A repeat that was never judged, because a phase failed, the run
    ended early, or a judge missed, is judged like any other. Each repeat
    carries the phases the source run's record lists as run in it, each
    with how it ended.
    """
    recorded: dict[int, dict[str, Any]] = {}
    ran: dict[int, list[dict[str, Any]]] = {}
    listed = (results or {}).get("repeats")
    for repeat in listed if isinstance(listed, list) else []:
        if isinstance(repeat, dict) and isinstance(repeat.get("index"), int):
            archive = repeat.get("archive")
            recorded[repeat["index"]] = archive if isinstance(archive, dict) else {}
            phases = repeat.get("phases")
            listed_phases = (
                [
                    {k: p[k] for k in PHASE_KEPT if k in p}
                    for p in phases
                    if isinstance(p, dict) and isinstance(p.get("name"), str)
                ]
                if isinstance(phases, list)
                else []
            )
            if listed_phases:
                ran[repeat["index"]] = listed_phases
    folder = source / "artifacts"
    kept = {int(d.name) for d in folder.iterdir() if d.is_dir() and d.name.isdigit()} if folder.is_dir() else set()
    out: list[SourceRepeat] = []
    for index in sorted({*kept, *recorded}):
        zip_file = folder / str(index) / A.ZIP
        was = recorded.get(index, {})
        if not zip_file.is_file():
            out.append(SourceRepeat(index, refused="the source run kept no archive of its output"))
        elif not A.readable(zip_file):
            out.append(SourceRepeat(index, refused="its archive does not open as a zip"))
        elif not (found := A.record(zip_file, source))["files"]:
            out.append(SourceRepeat(index, refused="its archive holds no file"))
        elif was.get("sha256") and was["sha256"] != found["sha256"]:
            why = f"its archive's SHA-256 is {found['sha256']}, and the source run recorded {was['sha256']}"
            out.append(SourceRepeat(index, refused=why))
        else:
            commit = was.get("commit")
            out.append(SourceRepeat(index, commit=commit if isinstance(commit, str) else None, phases=ran.get(index)))
    return out


def command_judge(args: argparse.Namespace) -> int:
    """Judge an earlier run's archived output again, with this checkout's judges and no subject run.

    The scenario is this checkout's, found by the name the source run
    records, with the groups the source run took. Each repeat's judges are
    told of the phases that ran in it, and its rubric takes the sentence of
    a group only when every one of the group's phases ran in it. Every repeat
    whose archive can be judged is staged as a run stages it before its
    judges. The others are refused with their reason, and a source with
    nothing to judge makes no run folder. The run's spend cap is the
    judges' budgets over the repeats it judges, unless `--max-spend-usd`
    names one.
    """
    given = [flag for dest, flag in NOT_FOR_JUDGE.items() if getattr(args, dest) not in (None, False)]
    if given:
        told = ", ".join(given)
        print(f"judge takes its scenario, groups, and output from the source run; {told} is not for it", file=sys.stderr)
        return 2
    if not args.source:
        print("judge needs --source, the run folder whose archived output it judges again", file=sys.stderr)
        return 2
    source = Path(args.source).resolve()
    resolved = read_record(source / "run.json") or {}
    scenario, runtime, groups = resolved.get("scenario"), resolved.get("runtime"), resolved.get("groups")
    name = scenario.get("name") if isinstance(scenario, dict) else None
    ran_on = runtime.get("name") if isinstance(runtime, dict) else None
    if not isinstance(name, str) or ran_on not in RT.NAMES:
        print(f"{source} is not a run folder: it holds no run.json that names its scenario and its runtime", file=sys.stderr)
        return 2
    if (code := refuse_fork(source)) is not None:
        return code
    taken = [str(g) for g in groups] if isinstance(groups, list) else []
    try:
        base = S.load(S.find(name, SCENARIOS))
        scn = S.select(base, taken)
        flags = P.parse(args.providers if args.providers is not None else scn.judges.providers)
    except (S.ScenarioError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if not (scn.subject.output and scn.judges.agentic):
        print(
            f"scenario {scn.name}: judge has agentic judges read the archive of an output folder, "
            "and this scenario builds no output folder or has no agentic judges",
            file=sys.stderr,
        )
        return 2
    repeats = source_repeats(source, read_record(source / "results.json"))
    for repeat in repeats:
        if repeat.refused:
            print(f"repeat {repeat.index} is not judged: {repeat.refused}", file=sys.stderr)
    judged = [r for r in repeats if not r.refused]
    if not judged:
        print(f"{source} holds no output to judge: no run folder was made and no judge started", file=sys.stderr)
        return 2
    if resolved.get("rehearsal"):
        # A rehearsal's output is judged within a rehearsal's bounds: each judge's budget cut as a rehearsal
        # cuts it, and the run capped at a rehearsal's cap, which a flag can lower and never raise.
        if args.max_spend_usd is not None and args.max_spend_usd > RH.MAX_SPEND_USD:
            print(
                f"the source is a rehearsal, whose judges spend at most ${RH.MAX_SPEND_USD:g}; --max-spend-usd can lower that, "
                f"and {args.max_spend_usd:g} would raise it",
                file=sys.stderr,
            )
            return 2
        base = dataclasses.replace(base, judges=dataclasses.replace(base.judges, budget=RH.budget(base.judges.budget)))
        scn = S.select(base, taken)
    # What each repeat's judges are told: the phases that ran in it, and the sentence of each group whose every phase did.
    per_repeat = {r.index: S.as_ran(base, taken, r.ran) for r in judged}
    cap = args.max_spend_usd if args.max_spend_usd is not None else S.judging_cap(scn, len(judged), len(P.members(flags)))
    if resolved.get("rehearsal") and cap is not None:
        cap = min(cap, RH.MAX_SPEND_USD)
    run_id, run_dir = new_run_dir(runs_folder(args.out, scn.name, source), scn.name)
    sandbox = RT.new_sandbox()
    try:
        # A run that can spend holds this machine awake until it ends; a dry run does not.
        with PF.held_awake(not args.dry_run) as note:
            if note:
                print(note, file=sys.stderr)
            return judge_again(
                args, scn, per_repeat, source, resolved, repeats, run_id, run_dir, sandbox, flags, cap, str(ran_on)
            )
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def judge_again(
    args: argparse.Namespace,
    scn: S.Scenario,
    per_repeat: dict[int, S.Scenario],
    source: Path,
    ran: dict[str, Any],
    repeats: list[SourceRepeat],
    run_id: str,
    run_dir: Path,
    sandbox: Path,
    flags: P.Provider,
    cap: float | None,
    runtime: str,
    staged: RF.Staged | None = None,
    carry: dict[int, Carry] | None = None,
) -> int:
    """Everything after the run folder of `judge` exists: the caller removes the sandbox whatever happens here.

    Each repeat judged gets the source's artifacts but its judge prompt: the
    archive, its manifest, the answer, and the collected files. The judges
    read the archive's tree, as a run's judges do, and their prompt is made
    of `per_repeat`, the scenario as that repeat ran it. The repeat records
    the archive, the judgements, and the phases its source's repeat ran,
    each with how it ended and none of its spend, so a judge of this run
    tells its judges the same. No subject ran, so it records no subject
    spend.

    `staged` is the references when the caller staged them. With `carry`, a
    resume of the source's judges: each repeat runs only the judges its
    entry names and carries the source's other judgements, which the caller
    checked were given this run's task on this archive, so the repeat keeps
    the source's judge prompt.
    """
    effort = args.effort or scn.judges.effort
    matrix = J.load_matrix(MODELS)
    if staged is None:
        try:
            staged = RF.stage(scn.judges.references, ROOT, sandbox / "references", V.plugin_version(ROOT))
        except RF.StageError as exc:
            print(exc, file=sys.stderr)
            return 2
    # The repeats to judge; once the run ends, the repeats judged, and the rest under `capped`.
    origin: dict[str, Any] = {
        "run_id": str(ran.get("run_id") or source.name),
        "path": V.shown(source, ROOT),
        "repeats": [r.index for r in repeats if not r.refused],
        "refused": [{"repeat": r.index, "reason": r.refused} for r in repeats if r.refused],
        "capped": [],
    }
    if scn.subject.groups:
        # The groups each repeat's rubric takes: those the source run took whose every phase ran in the repeat.
        taken = S.taken_groups(scn)
        origin["rubric_groups"] = [
            {"repeat": r.index, "groups": S.ran_groups(scn, taken, r.ran)} for r in repeats if not r.refused
        ]
    if carry is not None:
        # Which judges each repeat runs here, and whose judgements it carries from the source.
        origin["judges"] = [
            {
                "repeat": r.index,
                "run": [P.name(p) for p in P.members(carry[r.index].run)],
                "carried": [j.provider for j in carry[r.index].carried],
            }
            for r in repeats
            if not r.refused
        ]
    notes = list(staged.notes)
    resolved: dict[str, Any] = {
        "run_id": run_id,
        "source": origin,
        "scenario": {**scn.as_dict(), "path": V.shown(scn.path, ROOT)},
        "runtime": {"name": runtime},
        "providers": {"flags": int(flags), "names": [P.name(p) for p in P.members(flags)]},
        "effort": effort,
        "models": {P.name(p): J.models_for(matrix, P.name(p)) for p in P.members(flags)},
        "subject_model": ran.get("subject_model"),
        "max_spend_usd": cap,
        "guideline_sha": git_sha(ROOT),
        "versions": {**static_versions(None, None, None), "references": staged.versions},
        "notes": list(notes),
        "started_at": R.now(),
    }
    if scn.subject.groups:
        resolved["groups"] = S.taken_groups(scn)
    if ran.get("rehearsal"):
        # A rehearsal's output stays a rehearsal's, whoever judges it, and is never checked in.
        resolved["rehearsal"] = True
    (run_dir / "run.json").write_text(json.dumps(resolved, indent=2) + "\n", encoding="utf-8")
    print(f"run folder: {run_dir}")
    for note in notes:
        print(note)
    if args.dry_run:
        print(json.dumps(resolved, indent=2))
        print("dry run: no judge was called")
        return 0
    missing = [P.name(p) for p in P.members(flags) if not P.available(p)]
    if missing and args.strict:
        print(f"strict: no key for {', '.join(missing)}", file=sys.stderr)
        return 3

    run = R.RunResult(
        run_id=run_id,
        scenario=scn.name,
        runtime=runtime,
        started_at=resolved["started_at"],
        guideline_sha=resolved["guideline_sha"],
        versions=resolved["versions"],
        subject={
            "kind": scn.kind,
            "skill": scn.subject.skill,
            "prompt": scn.subject.prompt,
            "model": resolved["subject_model"],
            **subject_bounds(scn),
        },
        weights=scn.judges.weights,
        source=origin,
    )
    budget = Budget(cap)
    # A repeat's judges start only when what is left of the cap covers their budgets, so no judge is handed
    # dollars the cap does not hold. The judges of a repeat that started still judge it.
    to_judge = [r.index for r in repeats if not r.refused]
    for repeat in (r for r in repeats if not r.refused):
        runs = carry[repeat.index].run if carry is not None else flags
        need = S.judges_budget(scn, len(P.members(runs)))
        if need and not budget.covers(need):
            origin["capped"] = to_judge[to_judge.index(repeat.index) :]
            left = (budget.cap or 0.0) - budget.spent
            notes.append(
                f"repeat {repeat.index} and after were not judged: ${left:.4f} of the run's ${budget.cap:g} spend cap is left, "
                f"and the judges of a repeat may spend ${need:g}"
            )
            break
        index = repeat.index
        kept = source / "artifacts" / str(index)
        art_dir = run_dir / "artifacts" / str(index)
        shutil.copytree(kept, art_dir, symlinks=True)
        prompt = art_dir / "judge-prompt.md"
        if carry is None:
            prompt.unlink(missing_ok=True)  # the source's own; this run writes its own
        paths = sorted(p.relative_to(run_dir).as_posix() for p in art_dir.rglob("*") if p.is_file() and p != prompt)
        archive = {**A.record(art_dir / A.ZIP, run_dir), "commit": repeat.commit}
        judgements = (
            judge_agentic(per_repeat[index], sandbox, staged, art_dir, run_dir, index, [], runs, effort, matrix, notes)
            if runs
            else []
        )
        budget.spent += sum(j.cost_usd or 0.0 for j in judgements)
        carried = carry[index].carried if carry is not None else []
        for j in carried:
            # The transcript of a carried judgement comes along, so the record names a file of this run.
            transcript = source / "judgements" / f"{index}-{j.provider}.jsonl"
            if transcript.is_file():
                (run_dir / "judgements").mkdir(parents=True, exist_ok=True)
                shutil.copyfile(transcript, run_dir / "judgements" / transcript.name)
        order = [P.name(p) for p in P.Provider]
        judgements = sorted([*judgements, *carried], key=lambda j: order.index(j.provider))
        keep_judgements(run_dir, index, [*judgements])
        # No subject ran, so the repeat carries no subject spend, and its exit status is 0. Its phases are its
        # source's, as they ran there, with no spend: a judge of this run tells its judges the same.
        run.repeats.append(
            R.RepeatResult(
                index=index,
                exit_status={"code": 0},
                artifact_paths=paths,
                judgements=[*judgements],
                phases=repeat.phases,
                archive=archive,
            )
        )
    origin["repeats"] = [r.index for r in run.repeats]
    for key in ("rubric_groups", "judges"):
        if key in origin:
            origin[key] = [g for g in origin[key] if g["repeat"] in origin["repeats"]]
    run.notes = notes
    run.chain = chain_of(source, run)
    data, problems = write_record(run, run_dir)
    if problems:
        return 5
    if (code := marked(run)) is not None:
        return code
    if args.strict and data["summary"]["skipped"]:
        return 3
    return 0


# Resuming a run from a milestone -------------------------------------------

# The flags `resume` does not take: what the source run decides, and a rehearsal's cut bounds.
NOT_FOR_RESUME = {
    "scenario": "--scenario",
    "groups": "--with",
    "repeat": "--repeat",
    "runtime": "--runtime",
    "target": "--target",
    "subject_model": "--subject-model",
    "rehearsal": "--rehearsal",
}


@dataclasses.dataclass
class Milestone:
    """What a phase of the source run left, and the source's records up to it: what a resumed repeat restores and carries.

    `zip` is the phase's checkpoint as a zip, and `files` the folder of the
    files the scenario collected after the phase. `sha256` and `commit` are
    what the source run recorded of the zip. `note` is the handoff note as
    it stood after the phase, when a hinted phase had kept one. `folder` is
    the run folder that kept it: the source, or an earlier folder of its
    chain.
    """

    phase: str
    zip: Path
    files: Path
    sha256: str | None
    commit: str | None
    carried: list[dict[str, Any]]
    note: Path | None = None
    folder: Path | None = None


def source_milestones(source: Path, results: dict[str, Any] | None) -> dict[int, tuple[dict[str, Milestone], dict[str, str]]]:
    """Each repeat the source run recorded: the milestone of each phase that left one, and why a phase's is refused.

    A phase's record names its milestone. A run recorded before phases
    kept milestones names none. Its archive is then the milestone of its
    last phase, when the archive's commit is that phase's checkpoint, and
    refused otherwise.
    """
    out: dict[int, tuple[dict[str, Milestone], dict[str, str]]] = {}
    listed = (results or {}).get("repeats")
    for repeat in listed if isinstance(listed, list) else []:
        if not isinstance(repeat, dict) or not isinstance(repeat.get("index"), int):
            continue
        index = repeat["index"]
        phases = repeat.get("phases")
        records = (
            [p for p in phases if isinstance(p, dict) and isinstance(p.get("name"), str)] if isinstance(phases, list) else []
        )
        found: dict[str, Milestone] = {}
        refused: dict[str, str] = {}
        for at, record in enumerate(records):
            kept = record.get("milestone")
            if isinstance(kept, dict) and isinstance(kept.get("path"), str):
                zip_file = source / kept["path"]
                found[record["name"]] = Milestone(
                    record["name"],
                    zip_file,
                    zip_file.parent / "workspace",
                    kept.get("sha256"),
                    kept.get("commit"),
                    records[: at + 1],
                    source / kept["handoff"] if isinstance(kept.get("handoff"), str) else None,
                    source,
                )
        if records and not any("milestone" in r for r in records):
            last = records[-1]
            given = repeat.get("archive")
            archive: dict[str, Any] = given if isinstance(given, dict) else {}
            if not last.get("checkpoint"):
                refused[last["name"]] = f"its last phase, {last['name']}, left no checkpoint"
            elif archive.get("commit") != last["checkpoint"]:
                refused[last["name"]] = (
                    f"its archive holds the commit {archive.get('commit')}, not the checkpoint of its last phase, "
                    f"{last['name']}, which is {last['checkpoint']}"
                )
            else:
                zip_file = source / "artifacts" / str(index) / A.ZIP
                found[last["name"]] = Milestone(
                    last["name"],
                    zip_file,
                    zip_file.parent / "workspace",
                    archive.get("sha256"),
                    archive["commit"],
                    records,
                    folder=source,
                )
        out[index] = (found, refused)
    return out


def earlier_milestone(source: Path, index: int, phase: str) -> Milestone | None:
    """The milestone of `phase` in repeat `index` that the nearest folder before `source` in its chain kept; None when none did.

    A resume copies only the milestone it restored, and an earlier phase's
    milestone stays in the folder that made it. The chain (`harness.chain`)
    reaches that folder, so a resume of the chain's newest folder can
    start after any phase before it.
    """
    folders, _ = CH.lineage(source)
    for folder in reversed(folders[:-1]):
        found, _ = source_milestones(folder, read_record(folder / "results.json")).get(index, ({}, {}))
        if phase in found:
            return found[phase]
    return None


def within(name: str) -> bool:
    """Whether a zip member's name is a path inside its tree: not absolute, and never climbing out with `..`."""
    return bool(name) and not name.startswith("/") and ".." not in PurePosixPath(name).parts


def milestone_refusal(milestone: Milestone, source: Path) -> str | None:
    """Why a repeat cannot start from this milestone, or None when it can.

    It must be a zip in the source's folder that opens and holds a file,
    whose SHA-256 is the one the source run recorded, and whose commit,
    which `git archive` writes as the zip's comment, is the one recorded.
    Every member is a path inside the tree.
    """
    if not milestone.zip.resolve().is_relative_to(source):
        return "its milestone's path leaves the source run's folder"
    shown = milestone.zip.relative_to(source).as_posix()
    if not milestone.zip.is_file():
        return f"the source run kept no zip of its milestone at {shown}"
    if not A.readable(milestone.zip):
        return f"its milestone, {shown}, does not open as a zip"
    found = A.record(milestone.zip, source)
    if not found["files"]:
        return f"its milestone, {shown}, holds no file"
    if not milestone.sha256:
        return f"the source run recorded no SHA-256 of its milestone, {shown}, so nothing says it is the one that run made"
    if milestone.sha256 != found["sha256"]:
        return f"its milestone's SHA-256 is {found['sha256']}, and the source run recorded {milestone.sha256}"
    with zipfile.ZipFile(milestone.zip) as zf:
        comment = zf.comment.decode("utf-8", errors="replace").strip()
        outside = next((i.filename for i in zf.infolist() if not within(i.filename)), None)
    if comment and milestone.commit and comment != milestone.commit:
        return f"its milestone holds the commit {comment}, and the source run recorded {milestone.commit}"
    if outside is not None:
        return f"its milestone names a path outside its tree: {outside}"
    note = milestone.note
    if note is not None and not (note.resolve().is_relative_to(source) and note.is_file()):
        return "the source run recorded a handoff note with its milestone, and kept none in its folder"
    return None


def unpack(zip_file: Path, dest: Path) -> None:
    """Unpack a checkpoint's zip as `git archive` wrote it: each file with its executable bit, each symlink a link.

    Every member is a path inside the tree (`milestone_refusal` refuses any
    other), and the links are made last, so no file is written through one.
    """
    links: list[tuple[Path, str]] = []
    with zipfile.ZipFile(zip_file) as zf:
        for info in zf.infolist():
            path = dest / info.filename
            # git archive writes a Unix mode only where it matters: an executable file, and a symlink.
            mode = info.external_attr >> 16 if info.create_system == 3 else 0
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            elif stat.S_ISLNK(mode):
                links.append((path, zf.read(info).decode("utf-8")))
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(zf.read(info))
                if mode & 0o111:
                    path.chmod(0o755)
    for path, points in links:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(points)


def files_in(folder: Path) -> int:
    """How many files a folder holds, less its .git, counted as `PH.COUNT` counts them where the subject runs.

    A symlink is a file, to a folder or not, and is not followed.
    """
    count = 0
    for root, dirs, names in os.walk(folder):
        if Path(root) == folder:
            dirs[:] = [d for d in dirs if d != ".git"]
        count += len(names) + sum(1 for d in dirs if os.path.islink(os.path.join(root, d)))
    return count


def restored(rt: RT.BaseRuntime, harness: CliStream, plan: Plan, folder: str, want: int) -> str | None:
    """Why the output folder where the subject runs does not hold the `want` files restored into it, or None when it does."""
    status, out = harness_run(rt, harness, plan, ["sh", "-c", PH.COUNT, "sh", folder])
    count = next((int(line.strip()) for line in reversed(out) if line.strip().isdigit()), None)
    if status.ok and count == want:
        return None
    held = f"holds {count}" if count is not None else f"could not be counted (exit {status.code}; see streams/harness.jsonl)"
    return (
        f"the milestone did not arrive whole where the subject runs: it holds {want} file(s) of {folder}, and that folder {held}"
    )


@dataclasses.dataclass
class Resume:
    """A run that starts from an earlier run's milestones: what each repeat restores, and what it carries.

    `scenario` holds every phase the source took, which the judges are
    told of. `origin` is what `run.json` and `results.json` name the
    source by. `repeats` holds each repeat resumed, by the number it had
    in the source, with its milestone. `folder` is the source's run folder.
    """

    scenario: S.Scenario
    after: str
    origin: dict[str, Any]
    repeats: dict[int, Milestone]
    folder: Path

    def says(self, scn: S.Scenario, cap: float | None) -> str:
        """One line on what the run resumes and what it may spend, for the console."""
        each = "; ".join(f"repeat {i} from {m.zip}, sha256 {m.sha256}" for i, m in sorted(self.repeats.items()))
        runs = ", ".join(p.name for p in scn.subject.phases)
        capped = f"${cap:g}" if cap is not None else "none"
        return f"resume of {self.origin['run_id']} after {self.after}: runs {runs}; {each}; spend cap {capped}"

    def seed(self, index: int, dest: Path, folder: str) -> Path:
        """What a repeat's workspace starts as: the milestone's tree as the output folder, and its collected files."""
        milestone = self.repeats[index]
        unpack(milestone.zip, dest / folder)
        if milestone.files.is_dir():
            shutil.copytree(milestone.files, dest, dirs_exist_ok=True)
        if milestone.note is not None:
            # Beside the output folder, where the harness hides it before the first phase runs.
            shutil.copyfile(milestone.note, dest / PH.HANDOFF)
        return dest

    def carry(self, index: int, run_dir: Path) -> list[dict[str, Any]]:
        """The source's records of the phases up to the milestone, each marked carried, with the milestone copied into this run.

        The milestone the repeat restored goes under this run's
        `artifacts/<repeat>/milestones/<phase>/`, and its phase's record names
        that copy. An earlier phase's milestone stays in the source's folder,
        which `source` names, and its record here names none.
        """
        milestone = self.repeats[index]
        dest = run_dir / "artifacts" / str(index) / MILESTONES / milestone.phase
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(milestone.zip, dest / A.ZIP)
        A.write_manifest(dest / A.ZIP)
        collected: list[str] = []
        if milestone.files.is_dir():
            shutil.copytree(milestone.files, dest / "workspace", dirs_exist_ok=True)
            collected = sorted(p.relative_to(milestone.files).as_posix() for p in milestone.files.rglob("*") if p.is_file())
        kept = {**A.record(dest / A.ZIP, run_dir), "commit": milestone.commit, "collected": collected}
        if milestone.note is not None:
            shutil.copyfile(milestone.note, dest / PH.HANDOFF)
            kept["handoff"] = (dest / PH.HANDOFF).relative_to(run_dir).as_posix()
        out = []
        for record in milestone.carried:
            copy = {k: v for k, v in record.items() if k != "milestone"}
            if copy["name"] == milestone.phase:
                copy["milestone"] = kept
            out.append({**copy, "carried": True})
        return out


def command_resume(args: argparse.Namespace) -> int:
    """Start a new run from a phase's milestone of an earlier run: the phases after it, the gates, the archive, the judges.

    The scenario is this checkout's, found by the name the source run
    records, with the groups it took. The runtime, its config unless
    `--runtime-config` names one, the target, and the subject's model are
    the source's. Every repeat the source recorded is resumed from its
    milestone after the phase, and one without a milestone that can be
    restored is refused with its reason. A phase's milestone is the one the
    source kept, or, when it kept none, the one the nearest folder of its
    chain kept (`earlier_milestone`). The run's spend cap is the caps of
    the phases it runs and the judges' budgets, over the repeats it resumes,
    unless `--max-spend-usd` names one. A resume after the last phase
    resumes the judges instead (`resume_judges`).
    """
    given = [flag for dest, flag in NOT_FOR_RESUME.items() if getattr(args, dest) not in (None, False)]
    if given:
        told = ", ".join(given)
        print(
            f"resume takes its scenario, groups, runtime, target, and subject model from the source run; {told} is not for it",
            file=sys.stderr,
        )
        return 2
    if not args.source:
        print("resume needs --source, the run folder a new run starts from", file=sys.stderr)
        return 2
    source = Path(args.source).resolve()
    ran = read_record(source / "run.json") or {}
    scenario, runtime, groups = ran.get("scenario"), ran.get("runtime"), ran.get("groups")
    name = scenario.get("name") if isinstance(scenario, dict) else None
    ran_on = runtime.get("name") if isinstance(runtime, dict) else None
    if not isinstance(name, str) or not isinstance(runtime, dict) or ran_on not in RT.NAMES:
        print(f"{source} is not a run folder: it holds no run.json that names its scenario and its runtime", file=sys.stderr)
        return 2
    if (code := refuse_fork(source)) is not None:
        return code
    if ran.get("rehearsal"):
        print(
            f"{source} is a rehearsal, whose every bound was cut small; run the scenario rather than resume it", file=sys.stderr
        )
        return 2
    taken = [str(g) for g in groups] if isinstance(groups, list) else []
    try:
        base = S.load(S.find(name, SCENARIOS))
        whole = S.select(base, taken)
        flags = P.parse(args.providers if args.providers is not None else whole.judges.providers)
    except (S.ScenarioError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if not (whole.subject.phases and whole.subject.output):
        print(
            f"scenario {whole.name}: resume continues a subject in phases that builds an output folder, and this one does not",
            file=sys.stderr,
        )
        return 2
    names = [p.name for p in whole.subject.phases]
    kept = source_milestones(source, read_record(source / "results.json"))
    # By default, the last phase any repeat kept a milestone of, or one it refuses, which then says why.
    after = args.after or next((n for n in reversed(names) if any(n in f or n in w for f, w in kept.values())), None)
    if after is None:
        print(f"{source} kept no milestone of a phase to resume from: no run folder was made", file=sys.stderr)
        return 2
    if after not in names:
        print(f"--after names {after}, and the phases of the source run are {', '.join(names)}", file=sys.stderr)
        return 2
    rest = whole.subject.phases[names.index(after) + 1 :]
    if not rest:
        # Every phase ran: what is left to resume is the judges.
        return resume_judges(args, source, ran, base, taken, after, str(ran_on))
    if args.judges is not None:
        print(
            f"--judges names the judges to run again of a run whose phases all ran; a resume after {after} runs "
            f"{', '.join(p.name for p in rest)}, and every judge judges what they build",
            file=sys.stderr,
        )
        return 2
    if rest[0].session == "resume":
        print(
            f"phase {rest[0].name} continues the session of {after}, which only the source run held, "
            "so it cannot start from a milestone",
            file=sys.stderr,
        )
        return 2
    resumed: dict[int, Milestone] = {}
    refused: list[dict[str, Any]] = []
    for index, (found, why) in sorted(kept.items()):
        milestone = found.get(after)
        if milestone is None and after not in why:
            # The source kept none of that phase: the nearest folder of its chain that did.
            milestone = earlier_milestone(source, index, after)
        if milestone is None:
            reason: str | None = why.get(after, f"the source run kept no milestone after {after}")
        else:
            reason = milestone_refusal(milestone, milestone.folder or source)
        if milestone is not None and reason is None:
            resumed[index] = milestone
            continue
        refused.append({"repeat": index, "reason": reason})
        print(f"repeat {index} is not resumed: {reason}", file=sys.stderr)
    if not resumed:
        print(
            f"{source} holds no milestone to resume after {after}: no run folder was made and no phase started", file=sys.stderr
        )
        return 2
    # The phases after the milestone, and no cap of the scenario's own: that one covers a run from its first phase.
    scn = dataclasses.replace(whole, subject=dataclasses.replace(whole.subject, phases=list(rest)), max_spend_usd=None)
    if ran_on not in scn.runtimes:
        print(f"scenario {scn.name} runs on {', '.join(scn.runtimes)}, not on {ran_on}, where the source ran", file=sys.stderr)
        return NOT_LISTED
    config: dict = {}
    if args.runtime_config:
        path = Path(args.runtime_config)
        config = S.parse_text(path.read_text(encoding="utf-8"), path.suffix) or {}
    elif isinstance(runtime.get("config"), dict):
        config = dict(runtime["config"])  # the config the source ran with, as its run.json recorded it
    shown = runtime.get("target")
    target = (ROOT / shown).resolve() if isinstance(shown, str) else None
    if target is not None and not target.is_dir():
        print(f"the target the source ran on, {shown}, is not a folder here", file=sys.stderr)
        return 2
    args.repeat = len(resumed)
    args.subject_model = ran.get("subject_model") if isinstance(ran.get("subject_model"), str) else None
    if args.max_spend_usd is None:
        args.max_spend_usd = S.spend_cap(scn, len(resumed), len(P.members(flags)))
    versions = ran.get("versions")
    checkout = versions.get("checkout") if isinstance(versions, dict) else None
    origin: dict[str, Any] = {
        "run_id": str(ran.get("run_id") or source.name),
        "path": V.shown(source, ROOT),
        "after": after,
        "checkout": checkout if isinstance(checkout, dict) else None,
        "milestones": [
            {
                "repeat": i,
                "run_id": (m.folder or source).name,
                "path": m.zip.relative_to(m.folder or source).as_posix(),
                "sha256": m.sha256,
                "commit": m.commit,
            }
            for i, m in sorted(resumed.items())
        ],
        "repeats": sorted(resumed),
        "refused": refused,
        "capped": [],
    }
    run_id, run_dir = new_run_dir(runs_folder(args.out, scn.name, source), scn.name)
    effort = args.effort or scn.judges.effort
    resume = Resume(whole, after, origin, resumed, source)
    return launch(
        args,
        scn,
        str(ran_on),
        config,
        run_dir,
        run_id,
        target,
        scn.resolve(scn.subject.target),
        flags,
        effort,
        J.load_matrix(MODELS),
        resume,
    )


# Resuming a run's judges ---------------------------------------------------

# What a resume of the judges does not take besides what resume refuses: a runtime's flags, since no phase runs, and
# --providers, since the run's judges are the source's and --judges names those that run again.
NOT_FOR_RESUMED_JUDGES = {**NOT_FOR_JUDGE, "providers": "--providers"}


@dataclasses.dataclass
class Carry:
    """One repeat of a resume of the judges: the judges it runs, and the source's judgements it carries."""

    run: P.Provider
    carried: list[RF.Judged]


def carry_plan(
    source: Path, results: dict[str, Any] | None, index: int, weights: dict[str, float], named: P.Provider | None
) -> Carry | str:
    """What a repeat runs and carries, or why it is refused: the judges `named`, or those that did not answer in it.

    The repeat must hold the source's judgements, each an agentic one of
    this scenario's references, and the SHA-256 of the archive they read.
    A carried judgement names this run's copy of its transcript, and keeps
    the answer its judge submitted.
    """
    listed = (results or {}).get("repeats")
    record = next((r for r in listed if isinstance(r, dict) and r.get("index") == index), {}) if isinstance(listed, list) else {}
    given = record.get("judgements")
    if not isinstance(given, list) or not given:
        return "the source judged no output of it, so it holds no judgement to carry"
    archive = record.get("archive")
    if not (isinstance(archive, dict) and archive.get("sha256")):
        return "the source recorded no SHA-256 of the archive its judges read, so nothing says its judgements are of this output"
    judged: list[RF.Judged] = []
    for item in given:
        j = RF.Judged.carried_from(item, weights) if isinstance(item, dict) else None
        if j is None:
            who = item.get("provider") if isinstance(item, dict) else None
            return f"its judgement by {who or 'a judge it does not name'} is not an agentic one of this scenario's references"
        judged.append(j)
    run = named if named is not None else P.Provider(0)
    if named is None:
        for j in judged:
            if R.score_of(j) is None:  # it did not answer: an error, a miss, or no key
                run |= P.parse(j.provider)
    carried = [j for j in judged if not P.parse(j.provider) & run]
    for j in carried:
        j.transcript = f"judgements/{index}-{j.provider}.jsonl"
        j.answer = (read_record(source / "judgements" / f"{index}-{j.provider}.json") or {}).get("answer")
    return Carry(run, carried)


def first_difference(there: str, here: str) -> str:
    """Where two judge prompts part: the first line that differs, as each one reads."""
    a, b = there.splitlines(), here.splitlines()
    at = next((n for n, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))

    def says(lines: list[str]) -> str:
        if at >= len(lines):
            return "nothing"
        line = lines[at]
        return repr(line if len(line) <= 160 else line[:157] + "...")

    return f"line {at + 1} reads {says(a)} there, and {says(b)} here"


def task_refusal(source: Path, index: int, scn: S.Scenario, sandbox: Path, staged: RF.Staged) -> str | None:
    """Why a repeat's judgements are not carried into this run, or None when they are.

    A carried judgement must have been given the task this run's judges
    get: the judge prompt the source kept for the repeat is the one this
    run builds for it. That prompt holds the rubric with the sentence of
    each group it took, the phases the judges are told of, and the
    references at their versions, so a judgement of another rubric is
    never mixed into the mean.
    """
    kept = source / "artifacts" / str(index) / "judge-prompt.md"
    if not kept.is_file():
        return "the source kept no judge prompt of it, so nothing says what its judges were told"
    prompt, _ = judge_task(scn, sandbox, staged, kept.parent, index, [], [])
    there = kept.read_text(encoding="utf-8")
    if there == prompt:
        return None
    return (
        "its judges were given another task than this run's judges get, so a judgement it holds is of another rubric: "
        f"its judge prompt and this run's first differ at {first_difference(there, prompt)}"
    )


def resume_judges(
    args: argparse.Namespace, source: Path, ran: dict[str, Any], base: S.Scenario, taken: list[str], last: str, runtime: str
) -> int:
    """Resume a run whose phases all ran into its judges: run those `--judges` names, or those that did not answer.

    The run's judges are the source's. Each repeat runs the judges named,
    or, with no `--judges`, those whose judgement in the source did not
    answer, on the source's archive, and carries the source's other
    judgements, marked carried. A judgement is carried only when the source
    judged the same archive, by the SHA-256 it recorded, with the task this
    run's judges get; a repeat that fails either is refused with its reason.
    A source with nothing left to run makes no run folder. The judges it
    runs judge at the source's effort, unless `--effort` names one. The
    run's spend cap is the budgets of the judges it runs, unless
    `--max-spend-usd` names one.
    """
    given = [flag for dest, flag in NOT_FOR_RESUMED_JUDGES.items() if getattr(args, dest) not in (None, False)]
    if given:
        print(
            f"{last} is the source run's last phase, so resume runs its judges and no phase: {', '.join(given)} is not "
            "for it; --judges names the judges to run again",
            file=sys.stderr,
        )
        return 2
    scn = S.select(base, taken)
    if not scn.judges.agentic:
        print(
            f"{last} is the source run's last phase, so no phase is left to run, and scenario {scn.name}'s judges are "
            "one-shot: resume carries agentic judgements only",
            file=sys.stderr,
        )
        return 2
    try:
        named = P.parse(args.judges) if args.judges is not None else None
    except ValueError as exc:
        print(f"--judges: {exc}", file=sys.stderr)
        return 2
    if args.effort is None and ran.get("effort") in J.EFFORTS:
        # The judges it runs judge at the effort the carried ones did, unless --effort names another.
        args.effort = ran["effort"]
    results = read_record(source / "results.json")
    repeats = source_repeats(source, results)
    plans: dict[int, Carry] = {}
    for repeat in (r for r in repeats if not r.refused):
        plan = carry_plan(source, results, repeat.index, scn.judges.weights, named)
        if isinstance(plan, str):
            repeat.refused = plan
        else:
            plans[repeat.index] = plan

    def nothing_left() -> int | None:
        """Exit 2, when no repeat has a judge left to run, with why; None when one has."""
        if any(p.run for p in plans.values()):
            return None
        for repeat in (r for r in repeats if r.refused):
            print(f"repeat {repeat.index} is not resumed: {repeat.refused}", file=sys.stderr)
        why = (
            "every judge answered in it, so no judge is left to run; --judges names judges to run again"
            if plans
            else "it holds no judged output whose judgements can be carried"
        )
        print(f"{source}: {why}. No run folder was made and no judge started", file=sys.stderr)
        return 2

    if (code := nothing_left()) is not None:
        return code
    # What each repeat's judges are told: the phases that ran in it, and the sentence of each group whose every phase did.
    per_repeat = {r.index: S.as_ran(base, taken, r.ran) for r in repeats if not r.refused}
    sandbox = RT.new_sandbox()
    try:
        try:
            staged = RF.stage(scn.judges.references, ROOT, sandbox / "references", V.plugin_version(ROOT))
        except RF.StageError as exc:
            print(exc, file=sys.stderr)
            return 2
        for repeat in (r for r in repeats if not r.refused and plans[r.index].carried):
            if why := task_refusal(source, repeat.index, per_repeat[repeat.index], sandbox, staged):
                repeat.refused = why
                del plans[repeat.index]
        if (code := nothing_left()) is not None:
            return code
        for repeat in (r for r in repeats if r.refused):
            print(f"repeat {repeat.index} is not resumed: {repeat.refused}", file=sys.stderr)
        # The judges it runs, and no one else's budget: a carried judgement spends nothing here.
        cap = args.max_spend_usd
        if cap is None:
            cap = round(sum(S.judges_budget(scn, len(P.members(p.run))) for p in plans.values()), 6)
        flags = P.Provider(0)
        for plan in plans.values():
            flags |= plan.run
        run_id, run_dir = new_run_dir(runs_folder(args.out, scn.name, source), scn.name)
        each = "; ".join(
            f"repeat {i} runs {', '.join(P.name(p) for p in P.members(c.run)) or 'no judge'} and carries "
            f"{', '.join(j.provider for j in c.carried) or 'none'}"
            for i, c in sorted(plans.items())
        )
        print(f"resume of the judges of {ran.get('run_id') or source.name}: {each}; spend cap ${cap:g}")
        # A run that can spend holds this machine awake until it ends; a dry run does not.
        with PF.held_awake(not args.dry_run) as note:
            if note:
                print(note, file=sys.stderr)
            return judge_again(
                args, scn, per_repeat, source, ran, repeats, run_id, run_dir, sandbox, flags, cap, runtime, staged, plans
            )
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
