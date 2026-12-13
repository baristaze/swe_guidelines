"""checkers/src/arch_check/rules/delivery.py: layout, images, tooling, the client stack, exceptions, logs, ADRs, versions."""

import shutil

import pytest

pytest.importorskip("tomllib")

from arch_check_fixtures import ADR, check, check_json, rules_found, write_project

WORKSPACE = '[tool.arch-check]\npackage = "acme"\n\n[tool.uv.workspace]\nmembers = ["om", "infra", "services/*", "workers/*"]\n'
MEMBERS = ("om", "infra", "services/api", "workers/maintenance")
SVC = "services/api/src/acme/services/api"
WRK = "workers/maintenance/src/acme/workers/maintenance"


def workspace(**extra):
    """The base tree made a uv workspace in the guideline's shape: every member a distribution with tests."""
    files = {f"{m}/pyproject.toml": f'[project]\nname = "acme-{m.rpartition("/")[2]}"\n' for m in MEMBERS}
    files.update({f"{m}/tests/test_it.py": "" for m in MEMBERS})
    files["services/api/pyproject.toml"] += '\n[project.scripts]\nacme-api = "acme.services.api.main:main"\n'
    files["workers/maintenance/pyproject.toml"] += '\n[project.scripts]\nacme-maintenance = "x:main"\n'
    files.update({f"{SVC}/main.py": "", f"{SVC}/routers/__init__.py": "", f"{SVC}/types/__init__.py": ""})
    files[f"{WRK}/main.py"] = ""
    files.update(extra)
    return files


def found(tmp_path, rule, files, pyproject=WORKSPACE):
    write_project(tmp_path, files, pyproject=pyproject)
    code, report = check_json(tmp_path, "--rule", rule)
    return code, rules_found(report)


def said(tmp_path, rule, files, pyproject=WORKSPACE):
    """(exit status, [(path, message)]) of a run of one rule."""
    write_project(tmp_path, files, pyproject=pyproject)
    code, report = check_json(tmp_path, "--rule", rule)
    return code, [(f["path"], f["message"]) for f in report["findings"]]


# --- DEL-07


def test_del_07_one_om_distribution_passes(tmp_path):
    assert found(tmp_path, "DEL-07", workspace()) == (0, [])


def test_del_07_a_second_om_distribution_or_code_under_deployment_fails(tmp_path):
    files = workspace(**{"om/orders/pyproject.toml": "", "deployment/tool/pyproject.toml": ""})
    code, where = found(tmp_path, "DEL-07", files)
    assert code == 1
    assert sorted(p for _, p, _ in where) == ["deployment/tool/pyproject.toml", "om/orders/pyproject.toml"]


def test_del_07_a_worker_under_services_fails(tmp_path):
    files = workspace(**{"services/sweeper/src/acme/workers/sweeper/__init__.py": ""})
    code, where = found(tmp_path, "DEL-07", files)
    assert (code, [p for _, p, _ in where]) == (1, ["services/sweeper/src/acme/workers/sweeper/__init__.py"])


# --- DEL-08


def test_del_08_the_src_layout_with_tests_passes(tmp_path):
    assert found(tmp_path, "DEL-08", workspace()) == (0, [])


def test_del_08_a_member_without_tests_fails(tmp_path):
    files = workspace()
    write_project(tmp_path, files, pyproject=WORKSPACE)
    shutil.rmtree(tmp_path / "infra/tests")
    code, report = check_json(tmp_path, "--rule", "DEL-08")
    assert (code, rules_found(report)) == (1, [("DEL-08", "infra/pyproject.toml", 1)])


def test_del_08_a_second_root_package_a_test_in_src_and_a_path_edit_fail(tmp_path):
    files = workspace(
        **{
            "infra/src/other/__init__.py": "",
            "om/src/acme/om/test_rules.py": "",
            "om/tests/conftest.py": "import sys\nsys.path.insert(0, 'src')\n",
        }
    )
    code, where = found(tmp_path, "DEL-08", files)
    assert code == 1
    assert sorted(p for _, p, _ in where) == ["infra/pyproject.toml", "om/src/acme/om/test_rules.py", "om/tests/conftest.py"]


def test_del_08_a_stdlib_root_package_fails(tmp_path):
    write_project(tmp_path, {"om/src/json/om/__init__.py": ""})
    code, out, _ = check(tmp_path, "--package", "json", "--rule", "DEL-08")
    assert code == 1
    assert "shadows a standard-library module" in out


NO_WORKSPACE = '[tool.arch-check]\npackage = "acme"\n'


def test_del_08_without_a_workspace_a_typescript_app_is_no_distribution(tmp_path):
    files = {"apps/portal/package.json": "{}", "apps/portal/src/main.tsx": ""}
    assert found(tmp_path, "DEL-08", files, NO_WORKSPACE) == (0, [])


def test_del_08_without_a_workspace_a_python_app_without_tests_fails(tmp_path):
    files = {"apps/cli/pyproject.toml": '[project]\nname = "acme-cli"\n', "apps/cli/src/acme/apps/cli/__init__.py": ""}
    assert found(tmp_path, "DEL-08", files, NO_WORKSPACE) == (1, [("DEL-08", "apps/cli/pyproject.toml", 1)])


# --- DEL-09


def test_del_09_services_and_workers_in_one_shape_pass(tmp_path):
    assert found(tmp_path, "DEL-09", workspace()) == (0, [])


def test_del_09_a_worker_with_routers_and_a_service_with_no_script_fail(tmp_path):
    files = workspace(**{f"{WRK}/routers/__init__.py": "", "services/api/pyproject.toml": '[project]\nname = "a"\n'})
    code, where = found(tmp_path, "DEL-09", files)
    assert code == 1
    assert sorted(p for _, p, _ in where) == ["services/api/pyproject.toml", f"{WRK}/routers"]


def test_del_09_an_unparseable_pyproject_is_not_a_missing_one(tmp_path):
    code, what = said(tmp_path, "DEL-09", workspace(**{"services/api/pyproject.toml": "[project\n"}))
    assert code == 1
    assert what == [
        (
            "services/api/pyproject.toml",
            "services/api/pyproject.toml does not parse (Expected ']' at the end of a table declaration); "
            "arch-check cannot read what it declares",
        )
    ]


def test_del_11_an_unparseable_member_pyproject_is_reported(tmp_path):
    code, what = said(tmp_path, "DEL-11", workspace(**{"infra/pyproject.toml": "[tool.ruff\nline-length = 1\n"}))
    assert (code, [p for p, _ in what]) == (1, ["infra/pyproject.toml"])
    assert "does not parse" in what[0][1]


# --- DEL-10

GOOD_IMAGE = """FROM python:3.14-slim AS build
RUN uv sync --frozen --no-dev \\
    --package acme-api
FROM python:3.14-slim
USER acme
HEALTHCHECK CMD curl -f http://localhost:8000/healthz
ENTRYPOINT ["/entrypoint.sh"]
"""


def test_del_10_a_central_two_stage_non_root_image_passes(tmp_path):
    portal = (
        "FROM node:24 AS build\nRUN pnpm install --frozen-lockfile\n"
        "FROM nginxinc/nginx-unprivileged:1.30\nHEALTHCHECK CMD wget -q -O- http://localhost:8080/\n"
    )
    files = {"deployment/docker/api.Dockerfile": GOOD_IMAGE, "deployment/docker/portal.Dockerfile": portal}
    assert found(tmp_path, "DEL-10", files) == (0, [])


def test_del_10_a_latin_1_comment_does_not_empty_the_file(tmp_path):
    write_project(tmp_path, {"deployment/docker/api.Dockerfile": GOOD_IMAGE})
    path = tmp_path / "deployment/docker/api.Dockerfile"
    path.write_bytes(b"# caf\xe9\n" + path.read_bytes())
    code, _ = check_json(tmp_path, "--rule", "DEL-10")
    assert code == 0


def test_del_10_a_tab_a_blank_continuation_and_a_documented_dockerfile_pass(tmp_path):
    image = GOOD_IMAGE.replace("FROM python:3.14-slim AS build", "FROM\tpython:3.14-slim AS build", 1).replace(
        "--no-dev \\\n", "--no-dev \\\n\n", 1
    )
    assert image.count("\t") == 1 and "\\\n\n" in image
    files = {"deployment/docker/api.Dockerfile": image, "docs/Dockerfile.md": "# Not an image\n\nFROM nowhere\n"}
    assert found(tmp_path, "DEL-10", files) == (0, [])


@pytest.mark.parametrize(
    "run",
    [
        "RUN npm install",
        "RUN yarn install",
        "RUN pip install -r requirements.txt",
        "RUN pip install fastapi",
        "RUN uv pip install httpx",
    ],
)
def test_del_10_an_install_that_reads_no_lock_fails(tmp_path, run):
    image = GOOD_IMAGE.replace("FROM python:3.14-slim\nUSER", f"FROM python:3.14-slim\n{run}\nUSER", 1)
    code, where = found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image})
    assert (code, [line for _, _, line in where]) == (1, [5])


@pytest.mark.parametrize(
    "run",
    [
        "RUN npm ci",
        "RUN npm install -g @anthropic-ai/claude-code@2.1.276",
        "RUN yarn install --immutable",
        "RUN pip install --require-hashes -r requirements.txt",
        "RUN pip install uv==0.12.17",
    ],
)
def test_del_10_a_locked_or_pinned_install_passes(tmp_path, run):
    image = GOOD_IMAGE.replace("FROM python:3.14-slim\nUSER", f"FROM python:3.14-slim\n{run}\nUSER", 1)
    assert found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image}) == (0, [])


def test_del_10_a_build_folder_of_the_projects_own_is_walked(tmp_path):
    # `build/` beside a manifest is output and skipped; a `build/` anywhere
    # else is the project's own folder, and its Dockerfile is read.
    image = GOOD_IMAGE.replace("USER acme", "USER root", 1)
    files = {
        "deployment/docker/build/api.Dockerfile": image,
        "apps/portal/package.json": "{}",
        "apps/portal/build/Dockerfile": image,
    }
    code, where = found(tmp_path, "DEL-10", files)
    assert code == 1
    assert {p for _, p, _ in where} == {"deployment/docker/build/api.Dockerfile"}


def test_del_10_an_unlocked_install_inside_a_heredoc_fails(tmp_path):
    image = GOOD_IMAGE.replace(
        "RUN uv sync --frozen --no-dev \\\n    --package acme-api", "RUN <<EOF\nuv sync --no-dev --package acme-api\nEOF", 1
    )
    assert "<<EOF" in image
    code, where = found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image})
    assert (code, [p for _, p, _ in where]) == (1, ["deployment/docker/api.Dockerfile"])


def test_del_10_a_shift_or_a_here_string_is_not_a_heredoc(tmp_path):
    shift = GOOD_IMAGE.replace(
        "FROM python:3.14-slim\nUSER acme", 'FROM python:3.14-slim\nENV LIMIT=$((1<<20))\nRUN cat <<< "hi"\nUSER acme', 1
    )
    assert "1<<20" in shift
    assert found(tmp_path / "clean", "DEL-10", {"deployment/docker/api.Dockerfile": shift}) == (0, [])
    # the shift hides nothing that comes after it: a root final stage still fails
    rooted = shift.replace("USER acme\n", "")
    code, where = found(tmp_path / "rooted", "DEL-10", {"deployment/docker/api.Dockerfile": rooted})
    assert code == 1 and where


def test_del_10_a_dockerfile_in_a_service_folder_fails(tmp_path):
    code, where = found(tmp_path, "DEL-10", {"services/api/Dockerfile": GOOD_IMAGE})
    assert (code, where) == (1, [("DEL-10", "services/api/Dockerfile", 1)])


def test_del_10_one_stage_root_no_healthcheck_and_an_unlocked_install_fail(tmp_path):
    image = "FROM python:3.14-slim\nRUN uv sync --no-dev\n"
    code, where = found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image})
    assert code == 1
    assert sorted(line for _, _, line in where) == [1, 1, 1, 2]


def test_del_10_an_unprivileged_base_is_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-10]\nunprivileged_bases = ["acme/base"]\n'
    image = "FROM python:3.14 AS b\nFROM acme/base:1.2\nHEALTHCHECK CMD true\n"
    assert found(tmp_path, "DEL-10", {"deployment/docker/x.Dockerfile": image}, pyproject) == (0, [])


def test_del_10_a_lockfile_flag_an_env_of_another_stage_and_an_early_healthcheck_fail(tmp_path):
    image = (
        "FROM python:3.14-slim AS build\nENV UV_FROZEN=1\nHEALTHCHECK CMD true\nRUN uv sync --no-dev\n"
        "FROM python:3.14-slim AS deps\nRUN pnpm install --frozen-lockfile && uv sync --no-dev\n"
        "FROM python:3.14-slim\nUSER acme\n"
    )
    code, where = found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image})
    assert code == 1
    assert sorted(line for _, _, line in where) == [1, 6]


def test_del_10_a_symlink_to_the_docker_folder_is_not_entered(tmp_path):
    write_project(tmp_path, {"deployment/docker/api.Dockerfile": GOOD_IMAGE}, pyproject=WORKSPACE)
    (tmp_path / "services" / "api" / "images").symlink_to(tmp_path / "deployment" / "docker")
    (tmp_path / "docs" / "loop").symlink_to(tmp_path)
    code, report = check_json(tmp_path, "--rule", "DEL-10,DEL-23")
    assert (code, rules_found(report)) == (0, [])


def test_del_10_a_user_inherited_from_an_earlier_stage_and_a_frozen_env_pass(tmp_path):
    image = (
        "FROM python:3.14-slim AS base\nUSER acme\n"
        "FROM base AS build\nENV UV_FROZEN=1\nRUN uv sync --no-dev\n"
        "FROM base AS runtime\nHEALTHCHECK CMD curl -f http://localhost:8000/healthz\n"
    )
    files = {"deployment/docker/api.Dockerfile": image, "services/api/Dockerfile.dockerignore": ".venv\n"}
    assert found(tmp_path, "DEL-10", files) == (0, [])


def test_del_10_an_inherited_root_user_and_an_env_set_to_zero_fail(tmp_path):
    image = (
        "FROM python:3.14-slim AS base\nUSER root\n"
        "FROM base AS build\nENV UV_FROZEN=0\nRUN uv sync --no-dev\n"
        "FROM base\nHEALTHCHECK CMD true\n"
    )
    code, where = found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image})
    assert (code, sorted(line for _, _, line in where)) == (1, [2, 5])


# --- DEL-11


def test_del_11_tooling_at_the_root_passes(tmp_path):
    files = workspace(**{"ruff.toml": "", "Makefile": "check: lint test\n\ttrue\n"})
    assert found(tmp_path, "DEL-11", files) == (0, [])


def test_del_11_a_root_member_and_an_included_makefile_pass(tmp_path):
    files = workspace(**{"ruff.toml": "", "Makefile": "include mk/gates.mk\n", "mk/gates.mk": "check: lint test\n\ttrue\n"})
    root_member = WORKSPACE.replace('members = ["om"', 'members = [".", "om"')
    assert found(tmp_path, "DEL-11", files, pyproject=root_member) == (0, [])


def test_del_11_member_lint_config_and_no_check_target_fail(tmp_path):
    files = workspace(
        **{
            "om/pyproject.toml": '[project]\nname = "acme-om"\n\n[tool.ruff]\nline-length = 100\n',
            "infra/ruff.toml": "",
            "Makefile": "test:\n\ttrue\n",
            "apps/portal/package.json": "{}",
        }
    )
    code, where = found(tmp_path, "DEL-11", files)
    assert code == 1
    assert sorted(p for _, p, _ in where) == [
        "Makefile",
        "infra/ruff.toml",
        "om/pyproject.toml",
        "package.json",
        "pnpm-workspace.yaml",
    ]


def test_del_11_the_type_checks_config_lives_at_the_root(tmp_path):
    files = workspace(**{"ty.toml": "", "Makefile": "check:\n\ttrue\n"})
    assert found(tmp_path, "DEL-11", files) == (0, [])
    files["om/pyproject.toml"] += '\n[tool.ty.rules]\nall = "warn"\n'
    files["infra/ty.toml"] = ""
    shutil.rmtree(tmp_path)
    code, where = found(tmp_path, "DEL-11", files)
    assert (code, sorted(p for _, p, _ in where)) == (1, ["infra/ty.toml", "om/pyproject.toml"])


def test_del_11_a_recorded_workspace_substitution_is_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-11]\ntypescript_workspace = "npm"\n'
    files = workspace(**{"Makefile": "check:\n\ttrue\n", "apps/portal/package.json": "{}", "package.json": "{}"})
    assert found(tmp_path, "DEL-11", files, pyproject) == (0, [])
    del files["package.json"]
    shutil.rmtree(tmp_path)
    assert found(tmp_path, "DEL-11", files, pyproject) == (1, [("DEL-11", "package.json", 1)])


# --- DEL-12 and DEL-13

PORTAL = '{"dependencies": {"react": "^19", "@tanstack/react-query": "^5", "zustand": "^5"}, "devDependencies": {"vite": "^8"}}'


def test_del_12_and_13_react_on_vite_with_query_and_zustand_pass(tmp_path):
    files = {"apps/portal/package.json": PORTAL, "apps/cli/pyproject.toml": ""}
    assert found(tmp_path, "DEL-12", files) == (0, [])
    assert found(tmp_path, "DEL-13", files) == (0, [])


def test_del_12_a_second_framework_and_a_cli_in_typescript_fail(tmp_path):
    files = {"apps/portal/package.json": '{"dependencies": {"react": "1", "next": "15"}}', "apps/cli/package.json": "{}"}
    code, what = said(tmp_path, "DEL-12", files)
    assert code == 1
    assert sorted(what) == [
        ("apps/cli", "apps/cli is not a Python distribution; the CLI is Python"),
        ("apps/portal/package.json", "depends on next; a browser app is react on vite and nothing else"),
        ("apps/portal/package.json", "no vite dependency; a browser app is react on vite"),
    ]


BROKEN = '{\n  "dependencies": {"react": "1", "next": "15", "redux": "5",}\n}\n'


@pytest.mark.parametrize("rule", ["DEL-12", "DEL-13"])
def test_del_12_and_13_an_unparseable_manifest_is_reported_not_read_as_empty(tmp_path, rule):
    code, what = said(tmp_path, rule, {"apps/portal/package.json": BROKEN, "package.json": '{"devDependencies": {"vite": "8"}}'})
    assert code == 1
    [(path, message)] = what
    assert path == "apps/portal/package.json"
    assert message.startswith("apps/portal/package.json does not parse (")
    assert message.endswith("); arch-check cannot read what it declares")


def test_del_13_a_third_state_library_fails(tmp_path):
    files = {"apps/portal/package.json": '{"dependencies": {"react": "1", "@reduxjs/toolkit": "2"}}'}
    assert found(tmp_path, "DEL-13", files) == (1, [("DEL-13", "apps/portal/package.json", 1)])


def test_del_12_vite_declared_at_the_workspace_root_passes(tmp_path):
    files = {
        "apps/portal/package.json": '{"dependencies": {"react": "^19"}}',
        "package.json": '{"devDependencies": {"vite": "^8"}}',
    }
    assert found(tmp_path, "DEL-12", files) == (0, [])


def test_del_12_a_recorded_view_library_substitution_is_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-12]\nframework = "preact"\n'
    files = {"apps/portal/package.json": '{"dependencies": {"preact": "^10"}, "devDependencies": {"vite": "^8"}}'}
    assert found(tmp_path, "DEL-12", files, pyproject) == (0, [])
    files = {"apps/portal/package.json": '{"dependencies": {"preact": "^10", "vue": "3"}, "devDependencies": {"vite": "^8"}}'}
    assert found(tmp_path, "DEL-12", files, pyproject) == (1, [("DEL-12", "apps/portal/package.json", 1)])


def test_del_13_a_recorded_state_substitution_is_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-13]\nserver_state = "swr"\n'
    files = {"apps/portal/package.json": '{"dependencies": {"react": "1", "swr": "2", "zustand": "5"}}'}
    assert found(tmp_path, "DEL-13", files, pyproject) == (0, [])
    files = {"apps/portal/package.json": '{"dependencies": {"react": "1", "swr": "2", "redux": "5"}}'}
    assert found(tmp_path, "DEL-13", files, pyproject) == (1, [("DEL-13", "apps/portal/package.json", 1)])


# --- DEL-18

OM_EXC = "om/src/acme/om/exceptions.py"
OM_EXC_SOURCE = "class OmException(Exception):\n    http_status = 500\n    code = 'x'\n\nclass NotFound(OmException):\n    pass\n"


def test_del_18_exceptions_rooted_at_om_or_infra_pass(tmp_path):
    files = {
        OM_EXC: OM_EXC_SOURCE,
        "om/src/acme/om/orders/impl.py": (
            "from ..exceptions import NotFound\n\nclass OrderMissing(NotFound):\n    pass\n\nclass _Retry(Exception):\n    pass\n"
        ),
    }
    assert found(tmp_path, "DEL-18", files) == (0, [])


def test_del_18_a_bare_exception_and_a_web_import_in_the_om_fail(tmp_path):
    files = {
        OM_EXC: OM_EXC_SOURCE,
        "om/src/acme/om/orders/impl.py": "from fastapi import HTTPException\n\nclass Oops(ValueError):\n    pass\n",
    }
    code, where = found(tmp_path, "DEL-18", files)
    assert code == 1
    assert [line for _, _, line in where] == [1, 3]


# --- DEL-19


def test_del_19_module_loggers_and_boot_configuration_pass(tmp_path):
    files = {
        "om/src/acme/om/orders/impl.py": "import logging\n\nlog = logging.getLogger(__name__)\n",
        "infra/src/acme/infra/observability.py": "import logging\n\nroot = logging.getLogger()\nroot.setLevel('INFO')\n",
    }
    assert found(tmp_path, "DEL-19", files) == (0, [])


def test_del_19_a_named_logger_a_level_set_and_a_second_library_fail(tmp_path):
    source = "import logging\nimport structlog\n\nlog = logging.getLogger('orders')\nlog.setLevel(10)\n"
    code, where = found(tmp_path, "DEL-19", {"om/src/acme/om/orders/impl.py": source})
    assert code == 1
    assert [line for _, _, line in where] == [2, 4, 5]


def test_del_19_the_container_configures_and_other_objects_set_levels(tmp_path):
    files = {
        f"{SVC}/container.py": "import logging\n\nlogging.getLogger().setLevel('INFO')\n",
        "om/src/acme/om/orders/impl.py": "def f(meter):\n    meter.setLevel(3)\n",
    }
    assert found(tmp_path, "DEL-19", files) == (0, [])


def test_del_19_a_handler_set_up_outside_boot_fails(tmp_path):
    source = "import logging\n\nh = logging.StreamHandler()\nh.setFormatter(None)\nlogging.root.addHandler(h)\n"
    code, where = found(tmp_path, "DEL-19", {"om/src/acme/om/orders/impl.py": source})
    assert (code, [line for _, _, line in where]) == (1, [4, 5])


def test_del_19_a_recorded_logging_substitution_is_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-19]\nlibrary = "structlog"\n'
    source = "import structlog\nimport loguru\n"
    code, where = found(tmp_path, "DEL-19", {"om/src/acme/om/orders/impl.py": source}, pyproject)
    assert (code, [line for _, _, line in where]) == (1, [2])


# --- DEL-20


def test_del_20_direct_telemetry_passes(tmp_path):
    files = {"infra/src/acme/infra/observability.py": "from prometheus_client import Counter\nfrom opentelemetry import trace\n"}
    assert found(tmp_path, "DEL-20", files) == (0, [])


def test_del_20_a_wrapper_or_a_second_metrics_system_fails(tmp_path):
    files = {"infra/src/acme/infra/observability.py": "import statsd\n\nclass MetricsInterface:\n    pass\n"}
    code, where = found(tmp_path, "DEL-20", files)
    assert (code, [line for _, _, line in where]) == (1, [1, 3])


def test_del_20_a_recorded_metrics_substitution_is_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-20]\nmetrics = "datadog"\n'
    source = "from datadog import statsd\nimport statsd as other\n"
    code, where = found(tmp_path, "DEL-20", {"infra/src/acme/infra/observability.py": source}, pyproject)
    assert (code, [line for _, _, line in where]) == (1, [2])


# --- DEL-22


def test_del_22_openfeature_and_a_vendor_sdk_under_infra_flags_pass(tmp_path):
    files = {
        "infra/src/acme/infra/flags/openfeature.py": "from openfeature import api\n",
        "infra/src/acme/infra/flags/launchdarkly.py": "from ld_openfeature import LaunchDarklyProvider\nimport ldclient\n",
        "infra/src/acme/infra/impl/configured.py": "from acme.infra.flags.launchdarkly import launchdarkly_flags\n",
        "om/src/acme/om/media/impl/manager.py": "from acme.infra.flags import Flag, FlagsInterface\n",
    }
    assert found(tmp_path, "DEL-22", files) == (0, [])


def test_del_22_a_vendor_flag_import_outside_infra_flags_fails(tmp_path):
    files = {
        "om/src/acme/om/media/impl/manager.py": "import ldclient\nfrom acme.infra.flags import Flag\n",
        "services/api/src/acme/services/api/routers/flags.py": "from openfeature.api import get_client\n",
        "infra/src/acme/infra/cache/memory.py": "from UnleashClient import UnleashClient\n",
    }
    code, where = found(tmp_path, "DEL-22", files)
    assert code == 1
    assert sorted((path, line) for _, path, line in where) == [
        ("infra/src/acme/infra/cache/memory.py", 1),
        ("om/src/acme/om/media/impl/manager.py", 1),
        ("services/api/src/acme/services/api/routers/flags.py", 1),
    ]


def test_del_22_the_vendors_are_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-22]\nvendors = ["inhouse_flags"]\n'
    source = "import inhouse_flags\nimport ldclient\n"
    code, where = found(tmp_path, "DEL-22", {"om/src/acme/om/orders/impl.py": source}, pyproject)
    assert (code, [line for _, _, line in where]) == (1, [1])


# --- DEL-23

GOOD_ADR = "# 1. One root package\n\nDate: 2026-09-16\n\n## Context\n\nx\n\n## Decision\n\ny\n\n## Consequences\n\nz\n"


def test_del_23_dated_adrs_and_resolving_citations_pass(tmp_path):
    files = {ADR: GOOD_ADR, "om/src/acme/om/orders/impl.py": "# The root package is ADR 0001.\n"}
    assert found(tmp_path, "DEL-23", files) == (0, [])


def test_del_23_a_missing_section_and_a_dangling_citation_fail(tmp_path):
    files = {ADR: "# 1. One root package\n\n## Context\n\nx\n", "Makefile": "x:\n\ttrue  # see ADR-0042\n"}
    code, where = found(tmp_path, "DEL-23", files)
    assert code == 1
    assert sorted((p, line) for _, p, line in where) == [("Makefile", 2), (ADR, 1), (ADR, 1)]


def test_del_23_headings_that_start_with_the_section_names_pass(tmp_path):
    adr = (
        "# 1. One root package\n\nDate: 2026-09-16\n\n## Context and Problem Statement\n\nx\n\n"
        "## Decision Drivers\n\n## 2. Decision Outcome\n\ny\n\n## Consequences\n\nz\n"
    )
    assert found(tmp_path, "DEL-23", {ADR: adr}) == (0, [])


def test_del_23_sections_out_of_order_fail(tmp_path):
    adr = "# 1. One root package\n\nDate: 2026-09-16\n\n## Decision\n\n## Consequences\n\n## Context\n"
    assert found(tmp_path, "DEL-23", {ADR: adr}) == (1, [("DEL-23", ADR, 1)])


# --- DEL-26


def test_del_26_stable_versions_that_agree_pass(tmp_path):
    files = {
        ".python-version": "3.11\n",
        ".nvmrc": "24.21.0\n",
        "deployment/docker/api.Dockerfile": "FROM python:3.11.2-slim AS b\nFROM python:3.11-slim\n",
        "deployment/docker/portal.Dockerfile": (
            "FROM node:24.21.0-alpine AS b\nFROM nginxinc/nginx-unprivileged:1.30-alpine-slim\n"
        ),
        ".github/workflows/ci.yml": "      - uses: actions/setup-python@v6\n        with:\n          python-version: '3.11'\n",
    }
    assert found(tmp_path, "DEL-26", files) == (0, [])


def test_del_26_a_pre_release_and_a_disagreement_fail(tmp_path):
    files = {
        ".python-version": "3.11\n",
        "deployment/docker/api.Dockerfile": "FROM python:3.15.0rc1-slim AS b\nFROM python:3.10-slim\n",
        ".github/workflows/ci.yml": "          node-version: 25.0.0-beta.1\n",
    }
    code, where = found(tmp_path, "DEL-26", files)
    assert code == 1
    assert sorted((p, line) for _, p, line in where) == [
        (".github/workflows/ci.yml", 1),
        ("deployment/docker/api.Dockerfile", 1),
        ("deployment/docker/api.Dockerfile", 1),
        ("deployment/docker/api.Dockerfile", 2),
    ]


# --- DEL-29

INFRA_EXC = "infra/src/acme/infra/exceptions.py"
INFRA = (
    "class InfraException(Exception):\n    http_status: int = 500\n    code: str = 'infra_error'\n\n"
    "class CacheDown(InfraException):\n    pass\n"
)


def test_del_29_the_infra_root_translated_by_fields_passes(tmp_path):
    files = {INFRA_EXC: INFRA, f"{SVC}/gateway/errors.py": "def h(e):\n    return e.http_status\n"}
    assert found(tmp_path, "DEL-29", files) == (0, [])


def test_del_29_a_boundary_catching_the_root_by_name_passes(tmp_path):
    loop = (
        "from acme.infra.exceptions import InfraException\n\n"
        "try:\n    pass\nexcept (Exception, InfraException) as e:\n    print(e.code)\n"
    )
    files = {INFRA_EXC: INFRA, "workers/notifier/src/acme/workers/notifier/loop.py": loop}
    assert found(tmp_path, "DEL-29", files) == (0, [])


def test_del_29_a_root_without_a_code_and_a_catch_by_name_fail(tmp_path):
    files = {
        INFRA_EXC: "class InfraException(Exception):\n    http_status = 500\n\nclass CacheDown(InfraException):\n    pass\n",
        "om/src/acme/om/orders/impl.py": (
            "from acme.infra.exceptions import CacheDown\n\ntry:\n    pass\nexcept CacheDown:\n    pass\n"
        ),
    }
    code, where = found(tmp_path, "DEL-29", files)
    assert code == 1
    assert sorted(p for _, p, _ in where) == [INFRA_EXC, "om/src/acme/om/orders/impl.py"]


# --- DEL-35


def test_del_35_bounded_labels_pass(tmp_path):
    source = "from prometheus_client import Counter\n\nC = Counter('n', 'd', ['route', 'status'])\n"
    assert found(tmp_path, "DEL-35", {"infra/src/acme/infra/observability.py": source}) == (0, [])


def test_del_35_an_id_label_fails(tmp_path):
    source = "import prometheus_client\n\nC = prometheus_client.Counter('n', 'd', labelnames=('org_id', 'outcome'))\n"
    code, where = found(tmp_path, "DEL-35", {"infra/src/acme/infra/observability.py": source})
    assert (code, where) == (1, [("DEL-35", "infra/src/acme/infra/observability.py", 3)])


def test_del_35_an_email_label_is_not_an_id(tmp_path):
    source = "from prometheus_client import Counter\n\nC = Counter('n', 'd', ['email', 'outcome'])\n"
    assert found(tmp_path, "DEL-35", {"infra/src/acme/infra/observability.py": source}) == (0, [])


# --- review fixes


def test_del_11_a_double_colon_check_target_passes(tmp_path):
    files = workspace(**{"Makefile": "check:: lint\n\ttrue\nX ::= 1\n"})
    assert found(tmp_path, "DEL-11", files) == (0, [])
    files["Makefile"] = "X ::= 1\ncheck := 2\n"
    assert found(tmp_path, "DEL-11", files) == (1, [("DEL-11", "Makefile", 1)])


def test_del_12_a_package_json_saved_with_a_bom_is_read(tmp_path):
    files = {"apps/portal/package.json": "﻿" + PORTAL}
    assert found(tmp_path, "DEL-12", files) == (0, [])
    files = {"apps/portal/package.json": "﻿" + PORTAL.replace('"zustand": "^5"', '"zustand": "^5", "vue": "3"')}
    assert found(tmp_path, "DEL-12", files) == (1, [("DEL-12", "apps/portal/package.json", 1)])


@pytest.mark.parametrize("tag", ["7a91c0d", "0123a45", "3.11-slim"])
def test_del_26_a_commit_id_tag_is_no_pre_release(tmp_path, tag):
    files = {".python-version": "3.11\n", "deployment/docker/api.Dockerfile": f"FROM python:3.11 AS b\nFROM acme/base:{tag}\n"}
    assert found(tmp_path, "DEL-26", files) == (0, [])


@pytest.mark.parametrize("tag", ["3.15.0a1", "3.15.0b2-slim", "1.2.0-rc.1"])
def test_del_26_a_pre_release_tag_still_fails(tmp_path, tag):
    files = {".python-version": "3.11\n", "deployment/docker/api.Dockerfile": f"FROM python:3.11 AS b\nFROM acme/base:{tag}\n"}
    assert found(tmp_path, "DEL-26", files) == (1, [("DEL-26", "deployment/docker/api.Dockerfile", 2)])


# --- a file saved with a byte order mark

BOM = "﻿"


def test_del_08_a_conftest_saved_with_a_bom_is_read(tmp_path):
    files = workspace(**{"om/tests/conftest.py": BOM + "import sys\n\nsys.path.insert(0, 'src')\n"})
    assert found(tmp_path, "DEL-08", files) == (1, [("DEL-08", "om/tests/conftest.py", 3)])


def test_del_10_a_dockerfile_saved_with_a_bom_is_read(tmp_path):
    assert found(tmp_path / "good", "DEL-10", {"deployment/docker/api.Dockerfile": BOM + GOOD_IMAGE}) == (0, [])
    rooted = BOM + GOOD_IMAGE.replace("USER acme", "USER root", 1)
    assert found(tmp_path / "bad", "DEL-10", {"deployment/docker/api.Dockerfile": rooted}) == (
        1,
        [("DEL-10", "deployment/docker/api.Dockerfile", 5)],
    )


def test_del_11_a_makefile_saved_with_a_bom_is_read(tmp_path):
    files = workspace(**{"ruff.toml": "", "Makefile": BOM + "check: lint test\n\ttrue\n"})
    assert found(tmp_path, "DEL-11", files) == (0, [])


def test_del_26_a_dockerfile_saved_with_a_bom_is_read(tmp_path):
    image = BOM + "FROM acme/base:1.2.0-rc.1 AS b\nFROM python:3.11\n"
    files = {".python-version": "3.11\n", "deployment/docker/api.Dockerfile": image}
    assert found(tmp_path, "DEL-26", files) == (1, [("DEL-26", "deployment/docker/api.Dockerfile", 1)])


@pytest.mark.parametrize(
    "run",
    [
        "RUN <<EOF\npip install uv==0.12.17\nnpm ci\nEOF",
        "RUN pip install --target /opt/tools uv==0.12.17",
        "RUN pip install --prefix=/opt uv==0.12.17",
        "RUN pip install --index-url https://pypi.example/simple uv==0.12.17",
        "RUN uv pip install -i https://pypi.example/simple uv==0.12.17",
        "RUN npm install -g --prefix /usr/local @anthropic-ai/claude-code@2.1.276",
    ],
)
def test_del_10_a_heredoc_of_pinned_installs_or_a_flag_value_passes(tmp_path, run):
    image = GOOD_IMAGE.replace("FROM python:3.14-slim\nUSER", f"FROM python:3.14-slim\n{run}\nUSER", 1)
    assert found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image}) == (0, [])


@pytest.mark.parametrize(
    "run",
    [
        "RUN npm install -g @anthropic-ai/claude-code@latest",
        "RUN npm install -g tool@^1.2.0",
        "RUN pip install --target /opt/tools fastapi",
    ],
)
def test_del_10_a_tag_or_a_range_is_no_pin(tmp_path, run):
    image = GOOD_IMAGE.replace("FROM python:3.14-slim\nUSER", f"FROM python:3.14-slim\n{run}\nUSER", 1)
    code, where = found(tmp_path, "DEL-10", {"deployment/docker/api.Dockerfile": image})
    assert (code, [line for _, _, line in where]) == (1, [5])


# --- DEL-52


def test_del_52_a_browser_app_with_no_flag_sdk_passes(tmp_path):
    files = {"apps/portal/package.json": PORTAL, "apps/console/package.json": PORTAL}
    assert found(tmp_path, "DEL-52", files) == (0, [])


def test_del_52_a_browser_app_on_a_flag_sdk_fails(tmp_path):
    files = {
        "apps/portal/package.json": '{"dependencies": {"react": "1", "@openfeature/web-sdk": "1"}}',
        "apps/console/package.json": '{"devDependencies": {"launchdarkly-js-client-sdk": "3"}}',
    }
    code, what = said(tmp_path, "DEL-52", files)
    assert code == 1
    assert sorted(what) == [
        ("apps/console/package.json", "depends on launchdarkly-js-client-sdk; a browser app reads its flags from its own API"),
        ("apps/portal/package.json", "depends on @openfeature/web-sdk; a browser app reads its flags from its own API"),
    ]


def test_del_52_the_vendors_are_an_option(tmp_path):
    pyproject = WORKSPACE + '\n[tool.arch-check.options.DEL-52]\nvendors = ["@inhouse/"]\n'
    files = {"apps/portal/package.json": '{"dependencies": {"@inhouse/flags": "1", "flagsmith": "1"}}'}
    assert found(tmp_path, "DEL-52", files, pyproject) == (1, [("DEL-52", "apps/portal/package.json", 1)])
