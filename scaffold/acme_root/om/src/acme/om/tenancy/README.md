# Tenancy

The org, the people in it, the credentials they hold, and the operator
plane. This is one of the kinds of thing
[Acme is made of](../../../../README.md).

## What it holds

- **Org**: a name, a slug unique among living orgs, and a kind,
  personal or team. Each identity has exactly one personal org. An org
  that invites people or sets up single sign-on also has an
  organization at the identity provider, made the first time it is
  needed.
- **Identity**: one person across every org: a verified email, the
  provider's issuer and subject, a time zone, and, for an operator, a
  role on the allowlist (`read`, or `write`, which includes read).
- **User**: the identity inside one org, with the name the org sees.
- **Membership**: the user's place in the org, with a role.
- **Invitation**: an email, a role, who asked, and whether it is
  pending, accepted, or revoked.
- **Sign-in** and **auth session**: a sign-in proves the person and lists
  their orgs; it is exchanged once for an auth session in one org. An auth session
  lasts 30 days, or 14 idle.
- **API key**, **socket ticket**, and **operator token**: each stored
  as a digest, never in the clear.
- **System size**: the count of orgs, users, and the day's change events the
  sweep keeps for the operator plane.

## What can happen

- **Sign in** through the identity provider's hosted page, or its device
  flow for the CLI, on every stack. A first sign-in is the sign-up: the
  identity, its personal org, its user, and the owner membership land
  together. The local mint, a command on a local database and never a
  route, makes a login for the machines that drive a local stack.
- **Exchange and switch.** A sign-in becomes an auth session in one org. An
  auth session presented to the exchange is a switch, and ends in the same
  write. The new auth session keeps its deadline: only a sign-in starts the
  30 days.
- **Sign out.** The credential presented ends. A hosted-page auth session
  also ends the provider's session in that browser.
- **Find my invitations.** A signed-in person lists the open
  invitations sent to the address their sign-in proved, in any org, each
  with its org's name, its role, and who invited them, and accepts one
  with no link. The membership lands as a sign-in through the link lands
  it. A login the local mint made proves no address, and lists none.
- **Manage an org**: create a team org, invite, change a role, remove a
  member, set up single sign-on, list and revoke auth sessions and API keys.
- **Delete.** An owner deletes a team org, and a person deletes their
  account. Each closes at once for everyone it touches; the provider's
  side goes through the work queue.
- **Operate.** The grant job puts an identity on the allowlist and links
  it to its user in the operators' identity-provider project. An operator
  signs in through that project's device sign-in, which answers a token,
  and reads or writes across orgs with it. The project's events end the
  tokens its revoked sessions and deleted users minted.
- **Sweep.** Removed members, ended credentials, and closed
  invitations are purged after their retention.

## The rules

- **The role ladder.** Viewer reads. Member also writes and manages
  their own keys. Admin and owner also manage members. Nothing a person
  issues ranks above the issuer, and the service role is no rung of it.
- **A key never mints a key.** Only an auth session creates an API key.
- **A sign-in is exchanged once**
  ([ADR 0037](../../../../../docs/adr/0037-a-sign-in-is-exchanged-once.md)).
- **An address is one address in any case**
  ([ADR 0072](../../../../../docs/adr/0072-an-address-is-one-address-in-any-case.md)).
- **A personal org stays its person's.** Its person is never removed
  from it, never changes role in it, and it goes only with the account.
- **The operator plane reads and writes with a token.** It admits an
  operator token alone
  ([ADR 0068](../../../../../docs/adr/0068-an-operator-credential-ends-by-itself.md)).
- **Operators sign in apart.** The operators' project holds operators
  alone and asks its second factor at every sign-in; it finds an
  operator by its issuer and subject, never by an address
  ([ADR 0109](../../../../../docs/adr/0109-operators-sign-in-through-their-own-identity-project.md)).
- **Another org's things do not exist.** A user, a membership, or a key
  of another org is answered as one that never existed.
- **Change events carry ids.** A change about a person names ids, never an
  email or a name, so erasing the person erases them.
- **An integration acts as a proven member, or as nobody.** It names a
  person by an address its provider vouches is theirs, never one they
  typed there, and that address counts once the person's sign-in
  through the identity provider has proven it
  ([ADR 0090](../../../../../docs/adr/0090-an-integration-acts-as-the-member-its-proven-address-names.md)).
- **A new member passes the org's gate.** Every path that adds a member
  lands through one create, which asks the org's gate, where a system
  bounds who may join, once the person is new to the org. A refusal
  writes nothing, and the gate's rows ride the add's commit
  ([ADR 0097](../../../../../docs/adr/0097-a-purge-across-tenants-acts-in-a-tenant-and-a-new-member-passes-a-gate.md)).

## How another namespace composes it

Tenancy mints the context every other manager takes. A request's
credential becomes a `TenantContext` through `authenticate`, and a claimed
work item's through `service_context`, on the service role with the
person who asked as its attribution. An integration's call that acts
for a person gets theirs through `member_context`, with their own role.
A manager checks what it needs with `ctx.require(permission)`, and
never reads tenancy's tables.

The tenancy manager keeps those transitions, the seeding, the grant
job, and the sweep. Its other duties are delegates, each an interface
of its own reached through the manager: `tenancy.sign_in`,
`tenancy.org`, `tenancy.members`, and `tenancy.credentials`.

When an org is deleted, the sweep calls each namespace's
`purge_tenant` once the org is past its retention, and tenancy marks
the org purged when nothing is left. A new namespace adds its purge to
the worker's map. A purge across tenants that must act in the tenant of
a row it found takes the pass's context for that tenant from
`sweep_context`; a tenant marked purged has none.
