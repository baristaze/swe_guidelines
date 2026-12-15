# Acme

Acme is the domain-agnostic core of a multi-tenant system, in the shape
the Software Design and Architecture Guidelines prescribe
([the pin](specs/architecture.md)). It holds what every product needs
before its first domain screen, and [what Acme is made of](om/README.md)
names each part. A product renames it and builds its domain on top.

## Quick start

Requirements: uv, Node (see `.nvmrc`), and Docker. `make setup`
installs pnpm, at the version `package.json` names, when it is missing.

```bash
make up       # the whole stack in containers, migrated and seeded; prints the URLs
make stop     # pause it: the ports free up, the containers and the data stay
make start    # resume it, with no build, migration, or seed; `make up` on a new tree
make down     # remove the containers; the data stays
make reset    # wipe the data and the containers, then `make up`
make urls     # print the URLs and the sign-ins again
```

`make up` ends by printing every local URL and the seeded people, and
`make urls` prints them again. Each seeded person is a plus-address of
your `SEED_EMAIL` (set it in `.env`; git's `user.email` otherwise), and
signs in at `/login` through WorkOS, as anyone does, once
`ACME_WORKOS_API_KEY` is set. [The local stack](deployment/local/README.md#ports)
has every port, each a knob in `.env.example`: set it in `.env` when a
port is taken.

## Set up and check

```bash
make setup             # Python and TypeScript dependencies
make infra-up          # Postgres (one per database role), Valkey, ElasticMQ, and MinIO alone
make migrate           # the database logins, then every role's migration chain
make seed              # the two orgs, their people, and the local operators
make check             # lint, format, types, arch-check, unit tests
make migrate-check     # every role's ORM metadata against the migrated schema
make test-integration  # the storage contracts over Postgres
```

`make help` lists every target and what it does.

CI runs the same gates on every pull request
(`.github/workflows/ci.yml`). Its jobs pull the stack's images and the
images' bases from Docker Hub, which limits anonymous pulls by the
runner's address, and a refused pull fails the job. Set a repository
variable, `DOCKERHUB_USERNAME`, and a repository secret,
`DOCKERHUB_TOKEN`: an access token of that account with the scope
Docker Hub calls "Public Repo Read-only", the narrowest that pulls a
public image. Every job that pulls an image then signs in first, in
`ci.yml` and in `deploy-staging.yml`:

```bash
gh variable set DOCKERHUB_USERNAME
gh secret set DOCKERHUB_TOKEN
```

Each such job signs in, pulls its images, and signs out before any step
runs the repository's code, so no package the job installs runs beside
the token. The username is a variable because GitHub masks a secret's
value in every log and drops a job output that holds it: a copy whose
Docker Hub account carries the copy's name would lose the image names
its deploy passes from job to job.

A copy without the two skips the sign-in and pulls anonymously, as a
fork's pull request always does. On a Dependabot pull request GitHub
fills the secrets from Dependabot's own and passes none of the
repository's, so set the token there as well
(`gh secret set --app dependabot DOCKERHUB_TOKEN`). GitHub's
documentation names that swap for secrets alone: the variable is the
repository's on that run too.

`scripts/dev.sh` runs the processes on the host with hot reload. A
variable exported in the shell wins over `.env`, so a second checkout
points all eight database URLs at a database of its own: the four
shared `ACME_DATABASE_*` URLs and the four `ACME_DATABASE_URL_<ROLE>`,
since a role's own URL wins.
[deployment/local/README.md](deployment/local/README.md) works on one
service at a time.

## Deploy and operate

`main` is staging and `release` is production. A merge to `main`
deploys staging. A person fast-forwards `release` and approves the
production plan. [The deploy runbook](docs/runbooks/deploy.md) has the
steps and the rollback. A deployed environment has no seed: a person
signs in through WorkOS, and a first sign-in is the sign-up.

Each operational task is a skill a person runs with an agent, and the
credential the skill holds is its boundary. [ops/README.md](ops/README.md)
names the roles, the skills, and the audits.
[The runbooks](docs/runbooks/README.md) hold the procedures a person
follows by hand.

## Layout

- `libs/`: the leaf distributions any other may import.
  [timing/](libs/timing/README.md) is the wait between attempts every
  loop and client shares.
- [om/](om/README.md): the object model: namespaces, storage, migrations.
- [infra/](infra/README.md): the capabilities the system asks for and
  never implements itself, each with its twin.
- [integrations/](integrations/README.md): the outside providers, their
  twins, and the webhook check.
- `services/`, `workers/`, and `apps/`: one folder per service, worker,
  and client app, each with its README. The API is
  [services/api/](services/api/README.md), the work queue's worker
  [workers/maintenance/](workers/maintenance/README.md), and the shell
  every screen sits in [apps/portal/](apps/portal/README.md).
- `clients/`: [openapi/](clients/openapi/), each namespace's committed API
  document; [typescript/](clients/typescript/README.md), the one client every
  browser app imports; and [python/](clients/python/README.md), the one Python
  client.
- [deployment/](deployment/README.md): compose, images, and Terraform.
- [ops/](ops/README.md): the operators' package, skills, and stress scenarios.
- `docs/`: [adr/](docs/adr/README.md), the decisions, and
  [runbooks/](docs/runbooks/README.md);
  [specs/architecture.md](specs/architecture.md) pins the guideline and
  lists the deviations.
- [llms.txt](llms.txt): the knowledge map, each document by the reader
  it serves.
