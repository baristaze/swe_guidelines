# Changelog

The latest release is listed here; every release's notes, older ones
included, stay on its GitHub release. Releases are tagged
`vMAJOR.MINOR.PATCH`; see `CONTRIBUTING.md` for what bumps which
number.

## 0.66.0 (2026-12-06)

Operators sign in through an identity-provider project that holds
operators alone, and the app keeps no second factor of its own. A
process holds only the credentials its work uses, and a custodian
service may hold one whose reach is wide. Minor, with one reversal: the
app's own second factor for operators and its wrong-code delay go.

To move, each environment adds the operators' identity-provider
application (`docs/runbooks/providers/workos.md`): its client id
(`workos_operators_client_id`), its API key and its webhook signing
secret in the secret store, and its session bounds, an hour of length
and an hour of inactivity, set by hand. After the deploy, every
operator is granted again, once (`acme-api grant-operator`).

### Fixed

- The benchmark image's base, `python:3.14-slim`, names no Debian
  codename, as the scaffold's images do, so it takes the Debian the
  Python image takes. Its tag held it on Debian 12, which left full
  security support.

### Added

- **A process holds only the credentials its work uses** (Infrastructure,
  Secrets), held by lens ASY-40: what a broken process can do is what it
  holds. The scaffold already places each credential this way.
- **Custodian Services** in The Network Layer, `optional`, held by lens
  NET-38: a service split off for authority, not load, that holds one
  outside credential whose reach is far wider than its callers' use, and
  no other outside one beyond what every process boots with. It reads
  the tenant's account at the provider under the tenant its internal
  credential names, never from an argument. NET-02 and NET-03 name a
  custodian as no breach of theirs.
- **The operators' identity-provider project**, in the scaffold (ADR
  0109). An operator signs in by its device sign-in
  (`/v1/auth/operator/device`, `/v1/auth/operator/device/token`), with
  its second factor at every sign-in, and is found by issuer and
  subject, never by email. The token carries the permission asked, never
  wider than the allowlist entry, for an hour at most. `acme-api
  grant-operator` creates the operator's user there and links it with
  the entry; its API key reaches the grant task alone.
  `/webhooks/identity/operators` checks that project's signing secret,
  and the worker ends the tokens a revoked session or a deleted user
  held. `acme-ops workos-bootstrap` takes `operators-staging` and
  `operators-production`.

### Changed

- The Gateway: the operator plane admits an operator token alone, and a
  person's comes from the device sign-in of the operators' own
  identity-provider project, with single sign-on, OAuth, and sign-up off
  there and its sessions ending within the hour. Customers and operators
  no longer share one user list and one second-factor policy. OPS-07 and
  CTX-38 follow; CTX-20, CTX-28, DEL-16, and DEL-48 point at them.
- `arch-scaffold-app`: the operator console signs in through that device
  sign-in, `read` first and `write` per step, never through the
  customers' project.

### Removed

- The app's own second factor for operators, a reversal: TOTP enrolment
  and its check (`/v1/admin/me/totp`, `/v1/admin/me/totp/confirm`,
  `/v1/auth/second-factor`), the minting of a token from a sign-in
  (`POST /v1/admin/me/tokens`), the sealed TOTP secrets, and their key
  (`ACME_TOTP_ENCRYPTION_KEY`). The migration clears the secrets; their
  columns drop a release later (ADR 0038).
- The wrong-code delay, a reversal, with `ACME_SIGN_IN_FREE_FAILURES`
  and `ACME_SIGN_IN_DELAY_*`. CTX-36 drops it. The migration empties its
  table, which drops a release later.
