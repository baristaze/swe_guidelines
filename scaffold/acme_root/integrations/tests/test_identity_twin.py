"""The identity provider's twin speaks the interface's shapes and plays the
person's side a test drives."""

from urllib.parse import parse_qs, urlparse

import pytest

from acme.integrations.exceptions import (
    DeliveryRefused,
    DeviceDenied,
    DeviceExpired,
    DevicePending,
    ProviderConflict,
    ProviderRefused,
    ProviderUnavailable,
)
from acme.integrations.identity import InvitationState
from acme.integrations.identity.twin import (
    TWIN_AUTHORIZE,
    TWIN_ISSUER,
    TWIN_LOGOUT,
    IdentityProviderTwinImpl,
    s256,
)


async def test_a_code_is_exchanged_once_for_the_person_it_names() -> None:
    twin = IdentityProviderTwinImpl()
    code = twin.issue_code("dee@example.test", first_name="Dee")
    signed_in = await twin.authenticate_code(code, code_verifier=None)
    assert signed_in.user.email == "dee@example.test" and signed_in.user.id.startswith("twin_")
    assert signed_in.user.display_name == "Dee" and twin.issuer == TWIN_ISSUER
    with pytest.raises(ProviderRefused):
        await twin.authenticate_code(code, code_verifier=None)
    again = await twin.authenticate_code(twin.issue_code("dee@example.test"), code_verifier=None)
    assert again.user.id == signed_in.user.id


async def test_a_code_and_a_device_name_their_session() -> None:
    twin = IdentityProviderTwinImpl()
    first = await twin.authenticate_code(twin.issue_code("dee@example.test"), code_verifier=None)
    second = await twin.authenticate_code(twin.issue_code("dee@example.test"), code_verifier=None)
    assert first.session_id and second.session_id and first.session_id != second.session_id
    url = twin.logout_url(session_id=first.session_id, return_to="http://localhost/signed-out")
    assert url.startswith(f"{TWIN_LOGOUT}?session_id={first.session_id}") and "return_to=" in url
    started = await twin.start_device()
    session_id = twin.confirm_device(started.user_code, "dee@example.test")
    device = await twin.authenticate_device(started.device_code)
    assert device.session_id == session_id and session_id not in (first.session_id, None)


async def test_the_operators_project_is_a_twin_of_its_own() -> None:
    """Its own issuer, users, device sign-ins, and secret: a device code or a
    delivery of the customers' project is unknown to it, and a user the grant
    made in one process is the one another process's twin signs in."""
    customers = IdentityProviderTwinImpl()
    operators = IdentityProviderTwinImpl(project="operators")
    assert operators.issuer != customers.issuer
    started = await customers.start_device()
    customers.confirm_device(started.user_code, "dee@example.test")
    with pytest.raises(ProviderRefused):
        await operators.authenticate_device(started.device_code)
    payload, signature = customers.signed_event("session.revoked", {"id": "s", "user_id": "u"})
    with pytest.raises(DeliveryRefused):
        operators.verify_delivery(payload, signature)
    granted = await operators.ensure_user(email="dee@example.test", external_id="identity-1")
    elsewhere = IdentityProviderTwinImpl(project="operators")
    mine = await elsewhere.start_device()
    session_id = elsewhere.confirm_device(mine.user_code, "dee@example.test")
    signed_in = await elsewhere.authenticate_device(mine.device_code)
    assert signed_in.user.id == granted.id
    assert granted.id != customers.user("dee@example.test").id
    payload, signature = elsewhere.signed_event(
        "session.revoked", {"id": session_id, "user_id": granted.id}
    )
    delivery = operators.verify_delivery(payload, signature)
    assert (delivery.issuer, delivery.session_id, delivery.user_id) == (
        operators.issuer,
        session_id,
        granted.id,
    )


async def test_a_code_issued_with_a_challenge_needs_its_verifier() -> None:
    twin = IdentityProviderTwinImpl()
    with pytest.raises(ProviderRefused):
        await twin.authenticate_code(
            twin.issue_code("dee@example.test", code_challenge=s256("right")),
            code_verifier="wrong",
        )
    code = twin.issue_code("dee@example.test", code_challenge=s256("right"))
    signed_in = await twin.authenticate_code(code, code_verifier="right")
    assert signed_in.user.email == "dee@example.test"


def test_the_authorization_url_carries_what_it_was_handed() -> None:
    url = IdentityProviderTwinImpl().authorization_url(
        redirect_uri="http://localhost:55173/auth/callback",
        state="abc",
        code_challenge="ch",
        screen_hint="sign-up",
    )
    assert url.startswith(f"{TWIN_AUTHORIZE}?") and "state=abc" in url
    assert "screen_hint=sign-up" in url


async def test_the_page_answers_the_sign_in_that_was_started_once() -> None:
    """A code from the twin's page is bound to the challenge of the sign-in
    the API started, and goes back with its state to its redirect alone."""
    twin = IdentityProviderTwinImpl()
    callback = "http://localhost:55173/auth/callback"
    twin.authorization_url(redirect_uri=callback, state="mine", code_challenge=s256("right"))
    twin.authorization_url(redirect_uri=callback, state="other", code_challenge=s256("other"))
    assert twin.started_sign_in("mine", redirect_uri=callback, code_challenge=s256("right"))
    for state, redirect, challenge in (
        ("never-started", callback, s256("right")),
        ("mine", "https://elsewhere.example/auth/callback", s256("right")),
        ("mine", callback, s256("forged")),
    ):
        assert twin.started_sign_in(state, redirect_uri=redirect, code_challenge=challenge) is None
    back = urlparse(twin.finish_sign_in("mine", "person@example.test"))
    assert f"{back.scheme}://{back.netloc}{back.path}" == callback
    query = parse_qs(back.query)
    assert query["state"] == ["mine"]
    with pytest.raises(ProviderRefused):
        twin.finish_sign_in("mine", "someone@example.test")
    with pytest.raises(ProviderRefused):
        await twin.authenticate_code(query["code"][0], code_verifier="other")
    elsewhere = urlparse(twin.finish_sign_in("other", "person@example.test"))
    code = parse_qs(elsewhere.query)["code"][0]
    signed_in = await twin.authenticate_code(code, code_verifier="other")
    assert signed_in.user.email == "person@example.test"
    assert signed_in.session_id in twin.sessions


async def test_a_sign_out_ends_the_session_it_names_once() -> None:
    twin = IdentityProviderTwinImpl()
    signed_in = await twin.authenticate_code(
        twin.issue_code("dee@example.test"), code_verifier=None
    )
    session_id = signed_in.session_id
    assert session_id is not None and session_id in twin.sessions
    with pytest.raises(ProviderRefused):
        twin.sign_out(session_id)
    twin.logout_url(session_id=session_id, return_to="http://localhost:55173/signed-out")
    assert twin.sign_out(session_id) == "http://localhost:55173/signed-out"
    assert session_id not in twin.sessions
    with pytest.raises(ProviderRefused):
        twin.sign_out(session_id)


async def test_a_device_sign_in_is_pending_until_confirmed_then_spent() -> None:
    twin = IdentityProviderTwinImpl()
    started = await twin.start_device()
    with pytest.raises(DevicePending):
        await twin.authenticate_device(started.device_code)
    twin.confirm_device(started.user_code, "dee@example.test")
    assert (await twin.authenticate_device(started.device_code)).user.email == "dee@example.test"
    with pytest.raises(ProviderRefused):
        await twin.authenticate_device(started.device_code)
    denied = await twin.start_device()
    twin.confirm_device(denied.user_code, "x@example.test", deny=True)
    with pytest.raises(DeviceDenied):
        await twin.authenticate_device(denied.device_code)
    expired = await twin.start_device()
    twin.expire_device(expired.user_code)
    with pytest.raises(DeviceExpired):
        await twin.authenticate_device(expired.device_code)


async def test_an_organization_is_renamed_and_keeps_what_it_holds() -> None:
    twin = IdentityProviderTwinImpl()
    made = await twin.ensure_organization(external_id="ext-1", name="Ajax")
    twin.verify_domain(made.id, "ajax.example")
    renamed = await twin.rename_organization(made.id, "Ajax Labs")
    assert renamed == await twin.get_organization(made.id)
    assert (renamed.id, renamed.name, renamed.external_id) == (made.id, "Ajax Labs", "ext-1")
    assert renamed.verified_domains == ("ajax.example",)
    with pytest.raises(ProviderRefused):
        await twin.rename_organization("twin_org_missing", "Ajax Labs")
    twin.unavailable_for = 1
    with pytest.raises(ProviderUnavailable):
        await twin.rename_organization(made.id, "Ajax")


async def test_an_organization_is_made_once_per_external_id() -> None:
    twin = IdentityProviderTwinImpl()
    first = await twin.ensure_organization(external_id="ext-1", name="Ajax")
    assert await twin.ensure_organization(external_id="ext-1", name="Other") == first
    twin.verify_domain(first.id, "Ajax.Example")
    assert (await twin.get_organization(first.id)).verified_domains == ("ajax.example",)
    with pytest.raises(ProviderRefused):
        await twin.get_organization("twin_org_missing")


async def test_an_invitation_is_sent_once_resent_revoked_and_accepted() -> None:
    twin = IdentityProviderTwinImpl()
    org = await twin.ensure_organization(external_id="ext-1", name="Ajax")
    sent = await twin.send_invitation(
        email="bob@ajax.example", organization_id=org.id, expires_in_days=7
    )
    with pytest.raises(ProviderConflict):
        await twin.send_invitation(
            email="bob@ajax.example", organization_id=org.id, expires_in_days=7
        )
    found = await twin.find_pending_invitation(email="bob@ajax.example", organization_id=org.id)
    assert found == sent
    await twin.resend_invitation(sent.id)
    assert len(twin.sent) == 2
    code = twin.accept_invitation(sent.id, "robert@ajax.example")
    signed_in = await twin.authenticate_code(code, code_verifier=None)
    assert signed_in.organization_id == org.id
    accepted = await twin.accepted_invitation(
        organization_id=org.id, user_id=signed_in.user.id, email=signed_in.user.email
    )
    assert accepted is not None and accepted.state is InvitationState.ACCEPTED
    with pytest.raises(ProviderRefused):
        await twin.revoke_invitation(sent.id)
    other = await twin.send_invitation(
        email="cat@ajax.example", organization_id=org.id, expires_in_days=7
    )
    assert (await twin.revoke_invitation(other.id)).state is InvitationState.REVOKED


async def test_a_portal_link_is_for_an_organization_it_holds() -> None:
    twin = IdentityProviderTwinImpl()
    org = await twin.ensure_organization(external_id="ext-1", name="Ajax")
    link = await twin.portal_link(organization_id=org.id, intent="sso", return_url="http://x/s")
    assert f"organization={org.id}" in link
    with pytest.raises(ProviderRefused):
        await twin.portal_link(organization_id="nope", intent="sso", return_url="http://x/s")
