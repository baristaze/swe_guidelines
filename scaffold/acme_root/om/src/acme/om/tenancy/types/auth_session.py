from datetime import datetime
from typing import ClassVar
from uuid import UUID

from acme.om.base import EMPTY_UUID, Identifiable, Trackable
from acme.om.context import CredentialKind, OperatorRole


class AuthSession(Identifiable, Trackable):
    """A login credential or an operator token (no tenant, stored under the
    system scope) or a tenant-scoped session token. Only the hash of the
    token is kept."""

    MANAGER_OWNED_FIELDS: ClassVar[tuple[str, ...]] = (
        "token_hash",
        "expires_at",
        "revoked_at",
        "last_seen_at",
        "operator_role",
        "provider_session_id",
        "proven_email",
    )
    """Every fact of a credential is the manager's: a caller names a session,
    never writes one."""

    identity_id: UUID
    user_id: UUID = EMPTY_UUID  # EMPTY_UUID while the credential carries no tenant
    token_hash: str
    credential_kind: CredentialKind
    expires_at: datetime
    revoked_at: datetime | None = None
    # When the session was last presented, for the idle lifetime; None for a
    # row no request has touched since it was written.
    last_seen_at: datetime | None = None
    # An operator token's one permission; None on every other kind.
    operator_role: OperatorRole | None = None
    # The identity provider's own session in the browser that signed in, when
    # the sign-in left one (AuthKit's, through its hosted page): the sign-out
    # ends it too. Carried from the sign-in to every session exchanged from
    # it. Not a secret, and never on the wire but in the sign-out's answer;
    # None for the customers' device sign-in and the local mint. On a
    # person's operator token, the operators' project's session that minted
    # it, which that project's `session.revoked` event names to end it; None
    # on a token the grant job minted.
    provider_session_id: str | None = None
    # The address the sign-in behind this credential proved, folded: what the
    # provider verified at that sign-in, which is not the identity's own once
    # the person changes their address at the provider. Carried from the
    # sign-in to every session exchanged from it, and never on the wire. None
    # for the local mint and an operator token, which prove no address.
    proven_email: str | None = None
