"""The administrator's two scripts, dry-run and refused.

No cloud is needed: a dry run prints every command instead of running it,
and a refusal happens before any command. HOME is a temporary directory so a
dry run that wrote a profile or an env file by mistake would be caught.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CREATE = ROOT / "scripts" / "cloud_create.sh"
NUKE = ROOT / "scripts" / "cloud_nuke.sh"

INPUTS = {
    "OWNER_EMAIL": "owner@acme.example",
    "ALARM_EMAIL": "alarms@acme.example",
}
ENVIRONMENTS = json.loads((ROOT / "deployment" / "cloud" / "environments.json").read_text())
STAGING = ENVIRONMENTS["environments"]["staging"]
PRODUCTION = ENVIRONMENTS["environments"]["production"]

# environments.json and each environment root's WorkOS client ids, as the
# scaffold ships them: placeholders, which a deployment fills with its own
# names. A test of what a run does on them builds them into a tree of its own
# (`_shipped_tree`), since the repository's own files may already be filled.
SHIPPED: dict[str, Any] = {
    **ENVIRONMENTS,
    "domain": "acme.example",
    "github_repository": "acme-org/acme",
    "github_repository_id": "0",
    "github_repository_owner_id": "0",
    "error_tracker": {
        "url": "https://errors.acme.example",
        "org": "ORG_PLACEHOLDER",
        "project": "PROJECT_PLACEHOLDER",
    },
    "environments": {
        "staging": {
            **STAGING,
            "account_id": "111111111111",
            "api_domain_name": "api.staging.acme.example",
            "app_domain_name": "app.staging.acme.example",
            "site_domain_name": "staging.acme.example",
        },
        "production": {
            **PRODUCTION,
            "account_id": "222222222222",
            "api_domain_name": "api.acme.example",
            "app_domain_name": "app.acme.example",
            "site_domain_name": "acme.example",
        },
    },
}
SHIPPED_CLIENT_IDS = """variable "workos_client_id" {
  default = "client_PLACEHOLDER"
}

variable "workos_operators_client_id" {
  default = "client_OPERATORS_PLACEHOLDER"
}
"""


def _run(
    script: Path, *args: str, home: Path, **overrides: str | None
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.environ["PATH"], "HOME": str(home), **INPUTS}
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return subprocess.run(
        ["bash", str(script), *args], capture_output=True, text=True, env=env, cwd=ROOT
    )


def test_create_staging_dry_run_prints_every_step_and_writes_nothing(tmp_path: Path) -> None:
    result = _run(CREATE, "staging", "--dry-run", home=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    account = STAGING["account_id"]
    expect = (
        f"+ aws sts get-caller-identity --profile acme-staging-admin  (expect account {account})"
    )
    # Once before anything, once more right before the apply.
    assert out.count(expect) == 2
    assert "+ gh auth status" in out
    # Budgets is asked before the apply, so the root is never left half made.
    budgets = f"+ aws budgets describe-budgets --account-id {account}"
    apply = "+ terraform -chdir=deployment/terraform/bootstrap/staging apply -input=false"
    assert budgets in out
    assert apply in out
    assert out.index(budgets) < out.index(apply)
    assert "-var owner_email=owner@acme.example" in out
    assert "-var replicate_to_production=" in out
    assert "init -input=false -migrate-state -force-copy" in out
    assert f"-backend-config=bucket=acme-state-{account}" in out
    assert "-backend-config=key=bootstrap/terraform.tfstate" in out
    assert f"-backend-config=region={ENVIRONMENTS['region']}" in out
    assert f"cloudflare GET /zones?name={ENVIRONMENTS['domain']}" in out
    assert f"NS {STAGING['api_domain_name']} -> " in out
    assert f"NS {STAGING['app_domain_name']} -> " in out
    assert f"NS {STAGING['site_domain_name']} -> " not in out
    site_name = STAGING["site_domain_name"]
    assert f"CNAME {site_name} -> <the distribution's domain> (DNS only)" in out
    assert "aws acm wait certificate-validated" in out
    assert f"+ gh variable set SITE_DOMAIN_NAME --env staging --body {site_name}" in out
    assert "[profile acme-staging-investigate]" in out
    assert "role_arn = <investigate_role_arn>" in out
    assert "source_profile = acme-staging" in out
    assert "create-access-key" not in out
    assert "+ gh variable set AWS_ROLE_ARN --env staging --body <deploy_role_arn>" in out
    assert f"+ gh variable set TF_STATE_BUCKET --env staging --body acme-state-{account}" in out
    assert "+ gh variable set ALARM_EMAIL --env staging --body alarms@acme.example" in out
    assert "+ gh api -X PUT repos/{owner}/{repo}/environments/staging" in out
    assert "+ gh api -X POST repos/{owner}/{repo}/rulesets --input <the main ruleset>" in out
    assert "deployment_branch_policy[custom_branch_policies]=true" in out
    assert "environments/staging/deployment-branch-policies -f name=main -f type=branch" in out
    assert "+ gh variable set AWS_ROLE_ARN --env staging-build --body <build_role_arn>" in out
    assert "environments/staging-build/deployment-branch-policies -f name=main" in out
    assert f"--env staging --body acme-artifacts-{account}" in out
    assert "production-plan" not in out
    assert f"ACME_API_URL=https://{STAGING['api_domain_name']}" in out
    # The operator's token, empty until the grant; never a password, and
    # never the provisioner's write token, which has a file of its own.
    assert "ACME_OPERATOR_TOKEN=" in out and "ACME_PROVISIONER_TOKEN" not in out
    assert "PASSWORD" not in out
    assert "/.config/acme/ops/staging.provisioner.env, never in " in out
    assert "+ gh workflow run deploy-staging.yml --ref main" in out
    grant = "gh workflow run grant-operator.yml --ref main -f environment=staging"
    assert f"{grant} -f email=<operator> -f permission=read" in out
    assert "gh variable set SMOKE_EMAIL --env staging" in out
    assert "uv run acme-ops signals check --env staging" in out
    assert not (tmp_path / ".aws").exists()
    assert not (tmp_path / ".config").exists()
    assert not (ROOT / "deployment/terraform/bootstrap/staging/backend_override.tf").exists()


def test_create_drops_a_site_cname_left_by_a_destroyed_environment(tmp_path: Path) -> None:
    # CloudFront refuses a name whose CNAME points at another distribution,
    # even one the nuke deleted, so the run removes that leftover before the
    # deploy, and only while no distribution of the account serves the name.
    result = _run(CREATE, "staging", "--dry-run", home=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    step = out[out.index("== 3c.") : out.index("== 4.")]
    stale = step.index(
        f"type=CNAME&name={STAGING['site_domain_name']}  (a CNAME to CloudFront whose target no longer resolves goes)"
    )
    assert stale < step.index(f"CNAME {STAGING['site_domain_name']} -> <the distribution's domain>")
    assert out.index("== 3c.") < out.index("+ gh workflow run deploy-staging.yml --ref main")


def test_create_production_dry_run_sets_two_environments_and_waits_for_replication(
    tmp_path: Path,
) -> None:
    result = _run(CREATE, "production", "--dry-run", home=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert f"(expect account {PRODUCTION['account_id']})" in out
    assert "+ terraform -chdir=deployment/terraform/bootstrap/prod apply -input=false" in out
    assert "replicate_to_production" not in out
    assert "+ gh variable set AWS_ROLE_ARN --env production-plan --body <plan_role_arn>" in out
    assert "+ gh variable set AWS_ROLE_ARN --env production --body <deploy_role_arn>" in out
    site_name = PRODUCTION["site_domain_name"]
    assert f"CNAME {site_name} -> <the distribution's domain> (DNS only)" in out
    assert f"+ gh variable set SITE_DOMAIN_NAME --env production-plan --body {site_name}" in out
    for github_environment in ["production-plan", "production"]:
        policy = f"environments/{github_environment}/deployment-branch-policies -f name=release"
        assert policy in out
    assert "acme-artifacts-" in out
    assert "-f reviewers[][type]=User -F reviewers[][id]=<owner id>" in out
    assert "source_profile = acme-prod" in out
    # The first release waits for a commit staging built after replication.
    assert "+ gh workflow run" not in out
    assert "scripts/cloud_create.sh staging, again" in out
    assert f"ACME_API_URL=https://{PRODUCTION['api_domain_name']}" in out
    assert "gh workflow run grant-operator.yml --ref release -f environment=production" in out
    assert "uv run acme-ops signals check --env production" in out


def test_create_production_protects_release_with_a_ruleset_and_a_deploy_key(
    tmp_path: Path,
) -> None:
    # release moves only by release.yml, whose push uses a deploy key the
    # ruleset lets through; the key's private half goes straight into the
    # secret and is never printed. Staging's run touches none of it.
    out = _run(CREATE, "production", "--dry-run", home=tmp_path).stdout
    step = out[out.index("== 5c.") : out.index("== 6.")]
    assert "+ gh repo deploy-key add <its public half> --allow-write --title release" in step
    assert "+ gh secret set RELEASE_DEPLOY_KEY < <its private half>" in step
    assert "+ gh api -X POST repos/{owner}/{repo}/rulesets --input <the release ruleset>" in step
    assert out.index("== 5.") < out.index("== 5c.")
    staging = _run(CREATE, "staging", "--dry-run", home=tmp_path).stdout
    assert "== 5c." not in staging and "RELEASE_DEPLOY_KEY" not in staging


def test_create_refuses_to_run_for_real_without_the_cloudflare_token(tmp_path: Path) -> None:
    result = _run(CREATE, "staging", home=tmp_path, CLOUDFLARE_API_TOKEN=None)
    assert result.returncode == 2
    assert "refused: missing: CLOUDFLARE_API_TOKEN" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_create_refuses_to_run_for_real_on_placeholders(environment: str, tmp_path: Path) -> None:
    """environments.json and each root's WorkOS client ids ship as
    placeholders, and a real run on them would act on accounts, names, and a
    repository nobody owns. It refuses before any command, and names each; a
    dry run prints with them."""
    script = _shipped_tree(tmp_path)
    result = _run(script, environment, home=tmp_path, CLOUDFLARE_API_TOKEN="token")
    assert result.returncode == 2
    assert result.stdout == ""
    refusal = result.stderr
    assert "refused: placeholders left: " in refusal
    for name in (
        "environments.staging.account_id",
        "environments.production.account_id",
        f"environments.{environment}.api_domain_name",
        "domain",
        "github_repository_id",
        "github_repository_owner_id",
    ):
        assert name in refusal
    root = SHIPPED["environments"][environment]["environment_root"]
    assert (
        f"workos_client_id or workos_operators_client_id in deployment/terraform/{root}/variables.tf"
        in refusal
    )


def _shipped_tree(tmp_path: Path, tracker: dict[str, str] | None = None) -> Path:
    """The create script beside an environments.json and environment roots
    that hold what the scaffold ships, with `tracker` as the error tracker
    when one is given."""
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    shutil.copy(CREATE, tree / "scripts")
    (tree / "deployment" / "cloud").mkdir(parents=True)
    layout = SHIPPED if tracker is None else {**SHIPPED, "error_tracker": tracker}
    (tree / "deployment" / "cloud" / "environments.json").write_text(json.dumps(layout))
    for env in layout["environments"].values():
        root = tree / "deployment" / "terraform" / env["environment_root"]
        root.mkdir(parents=True)
        (root / "variables.tf").write_text(SHIPPED_CLIENT_IDS)
    return tree / "scripts" / CREATE.name


def test_create_writes_the_trackers_url_org_and_project_from_the_environments(
    tmp_path: Path,
) -> None:
    """The tracker's org is its own slug, which need not be the product's
    name: an env file that guessed it would name an org that does not
    exist, and every read of the errors would fail."""
    shipped = SHIPPED["error_tracker"]
    out = _run(_shipped_tree(tmp_path / "shipped"), "staging", "--dry-run", home=tmp_path).stdout
    assert f"ACME_ERROR_TRACKER_URL={shipped['url']}\n" in out
    assert f"ACME_ERROR_TRACKER_ORG={shipped['org']}  #" in out
    assert f"ACME_ERROR_TRACKER_PROJECT={shipped['project']}  #" in out
    tracker = {"url": "https://errors.acme.test", "org": "acme-xy", "project": "acme-api"}
    script = _shipped_tree(tmp_path / "named", tracker)
    result = _run(script, "staging", "--dry-run", home=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "ACME_ERROR_TRACKER_URL=https://errors.acme.test\n" in out
    assert "ACME_ERROR_TRACKER_ORG=acme-xy  #" in out
    assert "ACME_ERROR_TRACKER_PROJECT=acme-api  #" in out
    assert "Filled by hand, " in out and ": ACME_ERROR_TRACKER_TOKEN in " in out
    assert not (tmp_path / ".config").exists()


def test_create_refuses_a_placeholder_tracker_and_runs_without_one(tmp_path: Path) -> None:
    """A placeholder or a half-named tracker is refused before any command,
    like every other placeholder; an empty url is an environment with no
    tracker, which runs, and its env file's tracker lines stay empty."""
    real = {"CLOUDFLARE_API_TOKEN": "token"}
    shipped = _run(_shipped_tree(tmp_path / "shipped"), "staging", home=tmp_path, **real).stderr
    for name in ("error_tracker.url", "error_tracker.org", "error_tracker.project"):
        assert name in shipped
    half = {"url": "https://errors.acme.test", "org": "", "project": "acme"}
    refusal = _run(_shipped_tree(tmp_path / "half", half), "staging", home=tmp_path, **real)
    assert refusal.returncode == 2 and refusal.stdout == ""
    assert "error_tracker.org" in refusal.stderr
    assert "error_tracker.url" not in refusal.stderr
    assert "error_tracker.project" not in refusal.stderr
    none = {"url": "", "org": "ORG_PLACEHOLDER", "project": "PROJECT_PLACEHOLDER"}
    script = _shipped_tree(tmp_path / "none", none)
    refusal = _run(script, "staging", home=tmp_path, **real)
    assert "refused: placeholders left: " in refusal.stderr
    assert "error_tracker" not in refusal.stderr
    out = _run(script, "staging", "--dry-run", home=tmp_path).stdout
    for line in ("URL", "TOKEN", "ORG", "PROJECT"):
        assert f"ACME_ERROR_TRACKER_{line}=\n" in out or f"ACME_ERROR_TRACKER_{line}=  #" in out
    assert "No error tracker: " in out
    assert "sentry_dsn stays off: " in out


@pytest.mark.parametrize("script", [CREATE, NUKE], ids=["create", "nuke"])
def test_refuses_any_profile_but_the_environments_administrator(
    script: Path, tmp_path: Path
) -> None:
    # Production's administrator is the wrong account for staging.
    result = _run(
        script, "staging", "--dry-run", home=tmp_path, AWS_PROFILE=PRODUCTION["admin_profile"]
    )
    assert result.returncode == 2
    assert "refused" in result.stderr
    assert STAGING["admin_profile"] in result.stderr
    assert result.stdout == ""


def test_create_refuses_a_missing_input_by_name(tmp_path: Path) -> None:
    result = _run(CREATE, "staging", "--dry-run", home=tmp_path, OWNER_EMAIL=None)
    assert result.returncode == 2
    assert "refused: missing: OWNER_EMAIL" in result.stderr


def test_create_takes_the_inputs_as_flags_too(tmp_path: Path) -> None:
    result = _run(
        CREATE,
        "staging",
        "--dry-run",
        "--owner-email",
        "flag@acme.example",
        home=tmp_path,
        OWNER_EMAIL=None,
    )
    assert result.returncode == 0, result.stderr
    assert "-var owner_email=flag@acme.example" in result.stdout


STAGING_ROOT = "<a worktree of the deployed commit>/deployment/terraform/environments/staging"


def test_nuke_staging_dry_run_lifts_the_protections_then_destroys(tmp_path: Path) -> None:
    result = _run(NUKE, "staging", "--dry-run", home=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert f"+ terraform -chdir={STAGING_ROOT} init" in out
    apply = out.index(f"+ terraform -chdir={STAGING_ROOT} apply")
    destroy = out.index(f"+ terraform -chdir={STAGING_ROOT} destroy")
    assert apply < destroy
    assert out.count("-var destroyable=true") == 2
    assert f"-var api_domain_name={STAGING['api_domain_name']}" in out
    assert "dns_zone_name" not in out
    # The apply is the code staging runs: the commit of its last deploy whose
    # apply succeeded, never the tip of main and never the working tree.
    assert "+ gh run list --workflow deploy-staging.yml --branch main" in out
    worktree = "<a worktree of the deployed commit> <the last commit staging deployed>"
    assert f"+ git worktree add --detach {worktree}" in out
    assert "origin/main" not in out
    assert out.count(f"(expect account {STAGING['account_id']})") == 4
    assert "== 6. What remains" in out
    assert "the bootstrap root, whole" in out
    assert "the state prefix environments/staging/" in out


def test_nuke_removes_what_terraform_does_not_own_after_the_destroy(tmp_path: Path) -> None:
    # The application's secrets and the leftovers AWS made are not in the
    # state. Each is found by this environment's names alone, after the
    # destroy, and the tenants' secrets follow the database's final snapshot.
    result = _run(NUKE, "staging", "--dry-run", home=tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    leftovers = out.index("== 5. Remove what Terraform does not own")
    assert out.index(f"+ terraform -chdir={STAGING_ROOT} destroy") < leftovers
    step = out[leftovers : out.index("== 6. What remains")]
    assert "describe-db-snapshots --db-snapshot-identifier acme-staging-final" in step
    assert "Values=acme/staging/app/org/" in step
    assert "starts_with(Name, 'acme/staging/app/org/')" in step
    assert "(only when acme-staging-final does not exist)" in step
    assert "--log-group-name-prefix /aws/ecs/containerinsights/acme-staging/" in step
    assert "--family-prefix acme-staging-" in step
    assert "--force-delete-without-recovery" in step
    assert "production" not in step
    # A dry run reads nothing, so it cannot say whether production holds
    # copies of staging's builds; it names the condition instead.
    assert "get-bucket-replication --bucket acme-artifacts-" in out
    assert "when the artifacts bucket replicates" in out


def test_nuke_refuses_production_without_its_typed_name(tmp_path: Path) -> None:
    result = _run(NUKE, "production", "--dry-run", home=tmp_path)
    assert result.returncode == 2
    assert "--confirm production" in result.stderr
    assert result.stdout == ""


def test_nuke_refuses_production_while_release_still_protects_the_database(
    tmp_path: Path,
) -> None:
    # Production applies release, and there the root reads
    # database_deletion_protection = true, so the typed name alone is not
    # enough. A checkout without origin/release refuses too, on the reading.
    result = _run(NUKE, "production", "--confirm", "production", "--dry-run", home=tmp_path)
    assert result.returncode == 2
    assert "refused" in result.stderr
    assert "origin/release" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize(
    "workflow",
    ["deploy-staging.yml", "deploy-production.yml", "grant-operator.yml", "stress.yml"],
)
def test_the_deploy_workflows_run_in_the_region_the_environments_name(workflow: str) -> None:
    text = (ROOT / ".github" / "workflows" / workflow).read_text()
    assert f"  AWS_REGION: {ENVIRONMENTS['region']}\n" in text


def test_the_stress_workflow_knows_one_environment_and_runs_on_a_dispatch() -> None:
    """A stress run drives real traffic at a deployed environment, so it
    happens because a person asked for it, and staging is the only
    environment it can be asked for: there is no environment to choose. The
    pass mark is a dispatch's to state, so one scenario answers both the
    wiring check and a harder question."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "stress.yml").read_text())
    triggers = workflow[True]  # `on:` is YAML's true
    assert list(triggers) == ["workflow_dispatch"]
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert sorted(inputs) == ["duration_seconds", "error_ratio", "p95_ms", "scenario"]
    assert [name for name, spec in inputs.items() if spec.get("required")] == ["scenario"]
    job = workflow["jobs"]["stress"]
    assert job["environment"] == "staging"
    # The provisioner's write entry never stands between runs.
    disable = job["steps"][-1]
    assert disable["if"] == "always()" and "--disable" in disable["run"]


def test_a_pull_request_merges_on_checks_run_against_the_current_main() -> None:
    """Two changes can each be green alone and conflict together. The main
    ruleset's checks are strict, so a branch merges only up to date with
    main, and ci.yml runs on merge_group too, for a merge queue."""
    create = CREATE.read_text()
    assert "strict_required_status_checks_policy: true," in create
    assert "strict_required_status_checks_policy: false" not in create
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    triggers = workflow[True]  # `on:` is YAML's true
    assert {"pull_request", "merge_group"} <= set(triggers)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_the_environment_roots_default_to_the_region_the_environments_name(
    environment: str,
) -> None:
    root = ENVIRONMENTS["environments"][environment]["environment_root"]
    text = (ROOT / "deployment" / "terraform" / root / "variables.tf").read_text()
    assert f'default     = "{ENVIRONMENTS["region"]}"' in text


def test_the_grant_runner_refuses_to_run_without_arguments(tmp_path: Path) -> None:
    result = _run(
        ROOT / "scripts" / "cloud_grant.sh",
        "deployment/terraform/environments/staging",
        home=tmp_path,
    )
    assert result.returncode == 2
    assert "usage: cloud_grant.sh" in result.stderr


def _site_steps(job: dict) -> list[dict]:
    return [
        step
        for step in job["steps"]
        if "site" in str(step.get("name", ""))
        or "site" in str(step.get("with", {}).get("name", ""))
    ]


def test_a_deploy_without_a_site_name_deploys_everything_else() -> None:
    """The company site is optional. A missing SITE_DOMAIN_NAME never makes
    the cloud 'not configured': the rest plans, applies, and publishes, and
    every step that keeps, plans, or publishes the site is behind its own
    condition. Terraform's side, the plan with no site, is the staging
    root's `terraform test`."""
    staging = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy-staging.yml").read_text())
    check = next(s for s in staging["jobs"]["cloud"]["steps"] if s.get("id") == "check")
    assert "for name in AWS_ROLE_ARN" in check["run"]
    required = check["run"].split("for name in ", 1)[1].split(";", 1)[0]
    assert "SITE_DOMAIN_NAME" not in required
    keep = [
        s
        for s in staging["jobs"]["site"]["steps"]
        if s.get("name") == "keep the build by the commit"
    ]
    assert keep and "site_domain_name != ''" in keep[0]["if"]
    deploy = staging["jobs"]["staging"]
    plan = next(s for s in deploy["steps"] if s.get("name") == "plan staging")
    assert plan["env"]["SITE_DOMAIN_NAME"] == "${{ steps.site.outputs.site_domain_name }}"
    publish = [s for s in _site_steps(deploy) if s.get("id") != "site"]
    assert publish and all("steps.site.outputs.site_domain_name != ''" in s["if"] for s in publish)
    assert 'if [ "$SITE" = "true" ]; then record site' in str(staging["jobs"]["record"])

    production = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "deploy-production.yml").read_text()
    )
    guard = str(production["jobs"]["guard"])
    required = guard.split("for name in AWS_ROLE_ARN", 1)[1].split(";", 1)[0]
    assert "SITE_DOMAIN_NAME" not in required
    plan = next(s for s in production["jobs"]["plan"]["steps"] if s.get("id") == "plan")
    assert plan["env"]["SITE_DOMAIN_NAME"] == "${{ needs.resolve.outputs.site_domain_name }}"
    publish = _site_steps(production["jobs"]["apply"])
    assert publish and all(
        "needs.resolve.outputs.site_domain_name != ''" in s["if"] for s in publish
    )


WORKFLOWS = ROOT / ".github" / "workflows"
RULESETS = ROOT / "scripts" / "branch_rulesets.sh"
CREDENTIAL = "aws-actions/configure-aws-credentials@"


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _rule_check() -> str:
    """human-approval.yml's rule check: the one script every gate runs
    before a reviewer environment's job, so its absence fails the run."""
    return _workflow("human-approval.yml")["jobs"]["rule"]["steps"][0]["run"]


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def _reviewer_environments() -> set[str]:
    """The environments the create run gives a required reviewer."""
    return set(re.findall(r"create_environment (\S+) \S+ -f 'reviewers", CREATE.read_text()))


def test_the_create_run_gives_production_alone_a_reviewer() -> None:
    assert _reviewer_environments() == {"production"}


def test_a_production_run_asks_a_person_once_on_the_job_that_holds_the_deploy_role() -> None:
    """Production's deploy role trusts the `production` environment's
    subject, so its reviewer gates the credential itself, and each job that
    declares it waits on its own. So in each mode of a run, release and
    rollback, exactly one job declares a reviewer environment, and it is the
    job that assumes the deploy role: a second would ask twice, and an
    approval in a job of its own would leave the credential ungated."""
    jobs = _workflow("deploy-production.yml")["jobs"]
    modes: dict[str, set[str]] = {}

    def of(name: str) -> set[str]:
        if name not in modes:
            job = jobs[name]
            own = {"release", "rollback"}
            for mode in ("release", "rollback"):
                if f"needs.guard.outputs.mode == '{mode}'" in job.get("if", ""):
                    own = {mode}
            for need in _needs(job):
                own &= of(need)
            modes[name] = own
        return modes[name]

    reviewer = _reviewer_environments()
    waits = {}
    for mode in ("release", "rollback"):
        waits[mode] = [
            name for name in jobs if mode in of(name) and jobs[name].get("environment") in reviewer
        ]
    assert waits == {"release": ["apply"], "rollback": ["rollback"]}
    for name in ("apply", "rollback"):
        assert any(CREDENTIAL in step.get("uses", "") for step in jobs[name]["steps"])


def _environments_of(workflow: dict, job: dict) -> set[str]:
    environment = job.get("environment")
    if environment is None:
        return set()
    if environment == "${{ inputs.environment }}":
        triggers = workflow[True]  # `on:` is YAML's true
        spec = (triggers.get("workflow_dispatch") or triggers.get("workflow_call"))["inputs"]
        options = spec["environment"].get("options") or [spec["environment"].get("default")]
        return set(options)
    return {environment}


def _checks(job: dict, environment: str) -> int | None:
    """The index of the step that runs the rule check for `environment`."""
    for index, step in enumerate(job.get("steps", [])):
        if step.get("run") == _rule_check() and step.get("env", {}).get("ENVIRONMENT") in (
            environment,
            "${{ inputs.environment }}",
        ):
            return index
    return None


@pytest.mark.parametrize("name", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_every_job_that_declares_production_runs_the_rule_check_first(name: str) -> None:
    """Without the reviewer rule, a job that declares `production` waits for
    nobody and holds the deploy role. So the rule check runs before its
    credential: in the job itself, ahead of the credential step, or in a job
    it needs."""
    workflow = _workflow(name)
    jobs = workflow["jobs"]

    def checked_before(job_name: str) -> bool:
        job = jobs[job_name]
        if _checks(job, "production") is not None:
            return True
        return any(checked_before(need) for need in _needs(job))

    for job_name, job in jobs.items():
        if "production" not in _environments_of(workflow, job):
            continue
        steps = job.get("steps", [])
        credential = next(
            (i for i, step in enumerate(steps) if CREDENTIAL in step.get("uses", "")), len(steps)
        )
        own = _checks(job, "production")
        assert (own is not None and own < credential) or any(
            checked_before(need) for need in _needs(job)
        ), f"{name}: {job_name} declares production with no rule check before its credential"


def test_every_rule_check_is_human_approvals_word_for_word() -> None:
    copies = [
        (path.name, step)
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for job in _workflow(path.name)["jobs"].values()
        for step in job.get("steps", [])
        if "protection_rules" in step.get("run", "")
    ]
    assert len(copies) == 4
    assert all(step["run"] == _rule_check() for _, step in copies), [n for n, _ in copies]


def test_the_approval_waits_only_after_the_rule_check() -> None:
    jobs = _workflow("human-approval.yml")["jobs"]
    assert [name for name, job in jobs.items() if "environment" in job] == ["approve"]
    assert jobs["approve"]["needs"] == "rule"
    assert jobs["approve"]["environment"] == "${{ inputs.environment }}"


PLAN = "A private repository can have that rule only under GitHub Enterprise"


@pytest.mark.parametrize(
    ("answer", "status", "returncode", "says"),
    [
        ("required_reviewers,branch_policy", 0, 0, ("requires a reviewer",)),
        (
            "branch_policy",
            0,
            1,
            ("::error::the production environment has no required-reviewers", PLAN),
        ),
        ("", 0, 1, ("::error::the production environment has no required-reviewers", PLAN)),
        ("HTTP 404: Not Found", 1, 1, ("::error::the production environment cannot be read", PLAN)),
    ],
)
def test_the_rule_check_refuses_an_environment_with_no_reviewer(
    tmp_path: Path, answer: str, status: int, returncode: int, says: tuple[str, ...]
) -> None:
    """The check runs as the runner runs a step (bash -e, pipefail), with a
    `gh` that answers what the environments API would. A refusal says that a
    private repository has the rule only under GitHub Enterprise."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text('#!/usr/bin/env bash\nprintf "%s" "$GH_ANSWER"\nexit "$GH_STATUS"\n')
    gh.chmod(0o755)
    summary = tmp_path / "summary.md"
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", _rule_check()],
        capture_output=True,
        text=True,
        env={
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "ENVIRONMENT": "production",
            "REPOSITORY": "acme/acme",
            "GH_TOKEN": "unused",
            "GITHUB_STEP_SUMMARY": str(summary),
            "GH_ANSWER": answer,
            "GH_STATUS": str(status),
        },
    )
    assert result.returncode == returncode, result.stderr
    out = result.stdout + (summary.read_text() if summary.exists() else "")
    assert all(s in out for s in says), out


def test_the_branch_rulesets_keep_main_release_and_scaffold(tmp_path: Path) -> None:
    """main, release, and scaffold are never deleted and never rewritten: a
    ruleset each, with no bypass actor. The dry run calls no `gh` at all."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text("#!/usr/bin/env bash\necho called >&2\nexit 9\n")
    gh.chmod(0o755)
    result = subprocess.run(
        ["bash", str(RULESETS), "--dry-run"],
        capture_output=True,
        text=True,
        env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path)},
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    rulesets = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    assert [r["conditions"]["ref_name"]["include"] for r in rulesets] == [
        ["refs/heads/main"],
        ["refs/heads/release"],
        ["refs/heads/scaffold"],
    ]
    for ruleset in rulesets:
        assert ruleset["enforcement"] == "active" and ruleset["bypass_actors"] == []
        assert [rule["type"] for rule in ruleset["rules"]] == ["deletion", "non_fast_forward"]
    assert rulesets[2]["name"] == "scaffold: never deleted, never rewritten"


SIGNED_IN = "env.DOCKERHUB_SIGN_IN == 'true'"
SIGN_IN_FLAG = "${{ vars.DOCKERHUB_USERNAME != '' && secrets.DOCKERHUB_TOKEN != '' }}"
PULL = re.compile(
    r"docker compose -f deployment/local/docker-compose\.yml( --profile \S+)* pull --quiet"
)
BUILD = ("docker/setup-buildx-action@", "docker/build-push-action@")
STARTS_A_CONTAINER = ("make infra-up", "make devx-up", "scripts/release_before.sh", *BUILD)


def _docker_jobs() -> list[tuple[str, dict]]:
    """Each job of each workflow that starts the stack or builds an image."""
    found = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in _workflow(path.name)["jobs"].items():
            steps = [str(s.get("run", "")) + str(s.get("uses", "")) for s in job["steps"]]
            if any(mark in step for step in steps for mark in STARTS_A_CONTAINER):
                found.append((f"{path.name}:{name}", job))
    return found


def test_a_job_that_pulls_an_image_is_signed_in_to_docker_hub_for_the_pull_alone() -> None:
    """Docker Hub refuses an anonymous pull past a limit the runner's address
    shares, so each job that starts the stack or builds an image signs in
    first. The sign-in leaves the token in the runner's Docker config, where
    any process of the job reads it. So the job pulls every image it starts
    and signs out before a step runs the repository's code: between the two
    there is the pull, or Docker's own build actions, and nothing else. The
    username is a variable, since a job output that holds a secret's value is
    dropped, and the token is named by the flag and the sign-in alone."""
    jobs = _docker_jobs()
    assert [name for name, _ in jobs] == [
        "ci.yml:integration",
        "ci.yml:release-before",
        "ci.yml:telemetry",
        "ci.yml:images",
        "deploy-staging.yml:images",
    ]
    for name, job in jobs:
        steps = job["steps"]
        sign_in = [i for i, s in enumerate(steps) if "docker/login-action@" in s.get("uses", "")]
        sign_out = [i for i, s in enumerate(steps) if s.get("run") == "docker logout"]
        assert len(sign_in) == 1 and len(sign_out) == 1, name
        assert job["env"]["DOCKERHUB_SIGN_IN"] == SIGN_IN_FLAG, name
        assert steps[sign_in[0]]["if"] == SIGNED_IN, name
        assert steps[sign_in[0]]["with"] == {
            "username": "${{ vars.DOCKERHUB_USERNAME }}",
            "password": "${{ secrets.DOCKERHUB_TOKEN }}",
        }, name
        assert steps[sign_out[0]]["if"] == f"always() && {SIGNED_IN}", name
        between = steps[sign_in[0] + 1 : sign_out[0]]
        after = "\n".join(str(s.get("run", "")) for s in steps[sign_out[0] :])
        if name.endswith(":images"):
            assert between and all(s.get("uses", "").startswith(BUILD) for s in between), name
            assert not any(s.get("uses", "").startswith(BUILD) for s in steps[sign_out[0] :]), name
        else:
            # The pull comes before every other step but the checkout, so no
            # package the job installs is there to read the token.
            assert sign_in[0] == 1 and "actions/checkout@" in steps[0]["uses"], name
            assert len(between) == 1 and between[0]["if"] == SIGNED_IN, name
            assert PULL.fullmatch(between[0]["run"]), name
            # The devx profiles are pulled where the job starts them.
            devx = "--profile devx --profile devx-seed" in between[0]["run"]
            assert devx == ("make devx-up" in after), name
    text = "".join(path.read_text() for path in sorted(WORKFLOWS.glob("*.yml")))
    assert "secrets.DOCKERHUB_USERNAME" not in text
    assert text.count("secrets.DOCKERHUB_TOKEN") == 2 * len(jobs)
    assert text.count("DOCKERHUB_TOKEN") == text.count("secrets.DOCKERHUB_TOKEN") + text.count(
        "the secret DOCKERHUB_TOKEN"
    ) + text.count("its secret DOCKERHUB_TOKEN")
