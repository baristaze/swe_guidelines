"""Signing in through the identity provider, the local mint, invitations,
single sign-on, and the member an integration acts as by the address a
sign-in proved, over the memory storage and the provider's twin."""

from collections import Counter
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest

from acme.infra.cache import CacheScope
from acme.infra.impl.local import InfraLocalImpl
from acme.integrations.identity import InvitationState as ProvidedState
from acme.integrations.identity.absent import IdentityProviderAbsentImpl
from acme.integrations.identity.twin import TWIN_ISSUER, TWIN_LOGOUT, IdentityProviderTwinImpl
from acme.om.base import new_id, utcnow
from acme.om.change_events.storage.impl.memory import ChangeEventStorageMemoryImpl
from acme.om.context import (
    CredentialKind,
    IdentityContext,
    Role,
    TenantContext,
)
from acme.om.exceptions import (
    Conflict,
    CredentialExpired,
    EmailNotVerified,
    InvalidCredential,
    InvitationClosed,
    NotAuthorized,
    NotFound,
    SignInPending,
    SignInRefused,
    SignInSlowDown,
    Unavailable,
    ValidationFailed,
)
from acme.om.idempotency.storage.impl.memory import IdempotencyStorageMemoryImpl
from acme.om.idempotency.types.attempt import Attempt
from acme.om.idempotency.types.record import IdempotencyRecord
from acme.om.outbox.impl.relay import OutboxRelayImpl
from acme.om.outbox.storage.impl.memory import OutboxStorageMemoryImpl
from acme.om.root import build_tenancy
from acme.om.tenancy import TenancyManagerInterface
from acme.om.tenancy.impl import sign_in as sign_in_impl
from acme.om.tenancy.impl.creates import add_member_to
from acme.om.tenancy.impl.manager import TenancyOptions
from acme.om.tenancy.rules import email_digest, permissions_of, pkce_challenge
from acme.om.tenancy.storage.impl.memory import TenancyStorageMemoryImpl
from acme.om.tenancy.types.invitation import InvitationState
from acme.om.tenancy.types.issued import IssuedLogin
from acme.om.tenancy.types.org import Org, OrgKind

from contracts.signing_in import provider_login, signing_in
from contracts.tenancy import request

CALLBACK = "http://localhost:55173/auth/callback"
SETTINGS = "http://localhost:55173/settings"
SIGNED_OUT = "http://localhost:55173/signed-out"


@pytest.fixture
def twin() -> IdentityProviderTwinImpl:
    return IdentityProviderTwinImpl()


def build(
    storage: TenancyStorageMemoryImpl,
    infra: InfraLocalImpl,
    outbox: OutboxStorageMemoryImpl,
    twin: IdentityProviderTwinImpl | None,
    *,
    local_login_mint: bool = True,
) -> TenancyManagerInterface:
    relay = OutboxRelayImpl(outbox, ChangeEventStorageMemoryImpl(), infra.get_topics())
    manager = build_tenancy(
        storage,
        relay,
        infra.get_cache(CacheScope.REALTIME_TICKET),
        TenancyOptions(
            local_login_mint=local_login_mint,
            sign_in_redirect_uris=(CALLBACK,),
            sign_out_return_uris=(SIGNED_OUT,),
        ),
        identity_provider=twin or IdentityProviderAbsentImpl(),
        operator_identity_provider=IdentityProviderAbsentImpl(),
    )
    return manager if twin is None else signing_in(manager, twin)


@pytest.fixture
def manager(
    storage: TenancyStorageMemoryImpl,
    infra: InfraLocalImpl,
    outbox: OutboxStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> TenancyManagerInterface:
    return build(storage, infra, outbox, twin)


async def enter(
    manager: TenancyManagerInterface, login: IssuedLogin, org_id: UUID
) -> TenantContext:
    session = await manager.sign_in.exchange_login(
        await manager.authenticate_login(request(), login.token), org_id
    )
    return await manager.authenticate(request(), session.token)


async def signed_in_at(
    manager: TenancyManagerInterface, login: IssuedLogin, org_id: UUID
) -> tuple[TenantContext, IdentityContext]:
    """A fresh session's tenant stage and the identity stage it proves, which
    is what a sign-out takes."""
    session = await manager.sign_in.exchange_login(
        await manager.authenticate_login(request(), login.token), org_id
    )
    return (
        await manager.authenticate(request(), session.token),
        await manager.authenticate_login(request(), session.token),
    )


async def owner_of_team(
    manager: TenancyManagerInterface, email: str = "ann@ajax.example"
) -> TenantContext:
    """The owner of a team org, in a session there."""
    _, org = await manager.bootstrap(request(), "Ajax", "ajax", email, "Ann")
    return await enter(manager, await provider_login(manager, email), org.id)


# Where the browser goes.


async def test_the_sign_in_url_goes_to_the_provider_with_the_state(
    manager: TenancyManagerInterface,
) -> None:
    started = await manager.sign_in.sign_in_url(request(), CALLBACK, "s" * 32, sign_up=True)
    url = started.authorization_url
    # The verifier stays with the caller; the provider sees its digest.
    assert f"code_challenge={pkce_challenge(started.code_verifier)}" in url
    assert started.code_verifier not in url
    assert "state=" + "s" * 32 in url and "screen_hint=sign-up" in url
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A55173%2Fauth%2Fcallback" in url


async def test_a_redirect_that_is_not_this_environments_or_no_state_is_refused(
    manager: TenancyManagerInterface,
) -> None:
    with pytest.raises(ValidationFailed):
        await manager.sign_in.sign_in_url(request(), "https://evil.example/auth/callback", "s" * 32)
    with pytest.raises(ValidationFailed):
        await manager.sign_in.sign_in_url(request(), CALLBACK, "")


async def test_with_no_provider_every_sign_in_through_one_is_unavailable(
    storage: TenancyStorageMemoryImpl, infra: InfraLocalImpl, outbox: OutboxStorageMemoryImpl
) -> None:
    manager = build(storage, infra, outbox, None)
    with pytest.raises(Unavailable):
        await manager.sign_in.sign_in_url(request(), CALLBACK, "s" * 32)
    with pytest.raises(Unavailable):
        await manager.sign_in.sign_in_with_code(request(), "any")
    with pytest.raises(Unavailable):
        await manager.sign_in.start_device_sign_in(request())


# The code comes back.


async def test_a_first_sign_in_makes_the_person_with_their_personal_org(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    code = twin.issue_code("dee@example.test", first_name="Dee", last_name="Doe")
    login = await manager.sign_in.sign_in_with_code(request(), code)
    assert login.token.startswith("lgn_")
    [place] = login.memberships
    assert place.org.kind is OrgKind.PERSONAL and place.org.name == "Dee Doe"
    assert place.role is Role.OWNER and place.user.display_name == "Dee Doe"
    identity = await storage.read_identity_by_email_digest(email_digest("dee@example.test"))
    assert identity is not None
    assert (identity.issuer, identity.subject) == (TWIN_ISSUER, twin.user("dee@example.test").id)
    # A second sign-in finds the same person and the same one place.
    again = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@example.test"))
    assert [m.org.id for m in again.memberships] == [place.org.id]


async def test_a_person_the_seeding_made_is_linked_by_the_verified_email(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    _, org = await manager.bootstrap(request(), "Ajax", "ajax", "ann@example.test", "Ann")
    before = await storage.read_identity_by_email_digest(email_digest("ann@example.test"))
    assert before is not None and before.subject is None
    login = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("ann@example.test"))
    assert org.id in {m.org.id for m in login.memberships}
    linked = await storage.read_identity(before.id)
    assert linked is not None and linked.subject == twin.user("ann@example.test").id
    assert linked.issuer == TWIN_ISSUER


async def test_a_person_the_seeding_made_is_linked_whatever_the_case_of_the_address(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    """The seeding typed `Dee@Example.test` and the provider vouches for
    `dee@EXAMPLE.test`: one address, so one person, linked on the first
    sign-in, and nobody new."""
    _, org = await manager.bootstrap(request(), "Ajax", "ajax", "Dee@Example.test", "Dee")
    seeded = await storage.read_identity_by_email_digest(email_digest("dee@example.test"))
    assert seeded is not None and seeded.email == "dee@example.test"
    login = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@EXAMPLE.test"))
    assert org.id in {m.org.id for m in login.memberships}
    linked = await storage.read_identity(seeded.id)
    assert linked is not None and linked.subject == twin.user("dee@EXAMPLE.test").id
    assert await storage.count_orgs() == 2, "Ajax and Dee's personal org"


async def test_a_linked_person_is_found_by_the_subject_whatever_their_address(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    first = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@example.test"))
    person = twin.user("dee@example.test")
    twin.users[person.id] = person.model_copy(update={"email": "dee@new.example"})
    again = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@new.example"))
    assert {m.org.id for m in again.memberships} == {m.org.id for m in first.memberships}
    assert await storage.read_identity_by_email_digest(email_digest("dee@new.example")) is None


async def test_an_unverified_address_or_the_platforms_is_refused(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    with pytest.raises(EmailNotVerified):
        code = twin.issue_code("dee@example.test", email_verified=False)
        await manager.sign_in.sign_in_with_code(request(), code)
    with pytest.raises(InvalidCredential):
        code = twin.issue_code("smoke@platform.acme.invalid")
        await manager.sign_in.sign_in_with_code(request(), code)
    assert await storage.count_orgs() == 0


async def test_an_integration_acts_only_as_a_live_member_whose_address_is_proven(
    manager: TenancyManagerInterface,
    twin: IdentityProviderTwinImpl,
) -> None:
    """The context an integration's call acts under: the member's own role,
    found by the address in any case, and nobody for an address no sign-in
    proved, a person of another org, a removed member, or an unknown one."""
    owner, org = await manager.bootstrap(request(), "Ajax", "ajax", "ann@example.test", "Ann")
    _, bob, _ = await manager.add_member(request(), "ajax", "bob@example.test", "Bob", Role.MEMBER)
    await manager.add_member(request(), "ajax", "dee@example.test", "Dee", Role.ADMIN)
    _, beta = await manager.bootstrap(request(), "Beta", "beta", "cy@example.test", "Cy")
    for email in ("ann@example.test", "bob@example.test", "cy@example.test"):
        await manager.sign_in.sign_in_with_code(request(), twin.issue_code(email))

    ann = await manager.member_context(request(), org.id, "Ann@Example.TEST")
    assert ann is not None and ann.user_id == owner.user_id and ann.org_id == org.id
    assert ann.role is Role.OWNER and ann.security.permissions == permissions_of(Role.OWNER)
    assert ann.credential_kind is CredentialKind.INTERNAL
    found = await manager.member_context(request(), org.id, "bob@example.test")
    assert found is not None and found.user_id == bob.id
    assert found.role is Role.MEMBER and found.security.permissions == permissions_of(Role.MEMBER)

    # Dee is a member, but the seeding typed her address and no sign-in proved it.
    assert await manager.member_context(request(), org.id, "dee@example.test") is None
    await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@example.test"))
    dee = await manager.member_context(request(), org.id, "dee@example.test")
    assert dee is not None and dee.role is Role.ADMIN

    # Cy is proven, and a member of Beta, not of Ajax.
    assert await manager.member_context(request(), org.id, "cy@example.test") is None
    assert await manager.member_context(request(), beta.id, "cy@example.test") is not None
    assert await manager.member_context(request(), org.id, "nobody@example.test") is None

    await manager.members.remove_member(owner, bob.id)
    assert await manager.member_context(request(), org.id, "bob@example.test") is None


async def test_a_spent_code_is_refused(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    code = twin.issue_code("dee@example.test")
    await manager.sign_in.sign_in_with_code(request(), code)
    with pytest.raises(SignInRefused):
        await manager.sign_in.sign_in_with_code(request(), code)
    with pytest.raises(SignInRefused):
        await manager.sign_in.sign_in_with_code(request(), "never-issued")


# The device.


async def test_a_device_sign_in_waits_for_the_person_and_then_signs_them_in(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    started = await manager.sign_in.start_device_sign_in(request())
    assert started.user_code in started.verification_uri_complete
    with pytest.raises(SignInPending):
        await manager.sign_in.finish_device_sign_in(request(), started.device_code)
    twin.confirm_device(started.user_code, "dee@example.test")
    login = await manager.sign_in.finish_device_sign_in(request(), started.device_code)
    assert [m.org.kind for m in login.memberships] == [OrgKind.PERSONAL]
    with pytest.raises(SignInRefused):
        await manager.sign_in.finish_device_sign_in(request(), started.device_code)


async def test_a_device_sign_in_declined_or_expired_is_refused(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    declined = await manager.sign_in.start_device_sign_in(request())
    twin.confirm_device(declined.user_code, "dee@example.test", deny=True)
    with pytest.raises(SignInRefused):
        await manager.sign_in.finish_device_sign_in(request(), declined.device_code)
    expired = await manager.sign_in.start_device_sign_in(request())
    twin.expire_device(expired.user_code)
    with pytest.raises(SignInRefused):
        await manager.sign_in.finish_device_sign_in(request(), expired.device_code)


async def test_a_device_asked_too_often_is_told_to_slow_down(
    manager: TenancyManagerInterface,
    twin: IdentityProviderTwinImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from acme.integrations.exceptions import DeviceSlowDown

    async def slow(device_code: str, **_: object) -> None:
        raise DeviceSlowDown("slow down")

    monkeypatch.setattr(twin, "authenticate_device", slow)
    with pytest.raises(SignInSlowDown):
        await manager.sign_in.finish_device_sign_in(request(), "any")


# The local mint.


async def test_the_local_mint_is_not_there_unless_it_is_on(
    storage: TenancyStorageMemoryImpl, infra: InfraLocalImpl, outbox: OutboxStorageMemoryImpl
) -> None:
    off = build(storage, infra, outbox, None, local_login_mint=False)
    with pytest.raises(NotFound):
        await off.sign_in.mint_local_login(request(), "dee@example.test")
    assert await storage.count_orgs() == 0


async def test_the_local_mint_makes_a_person_once_and_then_finds_them(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    first = await manager.sign_in.mint_local_login(request(), "dee@example.test", "Dee")
    [place] = first.memberships
    assert place.org.personal and place.org.name == "Dee"
    again = await manager.sign_in.mint_local_login(request(), "dee@example.test")
    assert [m.org.id for m in again.memberships] == [place.org.id]
    with pytest.raises(ValidationFailed):
        await manager.sign_in.mint_local_login(request(), "not-an-address")
    with pytest.raises(ValidationFailed):
        await manager.sign_in.mint_local_login(request(), "smoke@platform.acme.invalid")
    assert await storage.count_orgs() == 1


async def test_the_local_mint_finds_a_person_in_any_case(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    first = await manager.sign_in.mint_local_login(request(), "Dee@Example.test", "Dee")
    [place] = first.memberships
    assert place.user.email == "dee@example.test"
    again = await manager.sign_in.mint_local_login(request(), "DEE@example.TEST")
    assert [m.org.id for m in again.memberships] == [place.org.id]
    assert await storage.count_orgs() == 1


# Invitations.


async def test_an_invitation_is_sent_through_the_provider_and_listed(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.ADMIN)
    assert invitation.state is InvitationState.PENDING and invitation.role is Role.ADMIN
    assert invitation.created_by == ann.user_id
    [sent] = twin.sent
    assert sent.email == "bob@ajax.example" and sent.id == invitation.provider_invitation_id
    # The org's organization at the provider was made once and kept.
    org = await storage.read_org(ann.org_id)
    assert org is not None and org.provider_org_id is not None
    assert org.provider_org_id == sent.organization_id
    assert twin.organizations[org.provider_org_id].external_id == str(org.id)
    await manager.members.invite_member(ann, "cat@ajax.example", Role.MEMBER)
    assert len(twin.organizations) == 1
    page = await manager.members.get_invitations(ann, None, limit=1)
    assert [i.email for i in page.items] == ["cat@ajax.example"] and page.has_more
    rest = await manager.members.get_invitations(ann, page.items[-1].id, limit=1)
    assert [i.email for i in rest.items] == ["bob@ajax.example"] and not rest.has_more


async def test_an_invitation_needs_a_member_manager_and_a_role_at_most_theirs(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    ann = await owner_of_team(manager)
    await manager.add_member(request(), "ajax", "vic@ajax.example", "Vic", Role.ADMIN)
    vic = await enter(manager, await provider_login(manager, "vic@ajax.example"), ann.org_id)
    with pytest.raises(NotAuthorized):
        await manager.members.invite_member(vic, "own@ajax.example", Role.OWNER)
    await manager.add_member(request(), "ajax", "mem@ajax.example", "Mem", Role.MEMBER)
    mem = await enter(manager, await provider_login(manager, "mem@ajax.example"), ann.org_id)
    with pytest.raises(NotAuthorized):
        await manager.members.invite_member(mem, "x@ajax.example", Role.VIEWER)
    for email, role in (
        ("x@ajax.example", Role.SERVICE),
        ("smoke@platform.acme.invalid", Role.MEMBER),
        ("not-an-address", Role.MEMBER),
    ):
        with pytest.raises(ValidationFailed):
            await manager.members.invite_member(ann, email, role)
    assert twin.sent == []


async def test_a_member_or_an_open_invitation_is_not_invited_again(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    ann = await owner_of_team(manager)
    with pytest.raises(Conflict):
        await manager.members.invite_member(ann, "ann@ajax.example", Role.MEMBER)
    await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER)
    with pytest.raises(Conflict):
        await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER)
    assert len(twin.sent) == 1


async def test_an_address_is_invited_once_in_any_case(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    """The invitation keeps the address folded and sends it so. Another
    spelling of a pending invitation's address, or of a member's, is the
    same address."""
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "Bob@Ajax.example", Role.MEMBER)
    assert invitation.email == "bob@ajax.example"
    [sent] = twin.sent
    assert sent.email == "bob@ajax.example"
    with pytest.raises(Conflict):
        await manager.members.invite_member(ann, "bob@AJAX.example", Role.MEMBER)
    with pytest.raises(Conflict):
        await manager.members.invite_member(ann, "ANN@ajax.example", Role.MEMBER)
    assert len(twin.sent) == 1


async def test_an_expired_invitation_is_replaced(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    ann = await owner_of_team(manager)
    first = await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER)
    await storage.write_invitation(
        ann.org_id, first.model_copy(update={"expires_at": utcnow() - timedelta(days=1)})
    )
    twin.invitations[first.provider_invitation_id] = twin.invitations[
        first.provider_invitation_id
    ].model_copy(update={"state": ProvidedState.EXPIRED})
    second = await manager.members.invite_member(ann, "bob@ajax.example", Role.ADMIN)
    assert second.id != first.id and second.role is Role.ADMIN
    closed = await storage.read_invitation(ann.org_id, first.id)
    assert closed is not None and closed.state is InvitationState.REVOKED
    assert [i.id for i in (await manager.members.get_invitations(ann, None, 10)).items] == [
        second.id
    ]


async def test_a_rerun_under_one_attempt_answers_with_the_invitation_it_made(
    manager: TenancyManagerInterface,
    markers: IdempotencyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    ann = await owner_of_team(manager)
    target, attempt_id = new_id(), new_id()
    await markers.write_record(
        ann.org_id,
        IdempotencyRecord(
            id=new_id(),
            created_at=utcnow(),
            user_id=ann.user_id,
            key="invite-bob",
            request_digest="digest",
            target_id=target,
            attempt_id=attempt_id,
        ),
    )
    attempt = Attempt(target_id=target, attempt_id=attempt_id)
    first = await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER, attempt)
    again = await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER, attempt)
    assert first.id == again.id == target and len(twin.sent) == 1


async def test_an_invitation_pending_at_the_provider_is_adopted(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    """An earlier attempt sent it and lost its answer: the provider refuses a
    second, and the one it holds is the one recorded."""
    ann = await owner_of_team(manager)
    await manager.members.invite_member(ann, "cat@ajax.example", Role.MEMBER)
    org = await storage.read_org(ann.org_id)
    assert org is not None and org.provider_org_id is not None
    lost = await twin.send_invitation(
        email="bob@ajax.example", organization_id=org.provider_org_id, expires_in_days=7
    )
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER)
    assert invitation.provider_invitation_id == lost.id


async def test_an_invitation_is_sent_again_or_revoked_while_pending(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER)
    resent = await manager.members.resend_invitation(ann, invitation.id)
    assert resent.id == invitation.id and len(twin.sent) == 2
    revoked = await manager.members.revoke_invitation(ann, invitation.id)
    assert revoked.state is InvitationState.REVOKED
    assert twin.invitations[invitation.provider_invitation_id].state is ProvidedState.REVOKED
    with pytest.raises(InvitationClosed):
        await manager.members.revoke_invitation(ann, invitation.id)
    with pytest.raises(InvitationClosed):
        await manager.members.resend_invitation(ann, invitation.id)
    with pytest.raises(NotFound):
        await manager.members.revoke_invitation(ann, new_id())
    assert (await manager.members.get_invitations(ann, None, 10)).items == ()


async def test_an_accepted_invitation_lands_the_membership_with_its_role(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.ADMIN)
    code = twin.accept_invitation(invitation.provider_invitation_id)
    login = await manager.sign_in.sign_in_with_code(request(), code)
    [place] = [m for m in login.memberships if m.org.id == ann.org_id]
    assert place.role is Role.ADMIN
    assert place.user.created_by == ann.user_id, "recorded as the inviter's"
    accepted = await storage.read_invitation(ann.org_id, invitation.id)
    assert accepted is not None and accepted.state is InvitationState.ACCEPTED
    assert accepted.accepted_user_id == place.user.id
    assert any(m.org.personal for m in login.memberships)
    assert (await manager.members.get_invitations(ann, None, 10)).items == ()


async def test_an_invitation_accepted_with_another_address_of_the_domain_lands_it(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.MEMBER)
    code = twin.accept_invitation(invitation.provider_invitation_id, "robert@ajax.example")
    login = await manager.sign_in.sign_in_with_code(request(), code)
    [place] = [m for m in login.memberships if m.org.id == ann.org_id]
    assert place.user.email == "robert@ajax.example" and place.role is Role.MEMBER


async def test_a_member_accepting_an_invitation_keeps_their_place(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.ADMIN)
    _, bob, _ = await manager.add_member(request(), "ajax", "bob@ajax.example", "Bob", Role.VIEWER)
    calls = counted(twin, monkeypatch)
    login = await manager.sign_in.sign_in_with_code(
        request(), twin.accept_invitation(invitation.provider_invitation_id)
    )
    [place] = [m for m in login.memberships if m.org.id == ann.org_id]
    assert place.user.id == bob.id and place.role is Role.VIEWER
    closed = await storage.read_invitation(ann.org_id, invitation.id)
    assert closed is not None and closed.state is InvitationState.ACCEPTED
    assert closed.accepted_user_id == bob.id
    # A member with an invitation to their address pending: the invitations
    # are read, and the organization is not.
    assert calls == {"accepted_invitation": 1}


# A signed-in person's own invitations.


async def team_owner(
    manager: TenancyManagerInterface, name: str, slug: str, email: str
) -> TenantContext:
    _, org = await manager.bootstrap(request(), name, slug, email, name + " Owner")
    return await enter(manager, await provider_login(manager, email), org.id)


async def proven(manager: TenancyManagerInterface, email: str) -> IdentityContext:
    """The identity stage of a person who signed in through the provider,
    which verified their address, with no invitation's link."""
    login = await provider_login(manager, email)
    return await manager.authenticate_login(request(), login.token)


async def test_a_person_reads_the_open_invitations_sent_to_their_verified_address(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    """Across orgs, at the identity stage: each with its org's name, its
    role, and who invited them, and never one sent to another address."""
    ann = await team_owner(manager, "Ajax", "ajax", "ann@ajax.example")
    dan = await team_owner(manager, "Bolt", "bolt", "dan@bolt.example")
    eve = await team_owner(manager, "Cove", "cove", "eve@cove.example")
    in_ajax = await manager.members.invite_member(ann, "Bob@Mail.example", Role.ADMIN)
    in_bolt = await manager.members.invite_member(dan, "bob@mail.example", Role.VIEWER)
    other = await manager.members.invite_member(eve, "zed@mail.example", Role.MEMBER)
    bob = await proven(manager, "bob@mail.example")

    page = await manager.sign_in.get_identity_invitations(bob, None, limit=10)
    assert [(i.id, i.org_id, i.org_name, i.role) for i in page.items] == [
        (in_bolt.id, dan.org_id, "Bolt", Role.VIEWER),
        (in_ajax.id, ann.org_id, "Ajax", Role.ADMIN),
    ], "both, newest first"
    assert [(i.invited_by_name, i.invited_by_email) for i in page.items] == [
        ("Bolt Owner", "dan@bolt.example"),
        ("Ajax Owner", "ann@ajax.example"),
    ]
    assert other.id not in {i.id for i in page.items} and not page.has_more
    # A page at a time, by the id the last one ended on.
    first = await manager.sign_in.get_identity_invitations(bob, None, limit=1)
    assert [i.id for i in first.items] == [in_bolt.id] and first.has_more
    rest = await manager.sign_in.get_identity_invitations(bob, first.items[-1].id, limit=1)
    assert [i.id for i in rest.items] == [in_ajax.id] and not rest.has_more
    # The person of the other address reads their own alone.
    zed = await proven(manager, "zed@mail.example")
    theirs = await manager.sign_in.get_identity_invitations(zed, None, limit=10)
    assert [i.id for i in theirs.items] == [other.id]
    # Only the open ones: a revoked one and an expired one are not listed.
    await manager.members.revoke_invitation(ann, in_ajax.id)
    await storage.write_invitation(
        dan.org_id, in_bolt.model_copy(update={"expires_at": utcnow() - timedelta(minutes=1)})
    )
    assert (await manager.sign_in.get_identity_invitations(bob, None, limit=10)).items == ()


async def test_an_address_no_sign_in_proved_reads_and_accepts_no_invitation(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    """A login the local mint made names an address and proves none, and so
    does a credential issued before credentials kept the address. The
    invitation waits for the sign-in in which the provider verifies it."""
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@mail.example", Role.ADMIN)
    minted = await manager.sign_in.mint_local_login(request(), "bob@mail.example")
    claimed = await manager.authenticate_login(request(), minted.token)
    identity = await storage.read_identity(claimed.identity_id)
    assert identity is not None and identity.subject is None

    assert (await manager.sign_in.get_identity_invitations(claimed, None, limit=10)).items == ()
    with pytest.raises(NotFound):
        await manager.sign_in.accept_invitation(claimed, invitation.id)
    still = await storage.read_invitation(ann.org_id, invitation.id)
    assert still is not None and still.state is InvitationState.PENDING
    places = await manager.sign_in.get_identity_memberships(claimed, None, limit=10)
    assert ann.org_id not in {m.org.id for m in places.items}
    # The same person, once the provider verified the address, reads it.
    bob = await proven(manager, "bob@mail.example")
    assert bob.identity_id == claimed.identity_id
    page = await manager.sign_in.get_identity_invitations(bob, None, limit=10)
    assert [i.id for i in page.items] == [invitation.id]
    # The identity is linked now, and a credential that proved no address
    # still reads none and accepts none: the mint's, and one that kept none.
    again = await manager.sign_in.mint_local_login(request(), "bob@mail.example")
    minted_again = await manager.authenticate_login(request(), again.token)
    found = await storage.read_auth_session_by_id(bob.credential_id)
    assert found is not None and found[1].proven_email == "bob@mail.example"
    await storage.write_auth_session(found[0], found[1].model_copy(update={"proven_email": None}))
    for unproven in (minted_again, bob):
        assert unproven.identity_id == claimed.identity_id
        assert (
            await manager.sign_in.get_identity_invitations(unproven, None, limit=10)
        ).items == ()
        with pytest.raises(NotFound):
            await manager.sign_in.accept_invitation(unproven, invitation.id)
    still = await storage.read_invitation(ann.org_id, invitation.id)
    assert still is not None and still.state is InvitationState.PENDING


async def test_the_invitations_are_those_of_the_address_the_sign_in_proved(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    """A person who changed their address at the provider keeps their
    identity, which still holds the address it was made with. Their next
    sign-in proves the new address alone: the invitation sent to it is
    listed and accepted, and the one sent to the address they no longer
    hold is neither, whoever holds it now."""
    ann = await team_owner(manager, "Ajax", "ajax", "ann@ajax.example")
    before = await proven(manager, "bob@corp.example")
    user = twin.user("bob@corp.example")
    twin.users[user.id] = user.model_copy(update={"email": "bob@home.example"})
    to_old = await manager.members.invite_member(ann, "bob@corp.example", Role.ADMIN)
    to_new = await manager.members.invite_member(ann, "Bob@Home.example", Role.VIEWER)
    bob = await proven(manager, "bob@home.example")
    identity = await storage.read_identity(bob.identity_id)
    assert bob.identity_id == before.identity_id
    assert identity is not None and identity.email == "bob@corp.example"

    page = await manager.sign_in.get_identity_invitations(bob, None, limit=10)
    assert [i.id for i in page.items] == [to_new.id]
    with pytest.raises(NotFound):
        await manager.sign_in.accept_invitation(bob, to_old.id)
    untouched = await storage.read_invitation(ann.org_id, to_old.id)
    assert untouched is not None and untouched.state is InvitationState.PENDING
    # The session exchanged from the sign-in carries the address it proved.
    personal = (await manager.sign_in.get_identity_memberships(bob, None, limit=10)).items[0]
    _, staged = await signed_in_at(
        manager, await provider_login(manager, "bob@home.example"), personal.org.id
    )
    page = await manager.sign_in.get_identity_invitations(staged, None, limit=10)
    assert [i.id for i in page.items] == [to_new.id]
    place = await manager.sign_in.accept_invitation(staged, to_new.id)
    assert place.org.id == ann.org_id and place.role is Role.VIEWER
    members = await storage.read_users_by_identity(bob.identity_id, 10)
    assert [org_id for org_id, _ in members].count(ann.org_id) == 1


async def test_an_accept_that_overlaps_a_revoke_lands_no_membership(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The invitation is revoked after the accept read it pending and before
    it writes: the accept answers closed, and the person holds no place."""
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@mail.example", Role.ADMIN)
    bob = await proven(manager, "bob@mail.example")
    create_member = storage.create_member

    async def revoked_first(*args: Any, **kwargs: Any) -> None:
        await manager.members.revoke_invitation(ann, invitation.id)
        await create_member(*args, **kwargs)

    monkeypatch.setattr(storage, "create_member", revoked_first)
    with pytest.raises(InvitationClosed):
        await manager.sign_in.accept_invitation(bob, invitation.id)
    stored = await storage.read_invitation(ann.org_id, invitation.id)
    assert stored is not None and stored.state is InvitationState.REVOKED
    places = await manager.sign_in.get_identity_memberships(bob, None, limit=10)
    assert ann.org_id not in {m.org.id for m in places.items}
    # And a revoke after an accept answers closed, never over the member.
    monkeypatch.setattr(storage, "create_member", create_member)
    second = await manager.members.invite_member(ann, "bob@mail.example", Role.MEMBER)
    read = storage.read_invitation

    async def accepted_first(org_id: UUID, invitation_id: UUID) -> Any:
        pending = await read(org_id, invitation_id)
        await manager.sign_in.accept_invitation(bob, second.id)
        return pending

    monkeypatch.setattr(storage, "read_invitation", accepted_first)
    with pytest.raises(InvitationClosed):
        await manager.members.revoke_invitation(ann, second.id)
    monkeypatch.setattr(storage, "read_invitation", read)
    stored = await storage.read_invitation(ann.org_id, second.id)
    assert stored is not None and stored.state is InvitationState.ACCEPTED


async def test_accepting_an_invitation_signed_in_lands_the_membership_once_under_the_gate(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The accept lands through `add_member_to`, the one create that asks the
    org's gate: a gate that refuses leaves nothing written, and one that
    admits is asked once, however often the person accepts."""
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@mail.example", Role.ADMIN)
    bob = await proven(manager, "bob@mail.example")
    asked: list[UUID] = []
    full = True

    async def gate() -> tuple[Any, ...]:
        asked.append(ann.org_id)
        if full:
            raise Conflict("the org is full")
        return ()

    async def gated(*args: Any, **kwargs: Any) -> Any:
        assert kwargs["org_id"] == ann.org_id and kwargs["invitation"] is not None
        return await add_member_to(*args, admission=gate, **kwargs)

    monkeypatch.setattr(sign_in_impl, "add_member_to", gated)

    with pytest.raises(Conflict):
        await manager.sign_in.accept_invitation(bob, invitation.id)
    refused = await storage.read_invitation(ann.org_id, invitation.id)
    assert refused is not None and refused.state is InvitationState.PENDING
    assert twin.invitations[invitation.provider_invitation_id].state is ProvidedState.PENDING
    places = await manager.sign_in.get_identity_memberships(bob, None, limit=10)
    assert ann.org_id not in {m.org.id for m in places.items}, "nothing around the gate"

    full = False
    place = await manager.sign_in.accept_invitation(bob, invitation.id)
    assert place.org.id == ann.org_id and place.role is Role.ADMIN
    assert place.user.created_by == ann.user_id, "recorded as the inviter's"
    accepted = await storage.read_invitation(ann.org_id, invitation.id)
    assert accepted is not None and accepted.state is InvitationState.ACCEPTED
    assert accepted.accepted_user_id == place.user.id
    # The provider's link stops working, and the place is one the exchange enters.
    assert twin.invitations[invitation.provider_invitation_id].state is ProvidedState.REVOKED
    assert (await manager.sign_in.exchange_login(bob, ann.org_id)).token

    # The accept again answers the place it made: no second membership, and
    # the gate is not asked again.
    again = await manager.sign_in.accept_invitation(
        await proven(manager, "bob@mail.example"), invitation.id
    )
    assert again == place and len(asked) == 2
    members = await storage.read_users_by_identity(bob.identity_id, 10)
    assert [org_id for org_id, _ in members].count(ann.org_id) == 1
    assert (await manager.sign_in.get_identity_invitations(bob, None, limit=10)).items == ()
    assert (await manager.members.get_invitations(ann, None, 10)).items == ()


async def test_a_closed_or_expired_invitation_or_one_for_another_address_is_not_accepted(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    ann = await owner_of_team(manager)
    revoked = await manager.members.invite_member(ann, "bob@mail.example", Role.MEMBER)
    await manager.members.revoke_invitation(ann, revoked.id)
    bob = await proven(manager, "bob@mail.example")
    with pytest.raises(InvitationClosed):
        await manager.sign_in.accept_invitation(bob, revoked.id)

    expired = await manager.members.invite_member(ann, "bob@mail.example", Role.MEMBER)
    await storage.write_invitation(
        ann.org_id, expired.model_copy(update={"expires_at": utcnow() - timedelta(minutes=1)})
    )
    with pytest.raises(InvitationClosed):
        await manager.sign_in.accept_invitation(bob, expired.id)

    theirs = await manager.members.invite_member(ann, "zed@mail.example", Role.OWNER)
    with pytest.raises(NotFound):
        await manager.sign_in.accept_invitation(bob, theirs.id)
    with pytest.raises(NotFound):
        await manager.sign_in.accept_invitation(bob, new_id())
    untouched = await storage.read_invitation(ann.org_id, theirs.id)
    assert untouched is not None and untouched.state is InvitationState.PENDING
    places = await manager.sign_in.get_identity_memberships(bob, None, limit=10)
    assert ann.org_id not in {m.org.id for m in places.items}


# Single sign-on.


async def test_the_single_sign_on_link_is_a_team_orgs_for_a_member_manager(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    ann = await owner_of_team(manager)
    link = await manager.members.sso_setup_link(ann, "sso", SETTINGS)
    org = await storage.read_org(ann.org_id)
    assert org is not None and org.provider_org_id is not None
    assert f"organization={org.provider_org_id}" in link and "intent=sso" in link
    with pytest.raises(ValidationFailed):
        await manager.members.sso_setup_link(ann, "sso", "https://evil.example/settings")
    login = await provider_login(manager, "ann@ajax.example")
    personal = next(m.org for m in login.memberships if m.org.personal)
    in_personal = await enter(manager, login, personal.id)
    with pytest.raises(ValidationFailed):
        await manager.members.sso_setup_link(in_personal, "sso", SETTINGS)
    await manager.add_member(request(), "ajax", "mem@ajax.example", "Mem", Role.MEMBER)
    mem = await enter(manager, await provider_login(manager, "mem@ajax.example"), ann.org_id)
    with pytest.raises(NotAuthorized):
        await manager.members.sso_setup_link(mem, "domain_verification", SETTINGS)


async def provider_org(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl, ctx: TenantContext
) -> Org:
    await manager.members.sso_setup_link(ctx, "sso", SETTINGS)
    org = await storage.read_org(ctx.org_id)
    assert org is not None and org.provider_org_id is not None
    return org


async def test_a_single_sign_on_in_a_verified_domain_lands_a_member(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    ann = await owner_of_team(manager)
    org = await provider_org(manager, storage, ann)
    assert org.provider_org_id is not None
    twin.verify_domain(org.provider_org_id, "Ajax.Example")
    code = twin.issue_code("eve@ajax.example", organization_id=org.provider_org_id, via_sso=True)
    login = await manager.sign_in.sign_in_with_code(request(), code)
    [place] = [m for m in login.memberships if m.org.id == org.id]
    assert place.role is Role.MEMBER


async def test_a_single_sign_on_outside_a_verified_domain_lands_nothing(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    ann = await owner_of_team(manager)
    org = await provider_org(manager, storage, ann)
    assert org.provider_org_id is not None
    for email, via_sso in (("eve@ajax.example", True), ("mal@other.example", True)):
        if email.endswith("other.example"):
            twin.verify_domain(org.provider_org_id, "ajax.example")
        code = twin.issue_code(email, organization_id=org.provider_org_id, via_sso=via_sso)
        login = await manager.sign_in.sign_in_with_code(request(), code)
        assert org.id not in {m.org.id for m in login.memberships}
    # Verified, but not through the org's single sign-on: nothing either.
    code = twin.issue_code("sam@ajax.example", organization_id=org.provider_org_id)
    login = await manager.sign_in.sign_in_with_code(request(), code)
    assert org.id not in {m.org.id for m in login.memberships}


async def test_a_personal_org_never_gets_a_member_through_single_sign_on(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
) -> None:
    login = await provider_login(manager, "ann@ajax.example", "Ann")
    personal = login.memberships[0].org
    ann = await enter(manager, login, personal.id)
    # Invited into the personal org, its organization at the provider exists.
    await manager.members.invite_member(ann, "friend@ajax.example", Role.MEMBER)
    org = await storage.read_org(personal.id)
    assert org is not None and org.provider_org_id is not None
    twin.verify_domain(org.provider_org_id, "ajax.example")
    code = twin.issue_code("eve@ajax.example", organization_id=org.provider_org_id, via_sso=True)
    eve = await manager.sign_in.sign_in_with_code(request(), code)
    assert personal.id not in {m.org.id for m in eve.memberships}


async def test_an_organization_that_names_no_living_org_joins_nothing(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    stray = await twin.ensure_organization(external_id="not-a-uuid", name="Stray")
    twin.verify_domain(stray.id, "ajax.example")
    code = twin.issue_code("eve@ajax.example", organization_id=stray.id, via_sso=True)
    login = await manager.sign_in.sign_in_with_code(request(), code)
    assert [m.org.kind for m in login.memberships] == [OrgKind.PERSONAL]


# A sign-in through an organization asks the provider only what it must.


def counted(twin: IdentityProviderTwinImpl, monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """How many times a sign-in asked the provider for the organization and
    for the invitation the person accepted."""
    calls: Counter[str] = Counter()
    for name in ("get_organization", "accepted_invitation"):
        real = getattr(twin, name)

        async def call(*args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            calls[_name] += 1
            return await _real(*args, **kwargs)

        monkeypatch.setattr(twin, name, call)
    return calls


async def test_a_member_signing_in_through_the_organization_asks_the_provider_nothing(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann = await owner_of_team(manager)
    invitation = await manager.members.invite_member(ann, "bob@ajax.example", Role.ADMIN)
    await manager.members.invite_member(ann, "cy@ajax.example", Role.MEMBER)
    calls = counted(twin, monkeypatch)
    code = twin.accept_invitation(invitation.provider_invitation_id)
    await manager.sign_in.sign_in_with_code(request(), code)
    # A new invitee: the organization once, the invitations once.
    assert calls == {"get_organization": 1, "accepted_invitation": 1}
    org = await storage.read_org(ann.org_id)
    assert org is not None and org.provider_org_id is not None
    twin.verify_domain(org.provider_org_id, "ajax.example")
    calls.clear()
    for via_sso in (False, True):
        code = twin.issue_code(
            "bob@ajax.example", organization_id=org.provider_org_id, via_sso=via_sso
        )
        login = await manager.sign_in.sign_in_with_code(request(), code)
        [place] = [m for m in login.memberships if m.org.id == ann.org_id]
        assert place.role is Role.ADMIN
    assert calls == {}


async def test_a_removed_member_signing_in_through_the_organization_is_looked_up(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann = await owner_of_team(manager)
    org = await provider_org(manager, storage, ann)
    assert org.provider_org_id is not None
    twin.verify_domain(org.provider_org_id, "ajax.example")
    code = twin.issue_code("eve@ajax.example", organization_id=org.provider_org_id, via_sso=True)
    login = await manager.sign_in.sign_in_with_code(request(), code)
    [place] = [m for m in login.memberships if m.org.id == org.id]
    await manager.members.remove_member(ann, place.user.id)
    calls = counted(twin, monkeypatch)
    code = twin.issue_code("eve@ajax.example", organization_id=org.provider_org_id, via_sso=True)
    login = await manager.sign_in.sign_in_with_code(request(), code)
    assert org.id in {m.org.id for m in login.memberships}
    # No invitation is pending in the org, so the provider's are not read.
    assert calls == {"get_organization": 1}


# Signing out ends the provider's session too.


async def test_a_sign_out_answers_the_providers_logout_for_the_session_the_sign_in_left(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    code = twin.issue_code("dee@example.test")
    login = await manager.sign_in.sign_in_with_code(request(), code)
    org_id = login.memberships[0].org.id
    first = await manager.sign_in.exchange_login(
        await manager.authenticate_login(request(), login.token), org_id
    )
    # A switch ends the session presented and carries the provider's session on.
    switched = await manager.sign_in.exchange_login(
        await manager.authenticate_login(request(), first.token), org_id
    )
    ictx = await manager.authenticate_login(request(), switched.token)
    signed_out = await manager.sign_in.logout(ictx, SIGNED_OUT)
    assert signed_out.auth_session.revoked_at is not None
    url = signed_out.provider_logout_url
    assert url is not None and url.startswith(f"{TWIN_LOGOUT}?")
    assert "session_id=twin_session_" in url
    assert "return_to=http%3A%2F%2Flocalhost%3A55173%2Fsigned-out" in url
    with pytest.raises(CredentialExpired):
        await manager.authenticate(request(), switched.token)


async def test_a_sign_out_with_no_return_leaves_it_to_the_providers_default(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    login = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@example.test"))
    _, ictx = await signed_in_at(manager, login, login.memberships[0].org.id)
    url = (await manager.sign_in.logout(ictx)).provider_logout_url
    assert url is not None and "session_id=" in url and "return_to" not in url


async def test_a_sign_out_to_a_return_not_listed_is_refused_and_ends_nothing(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    login = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@example.test"))
    ctx, ictx = await signed_in_at(manager, login, login.memberships[0].org.id)
    with pytest.raises(ValidationFailed):
        await manager.sign_in.logout(ictx, "https://elsewhere.example/signed-out")
    assert [s.id for s in await manager.credentials.get_auth_sessions(ctx, limit=10)] == [
        ctx.security.credential_id
    ]


async def test_a_device_sign_in_or_a_minted_login_signs_out_of_acme_alone(
    manager: TenancyManagerInterface, twin: IdentityProviderTwinImpl
) -> None:
    started = await manager.sign_in.start_device_sign_in(request())
    twin.confirm_device(started.user_code, "dee@example.test")
    device = await manager.sign_in.finish_device_sign_in(request(), started.device_code)
    _, ictx = await signed_in_at(manager, device, device.memberships[0].org.id)
    assert (await manager.sign_in.logout(ictx, SIGNED_OUT)).provider_logout_url is None
    local = await manager.sign_in.mint_local_login(request(), "eve@example.test")
    _, ictx = await signed_in_at(manager, local, local.memberships[0].org.id)
    assert (await manager.sign_in.logout(ictx, SIGNED_OUT)).provider_logout_url is None


async def test_a_provider_this_process_cannot_reach_leaves_acme_signed_out(
    manager: TenancyManagerInterface,
    twin: IdentityProviderTwinImpl,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from acme.integrations.exceptions import ProviderUnavailable

    login = await manager.sign_in.sign_in_with_code(request(), twin.issue_code("dee@example.test"))
    _, ictx = await signed_in_at(manager, login, login.memberships[0].org.id)

    def unreachable(*, session_id: str, return_to: str | None) -> str:
        raise ProviderUnavailable("no identity provider is configured")

    monkeypatch.setattr(twin, "logout_url", unreachable)
    signed_out = await manager.sign_in.logout(ictx, SIGNED_OUT)
    assert signed_out.auth_session.revoked_at is not None and signed_out.provider_logout_url is None
