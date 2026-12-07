---
name: arch-scaffold-app
description: "Create a client app: the operator console, another browser app, or another command line, in the shape of the scaffold's portal and CLI, with its build, deployment, and tests. TypeScript or Python."
allowed-tools: Read, Grep, Glob, Write, Edit, Bash(make openapi), Bash(make check), Bash(pnpm install:*), Bash(pnpm run:*), Bash(pnpm --filter:*), Bash(uv run:*), Bash(uv sync:*), Bash(git status:*), Bash(git rm:*)
---

# arch-scaffold-app

A path that starts with `../` is read from this skill's folder
as `realpath` resolves it.
Conventions: `../_shared/scaffold-conventions.md`.
Sections of `../../architecture.md`: The Network
Layer (Clients Live in One Place, Direction of Calls), Apps (Apps Are
Dumb, Push-First Apps), Client App Architecture (Stack; State and Data;
Views, View-Models, Models; API Access; One Tenant at a Time; Flags in
the Client; Realtime: One Channel per App; The Operator Console; The CLI
Is Different),
Deployment (Cloud: AWS).

## Input

`<app-name> --kind portal|admin|cli`

`--kind` is required; ask when missing. `portal` is a browser app for a
tenant's members, `admin` the operator console, and `cli` a command
line over REST. `<app>` is the app name in snake case. A screen for a
new entity is not this skill: `arch-scaffold-entity` adds it to the
portal.

## Created

| Kind | The shape | Under `apps/<app-name>/` |
|------|-----------|--------------------------|
| `portal` | `apps/portal/` | the package over the client of `clients/typescript/`, the config loaded from `/config.json` before the first render, the shell and routes, the sign-in gate, the query keys and hooks, the stores, the one realtime channel, the screens in the view, view-model, and model split, and the README |
| `admin` | `apps/portal/`, less its realtime channel, its org chip, and its tenant stores | the same, with its own sign-in and the operator plane's screens over `/v1/admin/*` |
| `cli` | `apps/cli/` | the distribution over `<name>-client`, its settings, its commands, the feed command when the API has a socket, and the tests |

## Changed

| File | Change |
|------|--------|
| `pyproject.toml` (root) (CLI) | the member in `[tool.uv.workspace] members` |
| `.env.example`, `scripts/dev.sh`, `Makefile` (`urls`) (browser app) | its dev port, its dev server started, and its local URL below the marker in `urls`; no `public/config.json`, since locally the build variables apply, as the portal's `src/app/config.ts` says |
| `clients/typescript/src/types/<ns>.ts`, `src/index.ts` (browser app) | each type the app reads that the facade lacks, re-exported from the schema as the facade's others are (for the console, the operator plane's: the org page, the operators' device sign-in and the operator token it answers, the operator role), and a namespace with no facade file gets one, with its line in `index.ts` |
| `apps/portal/package.json` (`admin`) | `exports` for the design kit, as `clients/typescript/package.json` exports its entry: `"./design/kit": "./src/design/kit/index.tsx"`, `"./design/tokens": "./src/design/tokens.ts"`, and `"./design/*.css": "./src/design/*.css"`; the console depends on the portal's package as `workspace:*` and imports `<the portal's package>/design/kit` |
| `services/api/src/<name>/services/api/settings.py`, `.env.example`, `deployment/terraform/modules/environment/main.tf` (`api_sign_in_environment`), `deployment/workos/environments.yaml`, `docs/runbooks/providers/workos.md` (browser app that signs in through the customers' project, so never `admin`) | the app's own `/auth/callback`, and its `/signed-out`, beside the portal's in every list: the API's redirect and sign-out return defaults (its local port), each deployed environment's, the WorkOS application's redirect and sign-out URIs, and the runbook's table |
| `deployment/terraform/modules/environment/main.tf` (browser app) | a `static_site` instance beside `module "portal"`, on its own subdomain of the portal's app domain, `admin.<app domain>` for the console, in the portal's hosted zone unless a zone of its own is set up, with its certificate and its alias record there, as `app_certificate` and `domain_records` hold the portal's |
| `deployment/terraform/modules/environment/outputs.tf`, `environments/staging/outputs.tf`, `environments/prod/outputs.tf`, `scripts/deploy_static.sh` (browser app) | `<app>_bucket`, `<app>_distribution_id`, and `<app>_url` beside the portal's, and the app's name in the script's name check |
| `.github/workflows/deploy-staging.yml`, `deploy-production.yml` (browser app) | its bundle built once under the commit by staging and promoted to production, never built again, beside the portal's |
| `docs/adr/0010-operators-work-through-the-api.md`, `specs/architecture.md` (`admin`) | the ADR removed (`git rm`), since the console ends its deviation, and its row gone from the deviations, which holds the one link to it |
| `llms.txt` (browser app) | the line linking its README, below the section's marker under System developers |

## Procedure

1. A browser app never calls `fetch` and never imports a generated file
   of `src/schema/`: everything goes through the client package of
   `clients/typescript/`, whose one client owns the timeout and the one
   retry, and the app names each type by its namespace (`tenancy.MeView`).
   The app builds its one instance of it, as the portal's
   `src/app/api.ts` does, and its ESLint config forbids `fetch` and the
   generated paths, as the portal's does. The bearer lives in memory and
   in the tab's session storage, never in local storage. A view never
   re-implements a domain rule to enable an action: the service exposes
   the decision on the view, or the app acts on the error envelope.
2. The console imports the client from `clients/typescript/`, never
   through the portal, and takes the portal's design kit as a workspace
   dependency; it copies neither. It holds no socket, no tenant context,
   no membership picker, and no org chip. Its sign-in is the device
   sign-in of the operators' identity-provider project:
   `POST /v1/auth/operator/device` starts it, the console shows the
   code and the link the start answers, and it polls
   `POST /v1/auth/operator/device/token` with the device code and the
   one `permission` it asks for until the person confirms them there.
   The confirmed poll answers the operator token, the console's bearer,
   at the permission the poll asked for and never wider than the
   person's allowlist entry. The console's sign-in polls for `read`,
   which is enough to investigate. It asks for `write` only when the
   person picks a step that writes, in a sign-in of its own whose poll
   asks for `write`. It keeps that token in memory alone, never in
   session storage, uses it for that one step, and signs it out with
   `POST /v1/auth/logout` once the step answers, as
   `acme-ops work requeue` does.
   The console never takes a sign-in or an auth session of the
   customers' project. When the gate refuses the token, past its hour
   or ended by the project's events, the console signs in again.
3. A second portal works in one tenant at a time, as the portal does:
   no screen past the gate renders before a membership is chosen, and a
   switch clears the query cache and every tenant store and reopens the
   socket before the new tenant's first request. It always reads its
   flags, as the portal does, even when no screen of its own reads one:
   a `src/queries/flags.ts` with the snapshot query of `GET /v1/flags`
   under `flags` in its key factory, and the signed-in shell's read of
   it (the portal's `FlagsSnapshot` in `src/app/routes.tsx`), again on
   focus and on an interval. Its `FlagName` union names the flags its
   own screens read, and a view-model reads one through `useFlag`. With
   none, its `flags.ts` stops at the snapshot: no `FlagName`, `flagOn`,
   or `useFlag`, which come with its first flag. It depends on no flag
   vendor's SDK. The console has no tenant, and so no flags.
4. A command line reads its settings once, at the start of `main`, and
   hands them to the client's constructor; nothing below `main` reads
   the environment. Every call goes through `<name>-client`. A followed
   operation polls at a fixed cadence and exits non-zero on failure.
5. A browser app is done when every environment serves it: its bucket,
   its distribution with its `Content-Security-Policy`, its subdomain,
   and its bundle in the deploy workflows. It calls the API on its own
   origin, as the portal does: the dev server and the distribution
   forward `/v1`, so no request is cross-origin.
6. Add the package to its workspace (`pnpm-workspace.yaml`'s `apps/*`
   already takes a browser app) and install (`pnpm install` or
   `uv sync`). A browser app depends on the client package as
   `workspace:*`, under the name `clients/typescript/package.json`
   gives it. Then run `make openapi`, so the client's types are current
   before the first screen.

## Output

As `../_shared/scaffold-conventions.md` states.
