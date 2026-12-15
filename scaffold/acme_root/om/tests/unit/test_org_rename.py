"""An owner or an admin renames their org: who may, what a name must be, how
the rename is announced, what the identity provider's organization is called
after it, and what a deletion confirms against, over the memory storage and
the identity provider's twin."""

import pytest
from unit.test_org_deletion import SpyRelay, ajax, dev, manager, relay, request, storage, twin

from acme.integrations.identity.twin import IdentityProviderTwinImpl
from acme.om.context import Role
from acme.om.exceptions import NotAuthorized, Unavailable, ValidationFailed
from acme.om.tenancy import TenancyManagerInterface
from acme.om.tenancy.rules import MAX_ORG_NAME_LENGTH
from acme.om.tenancy.storage.impl.memory import TenancyStorageMemoryImpl

from contracts.signing_in import provider_login

__all__ = ["manager", "relay", "storage", "twin"]  # the fixtures this module's tests take


async def test_an_owner_and_an_admin_rename_the_org_and_nobody_else(
    manager: TenancyManagerInterface,
) -> None:
    org = await ajax(manager)
    await manager.add_member(request(), "ajax", "vee@example.test", "Vee", Role.VIEWER)
    ann = await dev(manager, "ann@example.test", org.id)
    cid = await dev(manager, "cid@example.test", org.id)
    bob = await dev(manager, "bob@example.test", org.id)
    vee = await dev(manager, "vee@example.test", org.id)

    renamed = await manager.org.rename_org(ann, "  Ajax Labs ")
    # The name is kept without its surrounding space; the slug is the org's address and stays.
    assert (renamed.name, renamed.slug, renamed.updated_by) == ("Ajax Labs", "ajax", ann.user_id)
    assert (await manager.org.rename_org(cid, "Ajax Works")).name == "Ajax Works"

    for refused in (bob, vee):
        with pytest.raises(NotAuthorized):
            await manager.org.rename_org(refused, "Bob's")
    assert (await manager.org.get_org(ann)).name == "Ajax Works"


async def test_a_name_a_new_org_could_not_have_is_refused_and_changes_nothing(
    manager: TenancyManagerInterface, relay: SpyRelay
) -> None:
    org = await ajax(manager)
    ann = await dev(manager, "ann@example.test", org.id)
    relay.rows.clear()
    for name in ("", "   ", "x" * (MAX_ORG_NAME_LENGTH + 1)):
        with pytest.raises(ValidationFailed):
            await manager.org.rename_org(ann, name)
        # A new org is held to the same.
        with pytest.raises(ValidationFailed):
            await manager.org.create_org(ann, name, None)
    assert await manager.org.get_org(ann) == org
    assert relay.rows == []
    # The longest name a new org may have is one a rename may give.
    longest = "x" * MAX_ORG_NAME_LENGTH
    assert (await manager.org.rename_org(ann, longest)).name == longest


async def test_a_rename_is_announced_and_every_read_of_the_org_carries_the_new_name(
    manager: TenancyManagerInterface, relay: SpyRelay
) -> None:
    org = await ajax(manager)
    ann = await dev(manager, "ann@example.test", org.id)
    bob = await dev(manager, "bob@example.test", org.id)
    relay.rows.clear()

    await manager.org.rename_org(ann, "Ajax Labs")

    assert [(row.kind, row.org_id, row.target_id, row.actor_id) for row in relay.rows] == [
        ("tenancy.org.updated", org.id, org.id, ann.user_id)
    ]
    # Another member's session reads it, with no sign-out: `me`, and the list of places.
    assert (await manager.org.get_me(bob)).org.name == "Ajax Labs"
    login = await provider_login(manager, "bob@example.test")
    assert "Ajax Labs" in {m.org.name for m in login.memberships}
    # The same name again is no change, and announces none.
    relay.rows.clear()
    await manager.org.rename_org(ann, "Ajax Labs")
    assert relay.rows == []


async def test_a_personal_org_is_renamed_by_its_person(manager: TenancyManagerInterface) -> None:
    ann = await dev(manager, "ann@example.test")
    renamed = await manager.org.rename_org(ann, "Ann's desk")
    assert renamed.personal and renamed.name == "Ann's desk"


async def test_the_identity_providers_organization_takes_the_name_first(
    manager: TenancyManagerInterface,
    storage: TenancyStorageMemoryImpl,
    twin: IdentityProviderTwinImpl,
    relay: SpyRelay,
) -> None:
    org = await ajax(manager)
    ann = await dev(manager, "ann@example.test", org.id)
    await manager.members.invite_member(ann, "dee@example.test", Role.MEMBER)
    provider_org_id = (await manager.org.get_org(ann)).provider_org_id
    assert provider_org_id is not None, "the invitation made the provider's organization"
    assert twin.organizations[provider_org_id].name == "Ajax"
    relay.rows.clear()

    # A provider out of reach refuses the rename, and nothing is written.
    twin.unavailable_for = 1
    with pytest.raises(Unavailable):
        await manager.org.rename_org(ann, "Ajax Labs")
    stored = await storage.read_org(org.id)
    assert stored is not None and stored.name == "Ajax"
    assert twin.organizations[provider_org_id].name == "Ajax"
    assert relay.rows == []

    await manager.org.rename_org(ann, "Ajax Labs")
    assert twin.organizations[provider_org_id].name == "Ajax Labs"
    assert (await manager.org.get_org(ann)).provider_org_id == provider_org_id


async def test_a_deletion_confirms_against_the_name_as_it_stands(
    manager: TenancyManagerInterface, storage: TenancyStorageMemoryImpl
) -> None:
    org = await ajax(manager)
    ann = await dev(manager, "ann@example.test", org.id)
    await manager.org.rename_org(ann, "Ajax Labs")
    with pytest.raises(ValidationFailed):
        await manager.org.delete_org(ann, "Ajax")
    assert await storage.count_members(org.id) == 3
    await manager.org.delete_org(ann, "Ajax Labs")
    assert await storage.count_members(org.id) == 0
