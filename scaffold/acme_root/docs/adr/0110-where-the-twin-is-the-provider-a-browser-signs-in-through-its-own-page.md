# ADR 0110: Where the twin is the provider, a browser signs in through its own page

**Status**: accepted (2026-12-11)

## Context

Every stack signs a person in through the identity provider, the local
one through WorkOS's Staging environment
([ADR 0104](0104-the-local-stack-signs-in-through-the-provider-and-machines-through-a-local-mint.md)).
A copy whose identity application does not exist yet has no key, so
nobody signs in to it on a local machine: a sign-in answers `503`. The
twin stands for the provider in the tests, where a helper has it issue a
code. A browser has no such helper. A browser check of a local stack,
and a person trying a copy before its key exists, both need a sign-in
that runs without the provider.

## Decision

**The twin's sign-in is a page of its own.** With
`ACME_IDENTITY_PROVIDER=twin`, the start answers
`/v1/identity-twin/authorize`: a path on the API's own origin, which the
browser resolves as it resolves every call the portal makes. The page
asks for an address. It issues a code bound to the sign-in's PKCE
challenge, and sends the browser back to the redirect with the sign-in's
state. The portal's callback finishes the sign-in through
`/v1/auth/callback`, as it does with the provider.

**It answers the sign-in the API started, once.** The twin keeps each
sign-in the start began, by its state, with its redirect and its
challenge. The page refuses a state no sign-in waits under, and an
address that names another redirect or another challenge. A sign-in it
answered is spent. So the redirect is one the start checked against
`ACME_SIGN_IN_REDIRECT_URIS`, and the code is good for that sign-in
alone: only the verifier its tab kept redeems it.

**The sign-out has a page too.** With the twin, a sign-out answers
`/v1/identity-twin/logout` for the twin's session. The page ends that
session and sends the browser back to the return the sign-out checked,
whatever its own address says. A session no sign-out named is refused.

**The pages exist only where the twin runs.** The API mounts them when
the customers' identity provider is the twin and `ACME_ENVIRONMENT` is
`local` or `test`. With any other provider, or in any other environment,
they answer `404` as a route that does not exist does. Before that, the
integrations root refuses the twin at boot in a deployed environment.
The pages belong to no namespace's OpenAPI document.

**`/v1/auth` stays as it is.** Every route under it that answers a login
or a session takes the provider's code, a device the person confirmed,
or a login made from one of those (ADR 0104). The twin's page is the
provider's stand-in, outside `/v1/auth`, and its code is the provider's.

## Consequences

On a local stack with `ACME_IDENTITY_PROVIDER=twin`, whoever reaches the
twin's page signs in as the address they type. That is why the page
exists nowhere a deployed environment reaches. The local stack's
default provider is WorkOS, so once the key exists a developer sees the
real sign-in. The provider is `.env`'s on either way a local stack runs:
the API on the host, and the API and worker containers `make up` runs,
whose environment is `local` and whose portal forwards `/v1` to the API.

The twin lives in the API's process. Its sign-ins, codes, and sessions
are held in memory, so a restart ends them, and a sign-in started
before it starts again. The local stack runs one API process.

The device sign-in and the admin portal's link have no twin page: on
the twin, a person signs in through the portal.
