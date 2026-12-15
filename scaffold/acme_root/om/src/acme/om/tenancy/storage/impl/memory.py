from collections.abc import Callable, Iterable
from datetime import datetime
from uuid import UUID

from acme.om.base import EMPTY_UUID
from acme.om.context import CredentialKind, Role
from acme.om.exceptions import Conflict, InvitationClosed, NotFound, UniqueKeyTaken
from acme.om.idempotency.storage import AttemptFenceInterface
from acme.om.outbox.storage import OutboxLandingInterface
from acme.om.outbox.types.row import OutboxRow
from acme.om.storage.impl.memory_base import HasId, MemoryStorageBase, MemoryTable
from acme.om.tenancy.rules import email_digest as digest_of
from acme.om.tenancy.rules import fold_email, is_after_in_id_order, is_after_newest_first
from acme.om.tenancy.storage import TenancyStorageInterface
from acme.om.tenancy.types.api_key import ApiKey
from acme.om.tenancy.types.auth_session import AuthSession
from acme.om.tenancy.types.identity import Identity
from acme.om.tenancy.types.invitation import Invitation, InvitationState, ReceivedInvitation
from acme.om.tenancy.types.issued import OrgMembership
from acme.om.tenancy.types.membership import Membership
from acme.om.tenancy.types.org import Org
from acme.om.tenancy.types.size import SystemSize
from acme.om.tenancy.types.socket_ticket import SocketTicket
from acme.om.tenancy.types.user import User


class TenancyStorageMemoryImpl(MemoryStorageBase, TenancyStorageInterface):
    def __init__(
        self,
        outbox: OutboxLandingInterface | None = None,
        markers: AttemptFenceInterface | None = None,
    ) -> None:
        super().__init__(outbox)
        self._markers = markers
        self._identities: dict[UUID, Identity] = {}
        self._orgs: MemoryTable[Org] = {}
        self._users: MemoryTable[User] = {}
        self._memberships: MemoryTable[Membership] = {}
        self._auth_sessions: MemoryTable[AuthSession] = {}
        self._api_keys: MemoryTable[ApiKey] = {}
        self._socket_tickets: MemoryTable[SocketTicket] = {}
        self._invitations: MemoryTable[Invitation] = {}
        self._system_size: SystemSize | None = None

    @staticmethod
    def _require_free[E: HasId](
        rows: Iterable[E], entity: E, taken_by: Callable[[E], bool], key: str
    ) -> None:
        """The memory twin of a unique index: refuses the write when another row
        (never the entity's own, so an update by copy passes) holds the key."""
        for other in rows:
            if other.id != entity.id and taken_by(other):
                raise UniqueKeyTaken(f"{key} is taken")

    async def read_identity(self, identity_id: UUID) -> Identity | None:
        return self._identities.get(identity_id)

    async def read_identity_by_email_digest(self, email_digest: str) -> Identity | None:
        return next(
            (i for i in self._identities.values() if digest_of(i.email) == email_digest),
            None,
        )

    async def read_identity_by_issuer_subject(self, issuer: str, subject: str) -> Identity | None:
        return next(
            (i for i in self._identities.values() if i.issuer == issuer and i.subject == subject),
            None,
        )

    async def read_identity_by_operator_subject(self, issuer: str, subject: str) -> Identity | None:
        return next(
            (
                i
                for i in self._identities.values()
                if i.operator_issuer == issuer and i.operator_subject == subject
            ),
            None,
        )

    async def end_operator_tokens(
        self,
        at: datetime,
        *,
        identity_id: UUID | None = None,
        provider_session_id: str | None = None,
    ) -> int:
        if (identity_id is None) == (provider_session_id is None):
            raise ValueError("an identity or a provider session, and not both")
        async with self._lock:
            ended = [
                session
                for session in self._rows(self._auth_sessions, EMPTY_UUID)
                if session.credential_kind is CredentialKind.OPERATOR_TOKEN
                and session.revoked_at is None
                and session.expires_at > at
                and (
                    session.identity_id == identity_id
                    if identity_id is not None
                    else session.provider_session_id == provider_session_id
                )
            ]
            for session in ended:
                self._put(
                    self._auth_sessions,
                    EMPTY_UUID,
                    session.model_copy(
                        update={"revoked_at": at, "updated_at": at, "updated_by": EMPTY_UUID}
                    ),
                )
            return len(ended)

    async def write_identity(
        self, identity: Identity, outbox_rows: tuple[OutboxRow, ...] = ()
    ) -> None:
        async with self._lock:
            self._require_email_free(identity)
            self._land(EMPTY_UUID, outbox_rows)
            self._identities[identity.id] = identity

    async def disable_operator(
        self, identity: Identity, outbox_rows: tuple[OutboxRow, ...], at: datetime
    ) -> int:
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            if identity.id not in self._identities:
                raise NotFound(f"identity {identity.id} not found")
            ended = [
                session
                for session in self._rows(self._auth_sessions, EMPTY_UUID)
                if session.identity_id == identity.id
                and session.revoked_at is None
                and session.expires_at > at
                and session.credential_kind is CredentialKind.OPERATOR_TOKEN
            ]
            self._land(EMPTY_UUID, outbox_rows)
            self._identities[identity.id] = identity
            for session in ended:
                self._put(
                    self._auth_sessions,
                    EMPTY_UUID,
                    session.model_copy(
                        update={"revoked_at": at, "updated_at": at, "updated_by": EMPTY_UUID}
                    ),
                )
            return len(ended)

    async def _update_identity(
        self, identity_id: UUID, when: Callable[[Identity], bool], **values: object
    ) -> bool:
        """The twin of one conditional UPDATE on an identity."""
        async with self._lock:
            identity = self._identities.get(identity_id)
            if identity is None or not when(identity):
                return False
            self._identities[identity_id] = identity.model_copy(update=values)
            return True

    async def write_time_zone(self, identity_id: UUID, time_zone: str, at: datetime) -> bool:
        return await self._update_identity(
            identity_id, lambda _: True, time_zone=time_zone, updated_at=at
        )

    def _require_email_free(self, identity: Identity) -> None:
        self._require_free(
            self._identities.values(),
            identity,
            lambda other: digest_of(other.email) == digest_of(identity.email),
            "uq_identities_email_digest",
        )
        # uq_identities_issuer_subject: one identity per subject of an issuer.
        if identity.subject is not None:
            self._require_free(
                self._identities.values(),
                identity,
                lambda other: other.issuer == identity.issuer and other.subject == identity.subject,
                "uq_identities_issuer_subject",
            )
        # uq_identities_operator_issuer_subject: one identity per user of the
        # operators' project.
        if identity.operator_subject is not None:
            self._require_free(
                self._identities.values(),
                identity,
                lambda other: (
                    other.operator_issuer == identity.operator_issuer
                    and other.operator_subject == identity.operator_subject
                ),
                "uq_identities_operator_issuer_subject",
            )

    async def read_org(self, org_id: UUID) -> Org | None:
        return self._get(self._orgs, org_id, org_id)

    async def read_org_by_slug(self, slug: str) -> Org | None:
        return next(
            (org for _, org in self._orgs.values() if org.slug == slug and org.deleted_at is None),
            None,
        )

    async def count_orgs(self) -> int:
        return sum(1 for org in self._every(self._orgs) if org.deleted_at is None)

    async def count_orgs_and_users(self) -> tuple[int, int]:
        users = sum(1 for user in self._every(self._users) if user.deleted_at is None)
        return await self.count_orgs(), users

    async def write_system_size(self, size: SystemSize) -> None:
        if self._system_size is None or self._system_size.counted_at < size.counted_at:
            self._system_size = size

    async def read_system_size(self) -> SystemSize | None:
        return self._system_size

    async def read_orgs(self, limit: int, after_id: UUID | None = None) -> list[Org]:
        orgs = [org for _, org in self._rows_across_tenants(self._orgs)]
        if after_id is not None:
            orgs = [org for org in orgs if org.id > after_id]
        return orgs[:limit]

    async def mark_org_purged(self, org_id: UUID, purged_at: datetime) -> bool:
        org = self._get(self._orgs, org_id, org_id)
        if org is None or org.deleted_at is None or org.purged_at is not None:
            return False
        self._orgs[org_id] = (org_id, org.model_copy(update={"purged_at": purged_at}))
        return True

    async def write_org(
        self, org_id: UUID, org: Org, outbox_rows: tuple[OutboxRow, ...] = ()
    ) -> None:
        self._require_slug_free(org)
        self._put(self._orgs, org_id, org, outbox_rows)

    def _require_slug_free(self, org: Org) -> None:
        # uq_orgs_slug: unique among the living, so a deleted org frees its slug.
        if org.deleted_at is None:
            self._require_free(
                self._every(self._orgs),
                org,
                lambda other: other.slug == org.slug and other.deleted_at is None,
                "uq_orgs_slug",
            )
        # uq_orgs_personal_identity_id: one living personal org per person.
        if org.personal and org.deleted_at is None:
            self._require_free(
                self._every(self._orgs),
                org,
                lambda other: (
                    other.personal
                    and other.personal_identity_id == org.personal_identity_id
                    and other.deleted_at is None
                ),
                "uq_orgs_personal_identity_id",
            )
        # uq_orgs_provider_org_id: one living org per organization at the provider.
        if org.provider_org_id is not None and org.deleted_at is None:
            self._require_free(
                self._every(self._orgs),
                org,
                lambda other: (
                    other.provider_org_id == org.provider_org_id and other.deleted_at is None
                ),
                "uq_orgs_provider_org_id",
            )

    async def create_org_with_owner(
        self,
        org_id: UUID,
        org: Org,
        user: User,
        membership: Membership,
        identity: Identity | None = None,
        personal: tuple[Org, User, Membership] | None = None,
    ) -> None:
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            if identity is not None:
                self._require_email_free(identity)
            if personal is not None:
                self._require_tenant_free(personal[0].id, *personal)
            self._require_tenant_free(org_id, org, user, membership)
            if identity is not None:
                self._identities[identity.id] = identity
            if personal is not None:
                self._put_tenant(personal[0].id, *personal)
            self._put_tenant(org_id, org, user, membership)

    def _require_tenant_free(
        self, org_id: UUID, org: Org, user: User, membership: Membership
    ) -> None:
        self._require_slug_free(org)
        self._require_live_identity_free(org_id, user)
        self._require_membership_free(org_id, membership)
        for table, entity in ((self._orgs, org), (self._users, user)):
            if entity.id in table:
                raise UniqueKeyTaken(f"{entity.id} is already written")
        if membership.id in self._memberships:
            raise UniqueKeyTaken(f"{membership.id} is already written")

    def _put_tenant(self, org_id: UUID, org: Org, user: User, membership: Membership) -> None:
        self._put(self._orgs, org_id, org)
        self._put(self._users, org_id, user)
        self._put(self._memberships, org_id, membership)

    async def create_member(
        self,
        org_id: UUID,
        user: User,
        membership: Membership,
        outbox_rows: tuple[OutboxRow, ...],
        identity: Identity | None = None,
        personal: tuple[Org, User, Membership] | None = None,
        invitation: Invitation | None = None,
    ) -> None:
        async with self._lock:
            if identity is not None:
                self._require_email_free(identity)
            if personal is not None:
                self._require_tenant_free(personal[0].id, *personal)
            self._require_live_identity_free(org_id, user)
            self._require_membership_free(org_id, membership)
            if user.id in self._users or membership.id in self._memberships:
                raise UniqueKeyTaken(f"{user.id} or {membership.id} is already written")
            if invitation is not None:
                self._require_invitation_pending(org_id, invitation)
                self._require_invitation_free(org_id, invitation)
            if identity is not None:
                self._identities[identity.id] = identity
            if personal is not None:
                self._put_tenant(personal[0].id, *personal)
            self._put(self._users, org_id, user, outbox_rows)
            self._put(self._memberships, org_id, membership)
            if invitation is not None:
                self._put(self._invitations, org_id, invitation)

    async def remove_member(
        self,
        org_id: UUID,
        user: User,
        membership: Membership,
        outbox_rows: tuple[OutboxRow, ...],
        revocation_row: Callable[[str, UUID], OutboxRow],
    ) -> tuple[OutboxRow, ...]:
        at, by = user.deleted_at, user.deleted_by
        if at is None or by is None:
            raise ValueError("remove_member lands a user that is deleted")
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            if self._get(self._users, org_id, user.id) is None:
                raise NotFound(f"user {user.id} is not in {org_id}")
            if self._get(self._memberships, org_id, membership.id) is None:
                raise NotFound(f"membership {membership.id} is not in {org_id}")
            sessions = [
                s.model_copy(update={"revoked_at": at, "updated_at": at, "updated_by": by})
                for s in self._rows(self._auth_sessions, org_id)
                if s.user_id == user.id and s.revoked_at is None
            ]
            keys = [
                k.model_copy(
                    update={"deleted_at": at, "deleted_by": by, "updated_at": at, "updated_by": by}
                )
                for k in self._rows(self._api_keys, org_id)
                if k.user_id == user.id and k.deleted_at is None
            ]
            revoked = tuple(
                [revocation_row("tenancy.auth_session.revoked", s.id) for s in sessions]
                + [revocation_row("tenancy.api_key.deleted", k.id) for k in keys]
            )
            self._put(self._users, org_id, user, (*outbox_rows, *revoked))
            self._put(self._memberships, org_id, membership)
            for session in sessions:
                self._put(self._auth_sessions, org_id, session)
            for key in keys:
                self._put(self._api_keys, org_id, key)
            return revoked

    async def write_closed_org(
        self,
        org_id: UUID,
        org: Org,
        outbox_rows: tuple[OutboxRow, ...],
        member_row: Callable[[User], OutboxRow],
        revocation_row: Callable[[str, UUID, UUID], OutboxRow],
    ) -> tuple[OutboxRow, ...]:
        at, by = org.updated_at, org.updated_by
        ended = {"deleted_at": at, "deleted_by": by, "updated_at": at, "updated_by": by}
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            stored = self._get(self._orgs, org_id, org.id)
            if stored is None or stored.deleted_at is not None:
                raise NotFound(f"org {org.id} is not live in {org_id}")
            users = [
                u.model_copy(update=ended)
                for u in self._rows(self._users, org_id)
                if u.deleted_at is None
            ]
            memberships = [
                m.model_copy(update=ended)
                for m in self._rows(self._memberships, org_id)
                if m.deleted_at is None
            ]
            sessions = [
                s.model_copy(update={"revoked_at": at, "updated_at": at, "updated_by": by})
                for s in self._rows(self._auth_sessions, org_id)
                if s.revoked_at is None
            ]
            keys = [
                k.model_copy(update=ended)
                for k in self._rows(self._api_keys, org_id)
                if k.deleted_at is None
            ]
            invitations = [
                i.model_copy(
                    update={"state": InvitationState.REVOKED, "updated_at": at, "updated_by": by}
                )
                for i in self._rows(self._invitations, org_id)
                if i.state is InvitationState.PENDING
            ]
            built = tuple(
                [member_row(u) for u in users]
                + [
                    revocation_row("tenancy.auth_session.revoked", s.id, s.user_id)
                    for s in sessions
                ]
                + [revocation_row("tenancy.api_key.deleted", k.id, k.user_id) for k in keys]
            )
            self._put(self._orgs, org_id, org, (*outbox_rows, *built))
            for user in users:
                self._put(self._users, org_id, user)
            for membership in memberships:
                self._put(self._memberships, org_id, membership)
            for session in sessions:
                self._put(self._auth_sessions, org_id, session)
            for key in keys:
                self._put(self._api_keys, org_id, key)
            for invitation in invitations:
                self._put(self._invitations, org_id, invitation)
            return built

    async def delete_person(
        self,
        identity_id: UUID,
        email: str,
        owned: tuple[UUID, ...],
        outbox_rows: tuple[OutboxRow, ...],
        revocation_row: Callable[[UUID, str, UUID], OutboxRow],
    ) -> tuple[OutboxRow, ...]:
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            if identity_id not in self._identities:
                raise NotFound(f"identity {identity_id} not found")
            live = {
                user.id: user.identity_id
                for _, user in self._rows_across_tenants(self._users)
                if user.deleted_at is None
            }
            alone = [
                org_id
                for org_id in owned
                if not any(
                    m.role is Role.OWNER
                    and m.deleted_at is None
                    and live.get(m.user_id, identity_id) != identity_id
                    for m in self._rows(self._memberships, org_id)
                )
            ]
            if alone:
                raise Conflict(f"no owner would be left in {', '.join(map(str, alone))}")
            places = {
                (org_id, user.id)
                for org_id, user in self._rows_across_tenants(self._users)
                if user.identity_id == identity_id
            }

            def theirs(org_id: UUID, user_id: UUID | None) -> bool:
                return (org_id, user_id) in places

            revoked: list[OutboxRow] = []
            for auth_session_id, (org_id, session) in list(self._auth_sessions.items()):
                if org_id == EMPTY_UUID and session.identity_id == identity_id:
                    del self._auth_sessions[auth_session_id]
                elif theirs(org_id, session.user_id):
                    if session.revoked_at is None:
                        revoked.append(
                            revocation_row(org_id, "tenancy.auth_session.revoked", auth_session_id)
                        )
                    del self._auth_sessions[auth_session_id]
            for key_id, (org_id, key) in list(self._api_keys.items()):
                if theirs(org_id, key.user_id):
                    if key.deleted_at is None:
                        revoked.append(revocation_row(org_id, "tenancy.api_key.deleted", key_id))
                    del self._api_keys[key_id]
            for table in (self._memberships, self._socket_tickets):
                for row_id, (org_id, row) in list(table.items()):
                    if theirs(org_id, row.user_id):
                        del table[row_id]
            for invitation_id, (org_id, invitation) in list(self._invitations.items()):
                if invitation.email == fold_email(email) or theirs(
                    org_id, invitation.accepted_user_id
                ):
                    del self._invitations[invitation_id]
            for user_id, (org_id, _) in list(self._users.items()):
                if theirs(org_id, user_id):
                    del self._users[user_id]
            del self._identities[identity_id]
            for row in (*outbox_rows, *revoked):
                self._land(row.org_id, (row,))
            return tuple(revoked)

    async def read_users(self, org_id: UUID, after: UUID | None, limit: int) -> list[User]:
        live = [u for u in self._rows(self._users, org_id) if u.deleted_at is None]
        if after is not None:
            live = [u for u in live if is_after_in_id_order(u.id, after)]
        return live[:limit]

    async def read_user(self, org_id: UUID, user_id: UUID) -> User | None:
        return self._get(self._users, org_id, user_id)

    async def read_users_by_identity(
        self, identity_id: UUID, limit: int
    ) -> list[tuple[UUID, User]]:
        return [
            (org_id, user)
            for org_id, user in self._rows_across_tenants(self._users)
            if user.identity_id == identity_id and user.deleted_at is None
        ][:limit]

    async def read_memberships_by_identity(
        self, identity_id: UUID, limit: int, after_user_id: UUID | None = None
    ) -> list[OrgMembership]:
        found: list[OrgMembership] = []
        for org_id, user in self._rows_across_tenants(self._users):
            if user.identity_id != identity_id or user.deleted_at is not None:
                continue
            if after_user_id is not None and not is_after_in_id_order(user.id, after_user_id):
                continue
            org = self._get(self._orgs, org_id, org_id)
            membership = await self.read_membership_for_user(org_id, user.id)
            if org is None or org.deleted_at is not None or membership is None:
                continue
            found.append(OrgMembership(org=org, user=user, role=membership.role))
        return found[:limit]

    async def write_user(
        self, org_id: UUID, user: User, outbox_rows: tuple[OutboxRow, ...] = ()
    ) -> None:
        async with self._lock:
            self._require_live_identity_free(org_id, user)
            self._put(self._users, org_id, user, outbox_rows)

    def _require_live_identity_free(self, org_id: UUID, user: User) -> None:
        # uq_users_org_id_identity_id_live: one live user per identity in a tenant.
        if user.deleted_at is None:
            self._require_free(
                self._rows(self._users, org_id),
                user,
                lambda other: other.identity_id == user.identity_id and other.deleted_at is None,
                f"identity {user.identity_id} already has a live user in this org",
            )

    async def read_memberships(
        self, org_id: UUID, limit: int, after_user_id: UUID | None = None
    ) -> list[Membership]:
        live = [m for m in self._rows(self._memberships, org_id) if m.deleted_at is None]
        if after_user_id is not None:
            live = [m for m in live if is_after_in_id_order(m.user_id, after_user_id)]
        return sorted(live, key=lambda m: m.user_id)[:limit]

    async def count_members(self, org_id: UUID, role: Role | None = None) -> int:
        return sum(
            1
            for m in self._rows(self._memberships, org_id)
            if m.deleted_at is None and (role is None or m.role is role)
        )

    async def read_membership_for_user(self, org_id: UUID, user_id: UUID) -> Membership | None:
        return next(
            (
                m
                for m in self._rows(self._memberships, org_id)
                if m.user_id == user_id and m.deleted_at is None
            ),
            None,
        )

    async def read_principal(
        self, org_id: UUID, user_id: UUID, seen: tuple[UUID, datetime] | None = None
    ) -> tuple[Org | None, User | None, Membership | None]:
        found = (
            await self.read_org(org_id),
            await self.read_user(org_id, user_id),
            await self.read_membership_for_user(org_id, user_id),
        )
        if seen is not None:
            auth_session_id, seen_at = seen
            async with self._lock:
                session = self._get(self._auth_sessions, org_id, auth_session_id)
                if session is None or session.user_id != user_id:
                    return found
                if session.revoked_at is None:
                    self._put(
                        self._auth_sessions,
                        org_id,
                        session.model_copy(update={"last_seen_at": seen_at}),
                    )
        return found

    async def write_membership(
        self, org_id: UUID, membership: Membership, outbox_rows: tuple[OutboxRow, ...] = ()
    ) -> None:
        self._require_membership_free(org_id, membership)
        self._put(self._memberships, org_id, membership, outbox_rows)

    def _require_membership_free(self, org_id: UUID, membership: Membership) -> None:
        # uq_memberships_org_id_user_id: one live membership per user in a tenant;
        # an ended one frees the key.
        if membership.deleted_at is None:
            self._require_free(
                self._rows(self._memberships, org_id),
                membership,
                lambda other: other.user_id == membership.user_id and other.deleted_at is None,
                "uq_memberships_org_id_user_id",
            )

    async def read_auth_sessions(
        self, org_id: UUID, user_id: UUID, live_at: datetime, limit: int
    ) -> list[AuthSession]:
        live = [
            s
            for s in self._rows(self._auth_sessions, org_id)
            if s.user_id == user_id and s.revoked_at is None and s.expires_at > live_at
        ]
        return live[::-1][:limit]

    async def read_auth_session(self, org_id: UUID, auth_session_id: UUID) -> AuthSession | None:
        return self._get(self._auth_sessions, org_id, auth_session_id)

    async def read_auth_session_by_digest(self, token_hash: str) -> tuple[UUID, AuthSession] | None:
        return next(
            (
                (org_id, session)
                for org_id, session in self._auth_sessions.values()
                if session.token_hash == token_hash
            ),
            None,
        )

    async def read_auth_session_with_identity_by_digest(
        self, token_hash: str
    ) -> tuple[UUID, AuthSession, Identity | None] | None:
        return next(
            (
                (org_id, session, self._identities.get(session.identity_id))
                for org_id, session in self._auth_sessions.values()
                if session.token_hash == token_hash
            ),
            None,
        )

    async def read_operator_tokens(
        self, identity_id: UUID, live_at: datetime, after: UUID | None, limit: int
    ) -> list[AuthSession]:
        live = [
            s
            for s in self._rows(self._auth_sessions, EMPTY_UUID)
            if s.identity_id == identity_id
            and s.credential_kind is CredentialKind.OPERATOR_TOKEN
            and s.revoked_at is None
            and s.expires_at > live_at
        ]
        newest_first = live[::-1]
        if after is not None:
            newest_first = [s for s in newest_first if is_after_newest_first(s.id, after)]
        return newest_first[:limit]

    async def read_auth_session_by_id(
        self, auth_session_id: UUID
    ) -> tuple[UUID, AuthSession] | None:
        return self._auth_sessions.get(auth_session_id)

    async def create_auth_session(self, org_id: UUID, auth_session: AuthSession) -> bool:
        async with self._lock:
            self._require_free(
                self._every(self._auth_sessions),
                auth_session,
                lambda other: other.token_hash == auth_session.token_hash,
                "uq_auth_sessions_token_hash",
            )
            return self._insert(self._auth_sessions, org_id, auth_session)

    async def write_auth_session(
        self, org_id: UUID, auth_session: AuthSession, outbox_rows: tuple[OutboxRow, ...] = ()
    ) -> None:
        self._require_free(
            self._every(self._auth_sessions),
            auth_session,
            lambda other: other.token_hash == auth_session.token_hash,
            "uq_auth_sessions_token_hash",
        )
        self._put(self._auth_sessions, org_id, auth_session, outbox_rows)

    async def replace_auth_session(
        self,
        org_id: UUID,
        auth_session: AuthSession,
        ended_org_id: UUID,
        ended: AuthSession,
        outbox_rows: tuple[OutboxRow, ...],
    ) -> None:
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            stored = self._get(self._auth_sessions, ended_org_id, ended.id)
            if stored is None:
                raise NotFound(f"auth session {ended.id} is not in {ended_org_id}")
            if stored.revoked_at is not None:
                raise Conflict(f"auth session {ended.id} has already ended")
            if auth_session.id in self._auth_sessions:
                raise UniqueKeyTaken(f"auth session {auth_session.id} is already written")
            self._require_free(
                self._every(self._auth_sessions),
                auth_session,
                lambda other: other.token_hash == auth_session.token_hash,
                "uq_auth_sessions_token_hash",
            )
            self._put(self._auth_sessions, ended_org_id, ended, outbox_rows)
            self._put(self._auth_sessions, org_id, auth_session)

    async def exchange_sign_in(
        self, org_id: UUID, auth_session: AuthSession, ended: AuthSession
    ) -> None:
        # Every check, then every write: the twin of one commit.
        async with self._lock:
            stored = self._get(self._auth_sessions, EMPTY_UUID, ended.id)
            if stored is None:
                raise NotFound(f"auth session {ended.id} is not a sign-in")
            if stored.revoked_at is not None:
                raise Conflict(f"sign-in {ended.id} was exchanged already")
            if auth_session.id in self._auth_sessions:
                raise UniqueKeyTaken(f"auth session {auth_session.id} is already written")
            self._require_free(
                self._every(self._auth_sessions),
                auth_session,
                lambda other: other.token_hash == auth_session.token_hash,
                "uq_auth_sessions_token_hash",
            )
            self._put(self._auth_sessions, EMPTY_UUID, ended)
            self._put(self._auth_sessions, org_id, auth_session)

    async def read_api_keys(
        self, org_id: UUID, after: UUID | None, limit: int, user_id: UUID | None = None
    ) -> list[ApiKey]:
        live = [
            k
            for k in self._rows(self._api_keys, org_id)
            if k.deleted_at is None and (user_id is None or k.user_id == user_id)
        ]
        newest_first = live[::-1]
        if after is not None:
            newest_first = [k for k in newest_first if is_after_newest_first(k.id, after)]
        return newest_first[:limit]

    async def read_api_key(self, org_id: UUID, api_key_id: UUID) -> ApiKey | None:
        return self._get(self._api_keys, org_id, api_key_id)

    async def read_api_key_by_digest(self, key_hash: str) -> tuple[UUID, ApiKey] | None:
        return next(
            ((org_id, key) for org_id, key in self._api_keys.values() if key.key_hash == key_hash),
            None,
        )

    async def issue_api_key(
        self,
        org_id: UUID,
        api_key: ApiKey,
        outbox_rows: tuple[OutboxRow, ...],
        attempt_id: UUID | None,
    ) -> tuple[ApiKey, bool]:
        async with self._lock:
            self._require_key_hash_free(api_key)
            if self._insert(self._api_keys, org_id, api_key, outbox_rows):
                return api_key, True
            stored = self._get(self._api_keys, org_id, api_key.id)
            if (
                stored is None
                or stored.user_id != api_key.user_id
                or stored.deleted_at is not None
                or not self._attempt_holds(org_id, api_key.id, attempt_id)
            ):
                raise Conflict(f"api key {api_key.id} cannot be re-minted")
            reissued = stored.model_copy(
                update={
                    "key_hash": api_key.key_hash,
                    "updated_at": api_key.updated_at,
                    "updated_by": api_key.updated_by,
                }
            )
            self._put(self._api_keys, org_id, reissued)
            return reissued, False

    async def write_api_key(
        self, org_id: UUID, api_key: ApiKey, outbox_rows: tuple[OutboxRow, ...] = ()
    ) -> None:
        self._require_key_hash_free(api_key)
        self._put(self._api_keys, org_id, api_key, outbox_rows)

    def _attempt_holds(self, org_id: UUID, target_id: UUID, attempt_id: UUID | None) -> bool:
        """The twin of the marker read inside the Postgres statement's WHERE.
        No key means no marker and so no rerun to admit; a storage built with
        no markers to ask cannot fence the write and so never re-mints."""
        if attempt_id is None:
            return False
        if self._markers is None:
            raise RuntimeError("this memory storage was built without markers to fence on")
        return self._markers.holds(org_id, target_id, attempt_id)

    def _require_key_hash_free(self, api_key: ApiKey) -> None:
        self._require_free(
            self._every(self._api_keys),
            api_key,
            lambda other: other.key_hash == api_key.key_hash,
            "uq_api_keys_key_hash",
        )

    async def read_invitation(self, org_id: UUID, invitation_id: UUID) -> Invitation | None:
        return self._get(self._invitations, org_id, invitation_id)

    async def read_invitation_by_provider_id(
        self, org_id: UUID, provider_invitation_id: str
    ) -> Invitation | None:
        return next(
            (
                i
                for i in self._rows(self._invitations, org_id)
                if i.provider_invitation_id == provider_invitation_id
            ),
            None,
        )

    async def read_pending_invitation(self, org_id: UUID, email: str) -> Invitation | None:
        return next(
            (
                i
                for i in self._rows(self._invitations, org_id)
                if i.email == fold_email(email) and i.state is InvitationState.PENDING
            ),
            None,
        )

    async def read_invitations(
        self, org_id: UUID, after: UUID | None, limit: int
    ) -> list[Invitation]:
        pending = [
            i for i in self._rows(self._invitations, org_id) if i.state is InvitationState.PENDING
        ]
        newest_first = pending[::-1]
        if after is not None:
            newest_first = [i for i in newest_first if is_after_newest_first(i.id, after)]
        return newest_first[:limit]

    async def read_open_invitations_by_email(
        self, email: str, now: datetime, after: UUID | None, limit: int
    ) -> list[ReceivedInvitation]:
        found: list[ReceivedInvitation] = []
        for org_id, invitation in self._rows_across_tenants(self._invitations)[::-1]:
            if invitation.email != fold_email(email) or not invitation.open_at(now):
                continue
            if after is not None and not is_after_newest_first(invitation.id, after):
                continue
            org = self._get(self._orgs, org_id, org_id)
            if org is None or org.deleted_at is not None:
                continue
            inviter = self._get(self._users, org_id, invitation.created_by)
            found.append(
                ReceivedInvitation(
                    id=invitation.id,
                    org_id=org_id,
                    org_name=org.name,
                    role=invitation.role,
                    invited_by_name=None if inviter is None else inviter.display_name,
                    invited_by_email=None if inviter is None else inviter.email,
                    expires_at=invitation.expires_at,
                    created_at=invitation.created_at,
                )
            )
        return found[:limit]

    async def read_invitation_by_email(
        self, invitation_id: UUID, email: str
    ) -> tuple[UUID, Invitation] | None:
        found = self._invitations.get(invitation_id)
        if found is None or found[1].email != fold_email(email):
            return None
        return found

    async def write_invitation(
        self,
        org_id: UUID,
        invitation: Invitation,
        outbox_rows: tuple[OutboxRow, ...] = (),
        *,
        while_pending: bool = False,
    ) -> None:
        async with self._lock:
            if while_pending:
                self._require_invitation_pending(org_id, invitation)
            self._require_invitation_free(org_id, invitation)
            self._put(self._invitations, org_id, invitation, outbox_rows)

    def _require_invitation_pending(self, org_id: UUID, invitation: Invitation) -> None:
        stored = self._get(self._invitations, org_id, invitation.id)
        if stored is None:
            raise NotFound(f"invitation {invitation.id} is not in {org_id}")
        if stored.state is not InvitationState.PENDING:
            raise InvitationClosed(f"the invitation is {stored.state.value}")

    def _require_invitation_free(self, org_id: UUID, invitation: Invitation) -> None:
        # uq_invitations_provider_invitation_id, across every tenant.
        self._require_free(
            self._every(self._invitations),
            invitation,
            lambda other: other.provider_invitation_id == invitation.provider_invitation_id,
            "uq_invitations_provider_invitation_id",
        )
        # uq_invitations_pending_email: one pending invitation per address.
        if invitation.state is InvitationState.PENDING:
            self._require_free(
                self._rows(self._invitations, org_id),
                invitation,
                lambda other: (
                    other.email == invitation.email and other.state is InvitationState.PENDING
                ),
                "uq_invitations_pending_email",
            )

    async def purge_deleted(self, before: datetime, tickets_before: datetime, limit: int) -> int:
        gone_users = [
            (org_id, u.id)
            for org_id, u in self._rows_across_tenants(self._users)
            if u.deleted_at is not None and u.deleted_at < before
        ][:limit]
        gone_memberships = [
            m.id
            for org_id, m in self._rows_across_tenants(self._memberships)
            if (org_id, m.user_id) in gone_users
            or (m.deleted_at is not None and m.deleted_at < before)
        ][:limit]
        gone_keys = [
            k.id
            for _, k in self._rows_across_tenants(self._api_keys)
            if (k.deleted_at is not None and k.deleted_at < before) or k.expires_at < before
        ][:limit]
        gone_sessions = [
            s.id for _, s in self._rows_across_tenants(self._auth_sessions) if s.expires_at < before
        ][:limit]
        gone_tickets = [
            t.id
            for _, t in self._rows_across_tenants(self._socket_tickets)
            if t.expires_at < tickets_before
        ][:limit]
        gone_invitations = [
            i.id
            for _, i in self._rows_across_tenants(self._invitations)
            if (i.state is not InvitationState.PENDING and i.updated_at < before)
            or i.expires_at < before
        ][:limit]
        for table, ids in (
            (self._users, [user_id for _, user_id in gone_users]),
            (self._memberships, gone_memberships),
            (self._api_keys, gone_keys),
            (self._auth_sessions, gone_sessions),
            (self._socket_tickets, gone_tickets),
            (self._invitations, gone_invitations),
        ):
            for row_id in ids:
                del table[row_id]
        return (
            len(gone_users)
            + len(gone_memberships)
            + len(gone_keys)
            + len(gone_sessions)
            + len(gone_tickets)
            + len(gone_invitations)
        )

    async def purge_tenant(self, org_id: UUID, limit: int) -> int:
        return (
            self._drop_tenant(self._users, org_id, limit)
            + self._drop_tenant(self._memberships, org_id, limit)
            + self._drop_tenant(self._api_keys, org_id, limit)
            + self._drop_tenant(self._auth_sessions, org_id, limit)
            + self._drop_tenant(self._socket_tickets, org_id, limit)
            + self._drop_tenant(self._invitations, org_id, limit)
        )

    @classmethod
    def _drop_tenant[E: HasId](cls, table: MemoryTable[E], org_id: UUID, limit: int) -> int:
        gone = [row.id for row in cls._rows(table, org_id)][:limit]
        for row_id in gone:
            del table[row_id]
        return len(gone)

    async def create_socket_ticket(self, org_id: UUID, ticket: SocketTicket) -> bool:
        async with self._lock:
            self._require_free(
                self._every(self._socket_tickets),
                ticket,
                lambda other: other.ticket_hash == ticket.ticket_hash,
                "uq_socket_tickets_ticket_hash",
            )
            return self._insert(self._socket_tickets, org_id, ticket)

    async def redeem_socket_ticket(
        self, ticket_hash: str, redeemed_at: datetime
    ) -> tuple[UUID, SocketTicket] | None:
        async with self._lock:
            for org_id, ticket in self._socket_tickets.values():
                if ticket.ticket_hash == ticket_hash:
                    if ticket.redeemed_at is not None:
                        return None
                    consumed = ticket.model_copy(update={"redeemed_at": redeemed_at})
                    self._put(self._socket_tickets, org_id, consumed)
                    return org_id, consumed
            return None
