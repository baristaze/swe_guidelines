# Changelog

The latest release is listed here; every release's notes, older ones
included, stay on its GitHub release. Releases are tagged
`vMAJOR.MINOR.PATCH`; see `CONTRIBUTING.md` for what bumps which
number.

## 0.69.0 (2026-12-15)

A signed-in person reads the invitations sent to the address their
sign-in proved, in any org, and accepts one without the email's link.
Minor: the Auth section gains the two calls, and Records of Decisions
gains the rule a copy numbers its own decisions by.

To move, a copy applies migration `202612151500` on its core chain: a
`proven_email` column on `core.auth_sessions` and an index on the
invited address. A session issued before the move proves no address,
and reads and accepts no invitation until its person signs in again. A
copy that wants its CI's pulls signed in sets the repository variable
`DOCKERHUB_USERNAME` and the secret `DOCKERHUB_TOKEN`; without them its
jobs pull anonymously, as before.

### Added

- **A person reads and accepts their invitations, signed in** (#319).
  Two calls at the identity stage: one lists the open invitations sent
  to the address the caller's sign-in proved, across orgs, and one
  accepts one of them through `add_member_to`, in one commit with the
  invitation. The address is the one the provider verified at the
  sign-in behind the calling credential, kept on the auth session,
  never the one the identity was made with. An API key, an operator
  token, and a credential that proves no address are refused. ADR 0112
  records the decision.
- **A copy numbers its decisions from the first thousand above the
  highest its scaffold holds** (#314). Records of Decisions, DEL-23,
  the scaffold's `docs/adr/README.md`, and `docs/adopting.md` state the
  one rule: a copy of this scaffold starts at 1001, as before, and a
  copy of a scaffold that already holds decisions above 1000 starts at
  2001. `arch-scaffold-new` derives the first number from the copy's
  `docs/adr/`, and `arch-deviate` reads the scaffold's records from the
  copy's `scaffold` branch.
- **Every repeat of a `vm` benchmark run starts on a clone** (#318). A
  `vm` runtime config may name `clone`, `start`, `delete`, and a
  `machine` prefix: each repeat clones a stopped template, works in the
  clone, and deletes it when the repeat ends. The Lima config clones
  `swe-benchmark-template`, a machine made once and left stopped; a
  machine earlier runs worked in is never the template.
- **CI signs in to Docker Hub for a job's pulls alone** (#316). Each
  workflow job that pulls an image, here and in the scaffold's own
  workflows, signs in, pulls the images its later steps start, and
  signs out before any step that installs a package or runs the
  repository's code. With the variable or the secret unset, the three
  steps are skipped.

### Changed

- **An accept and a revoke write only while the invitation is pending**
  (#319). The one that comes second answers 409 and writes nothing, so
  a membership never outlives the revoke of its invitation.
- **The release workflow moves `release` with a deploy key, behind the
  approval** (#315). Its `publish` job declares the `human-approval`
  environment, and reads the key only there. A run refuses before
  anything is published while that environment has no required
  reviewer. `CONTRIBUTING.md` names the two rulesets that hold the
  branch.
- **The python tools and the actions move** (#297, #312): uv 0.13.13,
  pytest 9.2.0, pyyaml 6.0.4, ruff 0.17.6, and mypy 2.4.1, and two
  pinned actions.

### Fixed

- **The storage-bound tests warm their connections before the step
  they time** (#320), so a slow first connection no longer fails a
  timing bound.
- **The checker's first-read rule states its loop case as one
  condition** (#313), as ruff 0.17.6 asks.
- **The scaffold's storage pool test is formatted as its format check
  asks** (#321), so `make format-check` passes in `scaffold/acme_root/`
  itself.
