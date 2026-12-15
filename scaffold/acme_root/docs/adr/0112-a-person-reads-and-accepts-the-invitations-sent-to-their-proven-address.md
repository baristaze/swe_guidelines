# ADR 0112: A person reads and accepts the invitations sent to their proven address

**Status**: accepted (2026-12-15)

## Context

An invitation is accepted by signing in through the link its email
carries ([ADR 0028](0028-sign-in-is-the-identity-providers.md)). A person
who signed up before they opened the email, or who lost it, holds no
place but their personal org and has no way into the org that asked for
them. The guideline's Auth gives a signed-in person two calls of their
own for this, at the identity stage: the open invitations sent to the
address their sign-in proved, and accepting one.

Both cross a wall. The person holds no place in the org that invited
them, so no tenant's context answers the read, and the read must never
answer an invitation sent to someone else.

## Decision

**The proven address is the identity's link to the provider.** A sign-in
writes an identity's issuer and subject only with an address the
provider verified. So an identity that holds both holds a proven
address, and one that holds neither does not: the seeding, the operator
plane, and the local mint make an identity by an address alone. Such an
identity lists no invitation and accepts none, until the person signs in
through the provider. The address is read off the identity's row, never
taken from the request.

**The reads cross tenants by the address, in the system scope.**
`read_open_invitations_by_email` and `read_invitation_by_email` run as
the identity's other reads across tenants do: in the system scope, on
the system login, with the folded address in the statement. The
statement is the fence, and the contract suite holds it in both impls.
`ix_invitations_email` serves the read, since every other index on the
address leads with the tenant.

**One accept.** `accept_invitation` lands the membership through the
accept a sign-in through the link runs: `add_member_to`, with the
invitation's role, recorded as the inviter's, and the invitation
accepted in the same commit. A system that wires a member's gate
([ADR 0097](0097-a-purge-across-tenants-acts-in-a-tenant-and-a-new-member-passes-a-gate.md))
wires it once, for both. The answer is the place, which the exchange
enters.

**The invitation is the accept's key.** The route carries no
Idempotency-Key. An invitation is accepted once, and accepting it again
answers the place it made and writes nothing. One sent to another
address is `404 not_found`, whatever its state. A revoked or expired one
is `409 invitation_closed`.

**The provider's link is revoked after.** The provider still holds the
invitation as pending, and would refuse a later invitation of the same
address to the same organization. So the accept revokes it there once
the membership has landed. A provider that cannot answer is logged, and
its invitation expires on its own.

**The list names the org and the inviter, and nothing else.** A person
deciding whether to join needs the org's name, the role, and who asked:
the inviter's name and address as that org holds them. No other row of
the org is read.

## Consequences

A person with a pending invitation can be shown it at their first
sign-in. The scaffold ships the two routes, `GET /v1/auth/invitations`
and `POST /v1/auth/invitations/{invitation_id}/accept`, and no portal
screen for them.

A person who changed their address at the provider keeps the identity
and the address they had, so they read the invitations sent to the old
address until someone else proves it.

Declining an invitation is not a call. The person leaves it, and it
expires.
