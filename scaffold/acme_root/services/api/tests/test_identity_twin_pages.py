"""The identity twin's own pages, over the whole API in-process: where the
twin is the provider on a local or test stack, a browser signs in through
the twin's sign-in page and back through the real callback, and out through
its sign-out page; with any other provider, or in a deployed environment,
the pages do not exist (ADR 0110)."""

from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from api_support import bearer, build_container
from httpx import ASGITransport

from acme.integrations.identity import IdentityProviderInterface
from acme.integrations.identity.absent import IdentityProviderAbsentImpl
from acme.integrations.identity.twin import (
    TWIN_AUTHORIZE,
    TWIN_LOGOUT,
    IdentityProviderTwinImpl,
    s256,
)
from acme.integrations.identity.workos import IdentityProviderWorkOSImpl
from acme.integrations.impl.configured import IntegrationsOverImpl
from acme.services.api.app import create_app
from acme.services.api.container import AppContainer

CALLBACK = "http://localhost:55173/auth/callback"
SIGNED_OUT = "http://localhost:55173/signed-out"
STATE = "a-random-state-of-the-tab"
PERSON = "person@example.test"


@pytest.fixture
def twin() -> IdentityProviderTwinImpl:
    return IdentityProviderTwinImpl()


@pytest.fixture
def container(tmp_path: Path, twin: IdentityProviderTwinImpl) -> AppContainer:
    return build_container(
        tmp_path,
        environment="local",
        integrations=IntegrationsOverImpl(twin, IdentityProviderTwinImpl(project="operators")),
    )


@pytest.fixture
async def browser(container: AppContainer) -> AsyncIterator[httpx.AsyncClient]:
    """A client of the API that follows no redirect itself, so each hop a
    browser makes is read."""
    app = create_app(container)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def start(browser: httpx.AsyncClient, state: str = STATE) -> tuple[str, str]:
    """What the portal's sign-in does first: the address the browser goes
    to, and the verifier the tab keeps."""
    started = await browser.post(
        "/v1/auth/sign-in", json={"redirect_uri": CALLBACK, "state": state}
    )
    assert started.status_code == 200, started.text
    body = started.json()
    return body["authorization_url"], body["code_verifier"]


def refused_as(answered: httpx.Response, status: int, code: str) -> bool:
    """A refusal the gateway answered: its status and code, and no code or
    page went back."""
    return (
        answered.status_code == status
        and answered.json()["error"]["code"] == code
        and "location" not in answered.headers
    )


async def answer(browser: httpx.AsyncClient, state: str, email: str) -> httpx.Response:
    """A person gives an address on the twin's sign-in page."""
    return await browser.post(TWIN_AUTHORIZE, data={"state": state, "email": email})


async def test_a_browser_signs_in_through_the_twins_page_and_out_through_its_sign_out(
    browser: httpx.AsyncClient, twin: IdentityProviderTwinImpl
) -> None:
    authorization_url, verifier = await start(browser)
    # The twin's own page, on the API's own origin, outside /v1/auth.
    url = urlparse(authorization_url)
    assert (url.scheme, url.netloc, url.path) == ("", "", TWIN_AUTHORIZE)
    assert not url.path.startswith("/v1/auth")
    page = await browser.get(authorization_url)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert 'name="email"' in page.text and f'value="{STATE}"' in page.text

    answered = await answer(browser, STATE, PERSON)
    assert answered.status_code == 303, answered.text
    back = urlparse(answered.headers["location"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == CALLBACK
    query = parse_qs(back.query)
    assert query["state"] == [STATE]

    # The portal's callback hands the code and the tab's verifier to the API.
    login = await browser.post(
        "/v1/auth/callback", json={"code": query["code"][0], "code_verifier": verifier}
    )
    assert login.status_code == 200, login.text
    [place] = login.json()["memberships"]
    session = await browser.post(
        "/v1/auth/sessions",
        json={"org_id": place["org"]["id"]},
        headers=bearer(login.json()["token"]),
    )
    assert session.status_code == 200, session.text
    signed_in = bearer(session.json()["token"])
    me = await browser.get("/v1/me", headers=signed_in)
    assert me.status_code == 200 and me.json()["user"]["email"] == PERSON

    # The portal's sign-out, then the twin's sign-out page it names.
    out = await browser.post("/v1/auth/logout", json={"return_to": SIGNED_OUT}, headers=signed_in)
    assert out.status_code == 200, out.text
    logout = urlparse(out.json()["provider_logout_url"])
    assert (logout.scheme, logout.netloc, logout.path) == ("", "", TWIN_LOGOUT)
    [twin_session] = parse_qs(logout.query)["session_id"]
    assert twin_session in twin.sessions
    left = await browser.get(out.json()["provider_logout_url"])
    assert left.status_code == 303 and left.headers["location"] == SIGNED_OUT
    assert twin_session not in twin.sessions
    gone = await browser.get("/v1/me", headers=signed_in)
    assert gone.status_code == 401, gone.text


async def test_the_twins_code_is_good_for_its_own_sign_in_alone(
    browser: httpx.AsyncClient,
) -> None:
    """The page answers only a sign-in the API started, as it was started,
    and once; its code needs that sign-in's verifier."""
    mine, my_verifier = await start(browser, "the-first-tab-state")
    theirs, their_verifier = await start(browser, "the-second-tab-state")
    assert my_verifier != their_verifier
    query = parse_qs(urlparse(mine).query)
    for forged in (
        {**query, "state": ["a-state-no-sign-in-started"]},
        {**query, "code_challenge": [s256("a-verifier-of-my-own")]},
        {**query, "redirect_uri": ["https://elsewhere.example/auth/callback"]},
    ):
        page = await browser.get(TWIN_AUTHORIZE, params={k: v[0] for k, v in forged.items()})
        assert refused_as(page, 401, "sign_in_refused")
    nobody = await answer(browser, "a-state-no-sign-in-started", PERSON)
    assert refused_as(nobody, 401, "sign_in_refused")

    answered = await answer(browser, "the-first-tab-state", PERSON)
    code = parse_qs(urlparse(answered.headers["location"]).query)["code"][0]
    again = await answer(browser, "the-first-tab-state", PERSON)
    assert refused_as(again, 401, "sign_in_refused")
    # Another tab's verifier does not redeem it, and the code is spent.
    refused = await browser.post(
        "/v1/auth/callback", json={"code": code, "code_verifier": their_verifier}
    )
    assert refused.status_code == 401 and refused.json()["error"]["code"] == "sign_in_refused"

    no_address = await answer(browser, "the-second-tab-state", "not an address")
    assert refused_as(no_address, 422, "validation_failed")
    answered = await answer(browser, "the-second-tab-state", PERSON)
    code = parse_qs(urlparse(answered.headers["location"]).query)["code"][0]
    login = await browser.post(
        "/v1/auth/callback", json={"code": code, "code_verifier": their_verifier}
    )
    assert login.status_code == 200, login.text
    assert parse_qs(urlparse(theirs).query)["state"] == ["the-second-tab-state"]


async def test_a_sign_out_page_names_a_sign_out_that_was_asked_for(
    browser: httpx.AsyncClient, twin: IdentityProviderTwinImpl
) -> None:
    session_id = (
        await twin.authenticate_code(twin.issue_code(PERSON), code_verifier=None)
    ).session_id
    unasked = await browser.get(TWIN_LOGOUT, params={"session_id": session_id or ""})
    assert refused_as(unasked, 422, "validation_failed")
    assert session_id in twin.sessions


def workos() -> IdentityProviderInterface:
    """WorkOS with a key it never proves: the app is built, never started."""
    return IdentityProviderWorkOSImpl(
        client_id="client_test", api_key="sk_test_never_called", timeout=timedelta(seconds=1)
    )


@pytest.mark.parametrize(
    ("environment", "provider"),
    [
        ("local", IdentityProviderAbsentImpl),
        ("local", workos),
        ("test", workos),
        ("dev", IdentityProviderTwinImpl),
        ("staging", IdentityProviderTwinImpl),
        ("production", IdentityProviderTwinImpl),
    ],
)
async def test_the_twins_pages_answer_404_with_any_other_provider_or_in_a_deployed_environment(
    tmp_path: Path, environment: str, provider: Callable[[], IdentityProviderInterface]
) -> None:
    """A twin handed in by hand to a deployed environment's app, past the
    root that refuses it at boot, still mounts no page."""
    container = build_container(
        tmp_path,
        environment=environment,
        integrations=IntegrationsOverImpl(
            provider(), IdentityProviderTwinImpl(project="operators")
        ),
        # A deployed environment's own https callbacks, which a local one takes too.
        sign_in_redirect_uris=["https://app.example/auth/callback"],
        sign_out_return_uris=["https://app.example/signed-out"],
    )
    app = create_app(container)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        answers = [
            await client.get(TWIN_AUTHORIZE, params={"state": STATE}),
            await client.post(TWIN_AUTHORIZE, data={"state": STATE, "email": PERSON}),
            await client.get(TWIN_LOGOUT, params={"session_id": "twin_session_x"}),
        ]
    for answered in answers:
        assert answered.status_code == 404, answered.text
        assert answered.json()["error"]["code"] == "not_found"
