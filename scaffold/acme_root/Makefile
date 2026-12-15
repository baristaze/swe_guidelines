# Acme developer entry points. `make help` lists them.
.DEFAULT_GOAL := help
SHELL := /bin/bash

# The knobs live in one place: .env.example carries every default and .env
# (which `make up` copies from it) the developer's overrides. Make reads both
# so `make seed` and `make urls` say what the compose stack does, and compose
# reads the same two files for the host ports.
#
# Both files are defaults. A variable exported in the shell wins over them,
# as it does for the settings, for compose, and for scripts/dev.sh, so the
# four shared ACME_DATABASE_* URLs and the four ACME_DATABASE_URL_<ROLE>
# exported at another database take migrate, migrate-check, seed, and
# test-integration there. Make lets an included
# file beat the environment, so each name the files set and the shell
# exports is kept aside before the includes and put back after them.
ENV_FILES := .env.example $(wildcard .env)
EXPORTED := $(foreach name,$(sort $(shell sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' $(ENV_FILES))),$(if $(filter environment,$(origin $(name))),$(name)))
$(foreach name,$(EXPORTED),$(eval EXPORTED.$(name) := $$(value $(name))))
include $(ENV_FILES)
$(foreach name,$(EXPORTED),$(eval $(name) := $$(EXPORTED.$(name))))
COMPOSE_ENV := $(foreach file,$(ENV_FILES),--env-file $(file))
# The seeded people's addresses, each a plus-address of one base address
# WorkOS can send a code to: SEED_EMAIL from .env or the shell, else git's
# user.email (.env.example lists who is who).
ifndef SEED_EMAIL
SEED_EMAIL := $(shell git config user.email 2>/dev/null)
endif
seed_address = $(firstword $(subst @, ,$(SEED_EMAIL)))+acme+local+$(1)@$(word 2,$(subst @, ,$(SEED_EMAIL)))
SEED_OWNER_EMAIL := $(call seed_address,$(SEED_SLUG))
SEED_ADMIN_EMAIL := $(call seed_address,$(SEED_SECOND_SLUG))
SEED_MEMBER_EMAIL := $(call seed_address,personal)
# The one switch between hosts: on Linux, host.docker.internal is the bridge
# gateway, which a process on 127.0.0.1 never answers, so the devx collector
# that scrapes the host processes joins the host's network there.
COMPOSE_LINUX := $(if $(filter Linux,$(shell uname -s)),-f deployment/local/docker-compose.linux.yml)
COMPOSE ?= docker compose $(COMPOSE_ENV) -f deployment/local/docker-compose.yml $(COMPOSE_LINUX)
COMPOSE_FULL := $(COMPOSE) -f deployment/local/docker-compose.full.yml
# Every file and profile, so the targets that act on the whole stack (down,
# reset, stop, start) leave no container of any of them behind.
COMPOSE_ALL := $(COMPOSE_FULL) --profile devx --profile devx-seed
# The services that have a container, running or stopped: what `start` brings
# back. Read only when a recipe names it, so no other target calls docker.
CREATED_SERVICES = $(shell $(COMPOSE_ALL) ps -a --services 2>/dev/null)
ROLES := core activity queue admin
# GlitchTip's seed is a one-shot that no service depends on, and `up --wait`
# counts a one-shot's exit as a failure even when it exits 0. So the seed
# sits in the devx-seed profile, which `up` leaves out, and runs here, after
# the wait has seen GlitchTip healthy: in the foreground, removed when done,
# and with its own exit code as the step's. It is idempotent, so every `up`
# runs it again. Prefixed with the compose command of the target that runs it.
GLITCHTIP_SEED := --profile devx --profile devx-seed run --rm --no-deps -T glitchtip-seed
# The traffic run's knobs: `make traffic PROFILE=light DURATION=30`.
PROFILE ?= light
DURATION ?= 30
# Where `make collector-scrape` points the devx collector's api target; the
# default is the knob the compose stack reads, so with no argument the target
# goes back to where `make devx-up` put it.
SCRAPE_PORT ?= $(ACME_COLLECTOR_SCRAPE_PORT)

# The guideline's static checker, at the tag of the guideline this project
# follows, on the project's Python: the checker refuses a Python older than
# .python-version. Offline, point it at a checkout:
# `make arch-check ARCH_CHECK="python3 ../swe_guidelines/checkers/arch_check.py"`.
ARCH_CHECK ?= uvx --python "$(shell cat .python-version)" --from "git+https://github.com/baristaze/swe_guidelines@v0.69.0\#subdirectory=checkers" arch-check

# pnpm at the version packageManager in package.json names. Node 25 and
# later ship no corepack, so a Node installed or switched to has no pnpm
# until npm installs it; a pnpm already on PATH runs the version named.
PNPM_SPEC := $(or $(shell sed -n 's/^ *"packageManager": *"\(pnpm@[^"+]*\).*/\1/p' package.json 2>/dev/null),pnpm)

# This Makefile alone, never $(MAKEFILE_LIST): the includes above put
# .env.example and .env in that list, and grep prefixes every match with the
# file it came from once it is given more than one, so every target would be
# printed under the name "Makefile".
.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(firstword $(MAKEFILE_LIST)) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

# Setup ends with the formatter the gate checks. A copy is formatted as it is
# rendered, so on a fresh copy this changes nothing; after a merge or an edit
# by hand it lays the Python out as `format-check` expects.
.PHONY: setup
setup: pnpm ## Install every Python and TypeScript dependency, and format the Python
	uv sync --all-packages
	@if [ -f pnpm-workspace.yaml ] && [ -d apps ]; then pnpm install; fi
	uv run ruff check --fix --quiet --select I .
	uv run ruff format --quiet .

# A tree without apps runs no pnpm, so it installs none.
.PHONY: pnpm
pnpm: ## Install pnpm with npm, at the version package.json names, when it is missing
	@if [ -d apps ] && ! command -v pnpm >/dev/null; then npm install --global $(PNPM_SPEC); fi

# The one-command session. `up` starts the data services first, migrates and
# seeds them, then starts the app containers and the dashboards; it is safe
# to rerun and keeps data. `stop` and `start` pause the stack and resume it;
# `down` removes the containers and keeps data; `reset` wipes it and starts
# over.
# `up --wait` waits on the long-running services only, and GlitchTip's seed
# runs to completion after it as a step of its own (see GLITCHTIP_SEED), so
# either target exits 0 when every service is up and the seed succeeded.
.PHONY: up
up: .env ## Everything: stack, migrations, seed, app containers, dashboards; keeps data
	$(COMPOSE) up -d --wait
	$(MAKE) --no-print-directory buckets
	$(MAKE) --no-print-directory migrate seed
	$(COMPOSE_FULL) --profile devx up -d --build --wait
	$(COMPOSE_FULL) $(GLITCHTIP_SEED)
	@$(MAKE) --no-print-directory urls

.PHONY: down
down: ## Remove every local container; the data stays for the next `make up`
	$(COMPOSE_ALL) down --remove-orphans

# A pause, lighter than `down`: `stop` removes nothing, so the ports free up
# and the containers and their data stay. `start` starts the containers it
# finds, and only those, so a stack `make infra-up` alone brought up comes back
# as it was. It builds, migrates, and seeds nothing, and waits on health as
# `up` does. A tree with no container yet has nothing to start, so `start`
# runs `make up` there.
.PHONY: stop
stop: ## Stop every local container and remove none; the ports free up, the data stays
	$(COMPOSE_ALL) stop

.PHONY: start
start: ## Start what `make stop` left, with no build, migration, or seed; `make up` on a tree with no container
	$(if $(CREATED_SERVICES),$(COMPOSE_ALL) start --wait $(CREATED_SERVICES),$(MAKE) --no-print-directory up)

.PHONY: reset
reset: ## Wipe every container and all local data, then `make up`
	$(COMPOSE_ALL) down -v --remove-orphans
	$(MAKE) --no-print-directory up

.PHONY: urls
urls: ## Print the local URLs and the seeded sign-ins
	@echo ""
	@echo "  Portal         http://localhost:$(ACME_PORTAL_PORT)   /login through WorkOS, as $(SEED_OWNER_EMAIL) or $(SEED_MEMBER_EMAIL)"
	@echo "                 two orgs and the operator plane: $(SEED_ADMIN_EMAIL)   owner of $(SEED_SECOND_ORG), admin of $(SEED_ORG)"
	@echo "  API docs       http://127.0.0.1:$(ACME_PORT)/docs"
	@echo "  pgweb          http://localhost:$(ACME_PGWEB_PORT)   core; a bookmark per role in its connect dialog"
	@echo "  Valkey Admin   http://localhost:$(ACME_VALKEY_ADMIN_PORT)"
	@echo "  ElasticMQ UI   http://localhost:$(ACME_ELASTICMQ_UI_PORT)"
	@echo "  Grafana        http://localhost:$(ACME_GRAFANA_PORT)   metrics dashboards, no sign-in"
	@echo "  Prometheus     http://localhost:$(ACME_PROMETHEUS_PORT)"
	@echo "  Jaeger         http://localhost:$(ACME_JAEGER_PORT)"
	@echo "  GlitchTip      http://localhost:$(ACME_GLITCHTIP_PORT)   admin@example.test / acme-local"
	@echo "  MinIO console  http://localhost:$(ACME_MINIO_CONSOLE_PORT)   acme / acme-minio-local"
# A copy adds its entries below this line.
	@echo ""

.env:
	cp .env.example .env

# The targets that start the stack copy .env from .env.example first, as
# `up` does: the processes read .env, and its role URLs are what put each
# role on its own instance. Without it, every role reads the one URL.
.PHONY: infra-up
infra-up: .env ## Start Postgres (one instance per database role), the cache, the queue, and the object store
	$(COMPOSE) up -d --wait
	$(MAKE) --no-print-directory buckets

# One bucket per member of acme.infra.buckets.Buckets, named <prefix>-<bucket>
# as the S3 impl names them; the cloud's are Terraform's. MinIO ships `mc`.
BUCKETS = user-file-uploads
BUCKETS += exports
# A copy adds its entries below this line.

.PHONY: buckets
buckets: ## Create the object store's buckets in MinIO, if they are missing
	$(COMPOSE) exec -T minio sh -c 'mc alias set local http://127.0.0.1:9000 acme acme-minio-local >/dev/null && mc mb --ignore-existing $(addprefix local/acme-local-,$(BUCKETS))'

.PHONY: devx-up
devx-up: .env ## The local stack plus developer dashboards (pgweb, Valkey Admin, ElasticMQ UI, Prometheus and its collector, Grafana, Jaeger, GlitchTip)
	$(COMPOSE) --profile devx up -d --wait
	$(COMPOSE) $(GLITCHTIP_SEED)

.PHONY: stack-up
stack-up: .env ## The local stack plus the api, maintenance, and portal containers
	$(COMPOSE_FULL) up -d --build --wait

# The shortcuts above are the developer's path; these are the steps they wrap,
# which is what CI and a developer debugging one of them run one at a time.
.PHONY: infra-down
infra-down: ## Remove the dependencies' containers; the data stays, as after `make down`
	$(COMPOSE) down --remove-orphans

.PHONY: infra-reset
infra-reset: ## Recreate the dependencies with their volumes removed, and nothing else
	$(COMPOSE) down -v --remove-orphans
	$(MAKE) --no-print-directory infra-up

# The devx collector scrapes one host target for the api, and a collector
# reads a changed config only when it is recreated, so the two go together
# here. With no argument it puts the collector back on the .env port, which
# is what the telemetry round trip runs when it is done with the free port
# it took.
.PHONY: collector-scrape
collector-scrape: ## Point the devx collector at SCRAPE_PORT on the host and recreate it
	ACME_COLLECTOR_SCRAPE_PORT=$(SCRAPE_PORT) $(COMPOSE) --profile devx up -d --wait --no-deps otel-collector

# The local targets (migrate, migrate-check, seed, test-integration) refuse a
# database whose host is not local, so a stray .env never points them at a
# shared one; the cloud runs `acme-api migrate` without --local. The master
# makes the three logins first, and every migration runs as the migration
# login; both steps are safe to repeat.
.PHONY: migrate
migrate: ## Make the database logins, then apply every role's migration chain to the local database
	uv run --package acme-om python -m acme.om.storage.migrate ensure-logins --local
	uv run --package acme-om python -m acme.om.storage.migrate upgrade --all --local

# The SEED_* values come from .env (or .env.example); override any of them
# there or on the command line, e.g. `make seed SEED_EMAIL=you@example.com`.
# Each person's address is a plus-address of SEED_EMAIL (see the top of this
# file), so WorkOS delivers their code to its owner's mailbox. A base on a
# domain that takes no mail (.test, .example, .invalid, .localhost) is
# refused before anything is written.
# The admin owns the second org, joins the first as an admin, and is an
# operator on the local allowlist: one person with two memberships, each
# under a different role, who signs in to the operator plane as every
# operator does, through the operators' own WorkOS environment (ADR 0109);
# with no client id for it, the grant writes the entry unlinked.
# Then the two local operators, the system's own identities of
# acme.ops.environments.LOCAL_OPERATORS: a read operator and the
# provisioner, which writes. The read operator's token goes into the
# owner-only ~/.config/acme/ops/local.env beside the local stack's addresses,
# and the provisioner's into local.provisioner.env beside it, which no skill
# that reads sources, each when its file is absent; `uv run acme-ops token
# --env local --identity operator|provisioner` mints a fresh one into it,
# since each lasts an hour.
.PHONY: seed
seed: ## Create two local orgs with an owner, a member, and an admin of both to sign in as, and the two local operators; a no-op once they exist
	@case "$(SEED_EMAIL)" in \
		*[@.]test|*[@.]example|*[@.]invalid|*[@.]localhost) \
			echo "make seed: $(SEED_EMAIL) is on a domain that takes no mail, so WorkOS can send its people no code. Set the SEED_EMAIL= line in .env to your own address, then run \`make reset\` if this database was seeded before: the seed keeps an org that exists, and its owner" >&2; exit 2 ;; \
		?*@?*) ;; \
		*) echo "make seed: no base address; set SEED_EMAIL in .env to your own, or git's user.email" >&2; exit 2 ;; \
	esac
	uv run --package acme-api acme-api bootstrap --if-absent \
		--org "$(SEED_ORG)" --slug "$(SEED_SLUG)" --name "$(SEED_NAME)" \
		--email "$(SEED_OWNER_EMAIL)"
	uv run --package acme-api acme-api add-member --slug "$(SEED_SLUG)" \
		--name "$(SEED_MEMBER_NAME)" --email "$(SEED_MEMBER_EMAIL)"
	uv run --package acme-api acme-api bootstrap --if-absent \
		--org "$(SEED_SECOND_ORG)" --slug "$(SEED_SECOND_SLUG)" --name "$(SEED_ADMIN_NAME)" \
		--email "$(SEED_ADMIN_EMAIL)"
	uv run --package acme-api acme-api add-member --slug "$(SEED_SLUG)" --role admin \
		--name "$(SEED_ADMIN_NAME)" --email "$(SEED_ADMIN_EMAIL)"
	uv run --package acme-api acme-api grant-operator --permission write \
		--email "$(SEED_ADMIN_EMAIL)"
	uv run --package acme-api acme-api grant-operator --permission read \
		--email operator@platform.acme.invalid
	uv run --package acme-api acme-api grant-operator --permission write \
		--email provisioner@platform.acme.invalid
	@if [ -e "$$HOME/.config/acme/ops/local.env" ]; then \
		echo "~/.config/acme/ops/local.env is there already; \`uv run acme-ops token --env local --identity operator\` writes a fresh token into it"; \
	else \
		uv run --package acme-ops acme-ops token --env local --identity operator; \
	fi
	@if [ -e "$$HOME/.config/acme/ops/local.provisioner.env" ]; then \
		echo "~/.config/acme/ops/local.provisioner.env is there already; \`uv run acme-ops token --env local --identity provisioner\` writes a fresh token into it"; \
	else \
		uv run --package acme-ops acme-ops token --env local --identity provisioner; \
	fi

# The ORM-versus-schema check needs a migrated database, which the fast gate
# cannot reach, so `check` does not run it; CI's integration job runs it
# right after `make migrate`, and the downgrade-then-upgrade round trip stays
# in the integration tests.
.PHONY: migrate-check
migrate-check: ## Compare every role's ORM metadata with the migrated schema
	uv run --package acme-om python -m acme.om.storage.migrate check --all --local

# A rollout runs the release before on this branch's schema, so its own
# integration suite runs there first, as CI's release-before job does on a
# pull request (ADR 0084). A branch that changes no migration since its merge
# base with BASE runs nothing; one that does brings the stack up and migrates
# it. Like test-integration, it empties every table of the local stack.
.PHONY: release-before
release-before: ## Run the release before's integration suite on this branch's schema (BASE=origin/main)
	scripts/release_before.sh $(BASE)

# What a process pays to boot: imports once, then microseconds per root (ADR 0007).
.PHONY: benchmark-boot
benchmark-boot: ## Time the imports and the construction of every root
	uv run --package acme-api python scripts/benchmark_boot.py

.PHONY: check
check: pnpm lint format-check typecheck arch-check test-unit ## The fast local gate
	@if [ -d apps ]; then pnpm run lint && pnpm run typecheck && pnpm run test; fi

.PHONY: lint
lint: ## Ruff lint
	uv run ruff check .

.PHONY: format-check
format-check: ## Ruff format, check only
	uv run ruff format --check .

.PHONY: typecheck
typecheck: ## ty over every distribution and the scripts, configured in ty.toml
	uv run ty check

.PHONY: arch-check
arch-check: ## The guideline's static checks, configured in pyproject.toml
	$(ARCH_CHECK)

# One worker per core of the machine (ADR 0105); PYTEST_XDIST_AUTO_NUM_WORKERS=<n>
# sets the count. Not quiet, so the run names its workers, and it ends on the ten
# slowest tests.
.PHONY: test-unit
test-unit: ## Unit tests over the memory impls, on every core
	uv run pytest -n auto --durations=10 -m "not integration and not e2e and not telemetry"

.PHONY: test-integration
test-integration: ## Integration tests over the compose stack
	uv run pytest -q -m integration

# The round trip: a real API process on a free port, the devx collector aimed
# at that port while it runs, the exporter and the DSN set, one session of
# traffic, then every signal read back by request id through the devx stores.
# Needs `make devx-up` and `make migrate seed`; skips, naming what is missing,
# when it cannot run. With ACME_TELEMETRY_REQUIRED=1 the same miss is a
# failure, which is how CI runs it.
.PHONY: test-telemetry
test-telemetry: ## The telemetry round trip over the devx profile
	uv run pytest -q -m telemetry

# The gate's sanity run: the light profile for thirty seconds over the seeded
# org, against the API on ACME_PORT. Proves the wiring, says nothing about capacity.
.PHONY: traffic
traffic: ## Drive light traffic at the local API (PROFILE=light DURATION=30)
	uv run acme-ops traffic --env local --profile $(PROFILE) --duration $(DURATION) --orgs 0

# One committed document per namespace, clients/openapi/<namespace>.json, and
# one for what they share, common.json; each schema is defined in its owner's
# document, and another refers to it by a file $ref. The types follow one file
# per document: the TypeScript client's src/schema/<namespace>.d.ts and the
# Python client's schema package, so a change to one namespace rewrites its
# own files alone.
.PHONY: openapi
openapi: pnpm ## Emit each namespace's API document and regenerate the clients' types from them
	uv run --package acme-api acme-api openapi --out clients/openapi
	scripts/openapi_types.sh clients/openapi clients/typescript/src/schema clients/python/src/acme/client/schema
