# Changelog

The latest release is listed here; every release's notes, older ones
included, stay on its GitHub release. Releases are tagged
`vMAJOR.MINOR.PATCH`; see `CONTRIBUTING.md` for what bumps which
number.

## 0.67.0 (2026-12-11)

A tunable number has one home, and every other place reads it there.
Where the identity provider's twin runs, a browser signs in through the
twin's own page. Minor: a rule is added, and one is sharpened.

To move, a copy whose settings give a numeric default that repeats the
options field it fills reads it from that field (`option_default`), as
CON-07 now refuses the repeat. A copy that runs the twin locally sets
`ACME_IDENTITY_PROVIDER=twin` in `.env`, and `make up` takes it.

### Added

- **A tunable number has one home** (Configuration), held by lens
  CON-07: every other place reads it there. `arch-check` CON-07 refuses
  a setting whose numeric default repeats the options field it fills.
  In the scaffold, a setting that overrides an options field reads its
  default from that class (`option_default`) and keeps its bounds; the
  change event retention's 90 days moves into `ChangeEventsOptions`;
  the portal's deletion lines read `GET /v1/retention`, the tenancy
  retention and the backup retention the environment module sets; and
  tests hold the numbers `.env.example` shows to their defaults.
- **The twin's sign-in page**, in the scaffold (ADR 0110). With
  `ACME_IDENTITY_PROVIDER=twin` on a local or test stack, the portal's
  sign-in leads to `/v1/identity-twin/authorize` on the API's own
  origin, outside `/v1/auth`. It asks for an address, issues a code
  bound to the sign-in's PKCE challenge and state, once, and the
  portal's real callback finishes the sign-in. The twin's sign-out has
  a page too. Elsewhere the pages answer `404`, and a deployed stack
  still refuses the twin.

### Changed

- The sign-in text, Twins for External Services, and CTX-28 name the
  twin's page as the provider's stand-in on a local or test stack; every
  route under `/v1/auth` still takes the provider's code (ADR 0104).
- The stack `make up` runs takes the identity provider from `.env`,
  WorkOS by default.
- The benchmark runtime's image is `python:3.15-slim`, and CI's
  `astral-sh/setup-uv` is 10.4.0.
