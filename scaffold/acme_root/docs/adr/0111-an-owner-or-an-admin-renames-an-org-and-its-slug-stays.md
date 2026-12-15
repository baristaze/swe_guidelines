# ADR 0111: An owner or an admin renames an org, and its slug stays

**Status**: accepted (2026-12-15)

## Context

A team's name changes. An org is shown by its name in the chip, in the
list of a person's places, in the sign-in picker, and in the identity
provider's invitation. A product built on the org shows the same name
in its own pages. A name that changes in one of these and not the
others gives the org two names.

An org's deletion asks its owner to type the org's name
([ADR 0042](0042-an-owner-deletes-a-team-org-closed-at-once-and-its-providers-by-the-queue.md)).
The name they type is the one they see.

## Decision

**An owner or an admin renames their org.** `PATCH /v1/orgs/current`
carries the new name. A member and a viewer are refused (`403
not_authorized`). A personal org is renamed as a team org is: its
person owns it. The operation is `TenancyOrgManagerInterface.rename_org`.

**A name is held to what a new org's is.** One rule,
`tenancy.rules.check_org_name`, holds a name at an org's creation and
at every rename: not blank, and at most `MAX_ORG_NAME_LENGTH`
characters. The wire types bound their name fields by the same
constant. A refused name changes nothing.

**The slug and the id stay.** The slug is the org's address, and the
id is what every row carries. Only the name is what people read, so
only the name changes.

**The provider's organization takes the name first.** An org that has
an organization at the identity provider renames it there before it
writes its own row, in the same request. A provider out of reach
refuses the rename (`503`), and both names stay as they were. A rerun
sets the same name again. An org with no organization there calls
nothing: the organization is made under the org's name as it stands,
the first time it is needed.

**A rename is announced like any change.** The row and
`tenancy.org.updated` land in one commit. The channel pushes it to
every socket of the org, and closes none: a rename ends no membership.
The portal reads `me` and the person's places again on the push, so the
chip and the list of places show the new name with no sign-out. A
sign-in reads the places from the server, so its picker shows it too.

**A deletion confirms against the name as it stands.** The typed name
is compared with the org's row as the request reads it. After a
rename, the old name is refused.

## Consequences

- A person in another org hears no push about this one. Their list of
  places shows the new name the next time it is read.
- A product that shows an org by a name of its own reads `OrgView.name`
  instead, and listens for `tenancy.org.updated`.
- The provider's invitation mails sent before a rename carry the name
  the org had then.
