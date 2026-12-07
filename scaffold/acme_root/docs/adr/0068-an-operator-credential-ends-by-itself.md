# ADR 0068: An operator credential ends by itself

**Status**: accepted (2026-09-28)

## Context

One credential reaches the operator plane: an operator token. It is a
`auth_sessions` row of kind `operator_token` under the system scope, lives an
hour at most, and carries one permission (CTX-38, "The Gateway").

An operator credential should be short-lived, carry one permission, be
named, and end by itself, one at a time. A leaked token must end before
its hour without disabling its whole operator. No sign-in may stand
beside the token, with the entry's whole grant and every tenant the
person is in.

## Decision

**A person's sign-in answers one operator token and nothing else.** The
poll of the operators' device sign-in answers the token, with the
permission asked for and never wider than the entry
([ADR 0109](0109-operators-sign-in-through-their-own-identity-project.md)).
`admit_operator` admits a token alone, so every read and every write on
the plane is a token's, and any other credential is `401`.

**The token keeps its hour, never minutes**: a skill runs longer than
five minutes, and a person would mint all day. The revoke ends a token
sooner.

**The device code is the poll's key.** The poll that finds the sign-in
confirmed uses the code up at the provider, so a second poll with it is
`401`, and no retry can land a second token. Like a tenant's exchange
([ADR 0037](0037-a-sign-in-is-exchanged-once.md)), the route takes no
`Idempotency-Key` and answers `200`, not `201`. An operator's run leaves
one live credential: the token.

**An operator lists and revokes their own tokens.** `GET
/v1/admin/me/tokens` pages the caller's live tokens, newest first, the
grant job's for that identity among them, and never a secret. `DELETE
/v1/admin/me/tokens/{id}` stamps `revoked_at` and `updated_by`, as
`revoke_auth_session` does, and logs the operator, the token, and the
credential that ended it. The next request with that token is `401
operator token revoked`, and a second revoke answers the first one's
row. Both take `OperatorPermission.READ`, which every token carries, so
a `read` token ends its siblings and itself. The sign-in answers the
token's `id`, which `acme-ops token --list` and `--revoke <id>` use.

**Another operator's token is `404`.** The guideline's roles give no
operator the others' credentials. The allowlist is the grant job's alone
([ADR 0018](0018-the-operator-allowlist-carries-a-role.md)), and so is
ending another identity's credentials: its disable. A `write` entry
writes tenants' rows, not operators'.

**Sign-out ends the credential presented, whichever it is**, as the
guideline's `sign_out(ictx)` ends "the credential the identity stage
came from" ("The Operator Context"). `POST /v1/auth/logout` takes the
identity stage. An auth session ends and is announced under its tenant. A
sign-in ends at the picker. An operator token ends: that is the
operator's sign-out, and `acme-ops work requeue` signs its `write` token
out once its one call is made. An API key never proves an identity, so
it has no sign-out: `401`.

**Disabling an operator ends its credentials.** The grant job's disable
clears the entry and, in the same commit, ends every live operator token
the identity holds. A grant made again revives none of them. The
person's auth sessions and sign-ins are theirs, not the operator's, and
stand.

No operator credential holds a socket: `TICKET_CREDENTIALS` is the
auth session and the API key. So an operator's revocation needs no bus
message and no recheck, since every request reads the row.

## Consequences

- The traffic generator and the smoke test present the grant job's
  tokens, and `acme-ops token` and `work requeue` sign in once for each
  token.
- A client that lost the poll's answer signs in again, and revokes the
  lost token by its id from the list.
- An operator who needs a `read` token and a `write` one signs in twice,
  as ADR 0037 says of an operator who needs the plane and a tenant.
- A leaked machine token, the provisioner's or the smoke identity's, is
  ended by presenting it to the sign-out, or for good by the grant job's
  disable. A grant and a mint then issue a fresh one.
