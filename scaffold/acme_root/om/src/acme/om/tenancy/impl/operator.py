import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from uuid import UUID

from acme.om.base import EMPTY_UUID, OmBase, new_id, utcnow
from acme.om.change_events.storage import ChangeEventStorageInterface
from acme.om.change_events.types.change_event import ChangeEvent
from acme.om.context import CredentialKind, OperatorContext, OperatorPermission, Role
from acme.om.exceptions import NotFound, PersonalOrgFixed, ValidationFailed
from acme.om.idempotency.types.attempt import Attempt
from acme.om.outbox import OutboxRelayInterface
from acme.om.outbox.types.row import OutboxRow
from acme.om.tenancy.impl.creates import (
    MAX_ORGS_PER_IDENTITY,
    add_member_to,
    create_org_with_owner,
    user_payload,
)
from acme.om.tenancy.impl.shared import ended_by
from acme.om.tenancy.operator import TenancyOperatorManagerInterface
from acme.om.tenancy.rules import closed_org
from acme.om.tenancy.storage import TenancyStorageInterface
from acme.om.tenancy.types.auth_session import AuthSession
from acme.om.tenancy.types.org import Org
from acme.om.tenancy.types.page import OperatorTokenPage, OrgPage, UserPage
from acme.om.tenancy.types.size import SystemSize
from acme.om.tenancy.types.user import User
from acme.om.work.types.work_item import WorkKind, work_row_kind

log = logging.getLogger(__name__)

SIZE_WINDOW = timedelta(hours=24)
"""How far back from its count the traffic figures of the system's size look."""


class TenancyOperatorOptions(OmBase):
    max_limit: int = 200
    max_orgs_per_identity: int = MAX_ORGS_PER_IDENTITY
    """The tenant manager's bound, held the same on this plane."""


class TenancyOperatorManagerImpl(TenancyOperatorManagerInterface):
    """Reads a tenant's rows through the storage of the namespace that owns
    them, under the tenant the operator named, never through that namespace's
    manager: a tenant manager takes a `TenantContext`, and none exists on this
    plane."""

    def __init__(
        self,
        storage: TenancyStorageInterface,
        change_events: ChangeEventStorageInterface,
        relay: OutboxRelayInterface,
        options: TenancyOperatorOptions,
    ) -> None:
        self._storage = storage
        self._change_events = change_events
        self._relay = relay
        self._options = options

    # The operator's own credentials.

    async def get_operator_tokens(
        self, admin: OperatorContext, after: UUID | None, limit: int
    ) -> OperatorTokenPage:
        admin.require(OperatorPermission.READ)
        limit = self._clamp(limit)
        rows = await self._storage.read_operator_tokens(
            admin.identity_id, utcnow(), after, limit + 1
        )
        return OperatorTokenPage(items=tuple(rows[:limit]), has_more=len(rows) > limit)

    async def revoke_operator_token(self, admin: OperatorContext, token_id: UUID) -> AuthSession:
        admin.require(OperatorPermission.READ)
        found = await self._storage.read_auth_session_by_id(token_id)
        # An operator ends their own tokens, and no other operator's: the
        # allowlist is the grant job's, and so is ending another identity's
        # credentials (its disable). Another's reads as no token at all.
        if (
            found is None
            or found[0] != EMPTY_UUID
            or found[1].credential_kind is not CredentialKind.OPERATOR_TOKEN
            or found[1].identity_id != admin.identity_id
        ):
            raise NotFound(f"operator token {token_id} not found")
        token = found[1]
        if token.revoked_at is not None:
            return token  # ended already: the same answer again
        revoked = ended_by(token, admin.identity_id, utcnow())
        await self._storage.write_auth_session(EMPTY_UUID, revoked)
        log.info(
            "operator %s revoked operator token %s by its %s %s",
            admin.identity_id,
            token_id,
            admin.credential_kind.value,
            admin.credential_id,
        )
        return revoked

    # Across every tenant.

    async def get_orgs(self, admin: OperatorContext, after: UUID | None, limit: int) -> OrgPage:
        admin.require(OperatorPermission.READ)
        limit = self._clamp(limit)
        rows = await self._storage.read_orgs(limit + 1, after)
        return OrgPage(items=tuple(rows[:limit]), has_more=len(rows) > limit)

    async def size(self, admin: OperatorContext) -> SystemSize:
        admin.require(OperatorPermission.READ)
        # The tally the sweep keeps: a count across tenants never runs in a
        # request (ADR 0074).
        size = await self._storage.read_system_size()
        if size is None:
            raise NotFound(
                "the system's size is not counted yet; the maintenance worker counts it"
                " on its first sweep"
            )
        return size

    async def tally_size(self) -> SystemSize:
        counted_at = utcnow()
        since = counted_at - SIZE_WINDOW
        tenants, users = await self._storage.count_orgs_and_users()
        size = SystemSize(
            tenants=tenants,
            users=users,
            change_events_last_24h=await self._change_events.count_since(since),
            since=since,
            counted_at=counted_at,
        )
        await self._storage.write_system_size(size)
        return size

    async def create_org(
        self,
        admin: OperatorContext,
        name: str,
        slug: str,
        owner_email: str,
        owner_name: str,
        attempt: Attempt | None = None,
    ) -> Org:
        admin.require(OperatorPermission.WRITE)
        org_id = new_id() if attempt is None else attempt.target_id
        if attempt is not None:
            # The rerun of a create that landed: the row as stored, in order.
            stored = await self._storage.read_org(org_id)
            if stored is not None:
                return stored
        org, _, _ = await create_org_with_owner(
            self._storage,
            org_id=org_id,
            org_name=name,
            slug=slug,
            email=owner_email,
            display_name=owner_name,
            max_orgs=self._options.max_orgs_per_identity,
        )
        log.info("operator %s created org %s", admin.identity_id, org.id)
        return org

    # One named tenant.

    async def get_org(self, admin: OperatorContext, org_id: UUID) -> Org:
        admin.require(OperatorPermission.READ)
        org = await self._org(org_id)
        self._trail(admin, org_id, "org")
        return org

    async def get_members(
        self, admin: OperatorContext, org_id: UUID, after: UUID | None, limit: int
    ) -> UserPage:
        admin.require(OperatorPermission.READ)
        await self._org(org_id)
        limit = self._clamp(limit)
        rows = await self._storage.read_users(org_id, after, limit + 1)
        self._trail(admin, org_id, "members")
        return UserPage(items=tuple(rows[:limit]), has_more=len(rows) > limit)

    async def add_member(
        self,
        admin: OperatorContext,
        org_id: UUID,
        email: str,
        display_name: str,
        role: Role,
        attempt: Attempt | None = None,
    ) -> User:
        admin.require(OperatorPermission.WRITE)
        org = await self._org(org_id)
        # A closed org is gone to its members already: nobody joins it.
        if org.deleted_at is not None or closed_org(org, await self._storage.count_members(org_id)):
            raise NotFound(f"org {org_id} not found")
        if role in (Role.OWNER, Role.SERVICE):
            raise ValidationFailed(f"{role.value} is not a role a member is added with")
        user_id = new_id() if attempt is None else attempt.target_id
        if attempt is not None:
            stored = await self._storage.read_user(org_id, user_id)
            if stored is not None:
                return stored
        user, created = await add_member_to(
            self._storage,
            self._relay,
            org_id=org_id,
            user_id=user_id,
            email=email,
            display_name=display_name,
            role=role,
            actor_id=admin.identity_id,
            request=admin,
            max_orgs=self._options.max_orgs_per_identity,
        )
        if created:
            log.info("operator %s added user %s to org %s", admin.identity_id, user.id, org_id)
        return user

    async def get_change_events(
        self, admin: OperatorContext, org_id: UUID, after_seq: int, limit: int
    ) -> list[ChangeEvent]:
        admin.require(OperatorPermission.READ)
        await self._org(org_id)
        events = await self._change_events.read_after(org_id, max(0, after_seq), self._clamp(limit))
        self._trail(admin, org_id, "change_events")
        return events

    async def delete_org(self, admin: OperatorContext, org_id: UUID) -> Org:
        admin.require(OperatorPermission.WRITE)
        org = await self._storage.read_org(org_id)
        if org is None or org.deleted_at is not None:
            raise NotFound(f"org {org_id} not found")
        if org.personal:
            raise PersonalOrgFixed("a personal org is not deleted; it is its person's place")
        if closed_org(org, await self._storage.count_members(org_id)):
            # Closed already, by its owner or by an operator, and its work is
            # queued: the org as it stands, and nothing asked for twice.
            return org
        now = utcnow()
        # An owner's deletion, as it writes it (ADR 0042): the org stays live,
        # with nobody in it, until the queue has ended its providers, and its
        # provider organization leaves the row now, so no sign-in through it
        # finds the org meanwhile. An operator has no user in the tenant, so
        # the actor every row records is the operator's identity, and the
        # worker deletes the org under that name.
        closed = org.model_copy(
            update={"provider_org_id": None, "updated_at": now, "updated_by": admin.identity_id}
        )
        work = self._row(
            admin,
            org_id,
            work_row_kind(WorkKind.DELETE_ORG),
            org_id,
            {"provider_org_id": org.provider_org_id},
        )

        def member_row(member: User) -> OutboxRow:
            return self._row(admin, org_id, "tenancy.user.deleted", member.id, user_payload(member))

        def revocation(kind: str, credential_id: UUID, holder: UUID) -> OutboxRow:
            return self._row(admin, org_id, kind, credential_id, {"user_id": str(holder)})

        ended = await self._storage.write_closed_org(
            org_id, closed, (work,), member_row, revocation
        )
        # Each member's removal, so a socket closes because its person left,
        # then each revocation. Every row is durable already: whatever a crash
        # leaves unrelayed, the sweep relays.
        await self._relay.relay_all(org_id, (work, *ended))
        log.info("operator %s deleted org %s", admin.identity_id, org_id)
        return closed

    @staticmethod
    def _row(
        admin: OperatorContext,
        org_id: UUID,
        kind: str,
        target_id: UUID,
        payload: Mapping[str, Any],
    ) -> OutboxRow:
        """A row an operator's write lands in the tenant's own stream. An
        operator has no user in the tenant, so the actor is their identity."""
        return OutboxRow(
            id=new_id(),
            created_at=utcnow(),
            org_id=org_id,
            kind=kind,
            target_id=target_id,
            payload=payload,
            actor_id=admin.identity_id,
            request_id=admin.request_id,
            app=admin.app.type.value,
            traceparent=admin.traceparent,
        )

    async def _org(self, org_id: UUID) -> Org:
        """The org named, deleted or not: an operator reads a deleted tenant's
        rows until the sweep takes them."""
        org = await self._storage.read_org(org_id)
        if org is None:
            raise NotFound(f"org {org_id} not found")
        return org

    def _clamp(self, limit: int) -> int:
        return max(1, min(limit, self._options.max_limit))

    @staticmethod
    def _trail(admin: OperatorContext, org_id: UUID, what: str) -> None:
        """The support trail: one line per read of a tenant's rows, naming the
        tenant and the operator and nothing of what was read."""
        log.info("operator %s read %s of org %s", admin.identity_id, what, org_id)
