# ADR 0109: Operators sign in through their own identity-provider project

**Status**: accepted (2026-12-06)

## Context

The operator plane reads every tenant, and writes them for a `write`
entry, so its people need a second factor that a customer's sign-in does
not. The guideline's Gateway puts that factor at the identity provider:
operators sign in through a project that holds operators alone, which
asks the factor at every sign-in, and the app keeps no factor of its own.
An app that enrolls, seals, verifies, and rate-limits its own codes holds
a secret per operator and a key for all of them, and every one of those
steps is a place a defect lets someone in.

## Decision

**Two projects at one provider.** Customers sign in through the Acme
App; operators through Acme Operators, an application in a WorkOS
environment of its own: `operators-staging` serves the local stack and
staging, and `operators-production` serves production. What both
projects do is `IdentityProjectInterface`: the issuer, the device
sign-in, and the check of a delivery's signature. The customers' project
adds the rest; the operators' adds `ensure_user`. The integrations root
answers each (`get_identity_provider`, `get_operator_identity_provider`),
and the twin stands for each, with its own issuer, signing secret, users,
and device sign-ins.

**The provider asks the factor.** The operators' environment is set by
hand, since no API reads or writes these: multi-factor authentication
required, at every sign-in, and enrolled at the first; the email code the
one method, with passwords, single sign-on, and every OAuth provider off,
since a sign-in through single sign-on skips the environment's
requirement; and sign-up off, since the grant job creates every user
there. Its sessions last an hour at most, the life of an operator token:
the maximum session length an hour, and the inactivity timeout no longer.
A device sign-in inside a live session there is let through with no
second factor, so the factor is asked at every sign-in only while no
session outlives a token.
`acme-ops workos-bootstrap --environment operators-<env>` proves the key,
reads the webhook endpoint, and prints the three settings and the two
session bounds as checks.

**The device poll answers the token.** `POST /v1/auth/operator/device`
starts a sign-in at the operators' project, and
`POST /v1/auth/operator/device/token` polls it with the device code and
the one permission asked for. Once the person confirms it, the manager
finds the identity by the issuer and the subject the project answers,
never by an address, and answers an operator token: the permission asked
for, refused with `403` when wider than the entry, expiring within the
hour, stored as its digest, and recording the provider's session that
minted it. A device code of the customers' project is unknown to the
operators' and refused with `401 sign_in_refused`. The plane admits an
operator token alone.

**The grant links the user.** `acme-api grant-operator` finds or creates
the person's user in the operators' project by address, with the
identity's id as its external id, and writes the link
(`identities.operator_issuer`, `operator_subject`, unique together) in
the commit that writes the entry. A customers'-project user with the
same address is never admitted: the sign-in reads the link alone. The
provisioner and the smoke identity never sign in, have no link, and keep
the tokens the grant job mints for them.

**The project's events end tokens.** The operators' environment delivers
to `POST /webhooks/identity/operators`, which checks the signature with
that project's own secret, refuses a bad one with `400`, and queues the
delivery as `operator_identity`. The maintenance worker applies it at
the system scope: `session.revoked` ends the token that session minted,
and `user.deleted` every token of the linked identity. An event whose
issuer is not the operators' project's ends none, so no event of the
customers' project ends an operator token.

**Each credential reaches the processes whose calls use it** (ASY-40).

| Setting | Process | The call that uses it |
|---------|---------|-----------------------|
| `ACME_WORKOS_OPERATORS_CLIENT_ID` | the API | the device sign-in's start and poll, a public client's calls; the issuer the link is read under |
| | the grant task | the issuer the link is written under |
| | the maintenance worker | the issuer an event must name to end a token |
| `ACME_WORKOS_OPERATORS_API_KEY` | the grant task alone | `ensure_user`: the provider's `list_users` and `create_user` |
| `ACME_WORKOS_OPERATORS_WEBHOOK_SECRET` | the API alone | the check of a delivery's signature |

The client id is no secret. The key is the operators' application's own,
in `acme/<env>/workos_operators_api_key`, and reaches no serving process.

**The app keeps no factor.** The enrolment and verification routes, the
route that minted a token from a verified sign-in, the sealed factor
secrets and the key they were sealed under, the guard against a code's
reuse, and the per-address delay table go. This release's migration
clears every sealed secret and every delay row. The columns and the
table it leaves stay declared and unmapped, and a later release drops
them, so the release before can still run on the new schema
([ADR 0038](0038-a-dead-column-leaves-the-mapping-before-the-table.md)).

## Consequences

- No entry written before this release links a user in the operators'
  project, so every operator is granted again, once, after its deploy
  (`docs/runbooks/operator.md`).
- A lost second factor is reset at the provider, by whoever administers
  the operators' environment. The app holds nothing to reset.
- Without the client id, every operator's sign-in answers `503`. Without
  the key, every person's grant is refused as unavailable. Without the
  signing secret, every delivery to the operators' route is refused.
- The operators' project's own session in the browser lasts an hour at
  most, as the token it answers does, so a person asked for a token an
  hour after the last answers the second factor again.
