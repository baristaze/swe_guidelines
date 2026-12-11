"""The identity provider twin's own pages, which stand in for the
provider's hosted ones where the twin is the provider on a local or test
stack (ADR 0110).

The sign-in page answers a sign-in `/v1/auth/sign-in` started there, and
only that one. It asks for an address, and sends the browser back to the
portal's callback with a code the twin bound to the sign-in's challenge,
and with its state. The callback then finishes the sign-in as it does with
the provider. The sign-out page ends the twin's session that
`/v1/auth/logout` named, and sends the browser back to where it said.

They sit outside `/v1/auth`, where every route still takes the provider's
code (ADR 0104): the twin's code is the provider's. They belong to no
namespace's document. With any other provider, or in any other
environment, they are not mounted, and answer `404` as a route that does
not exist does."""

from html import escape
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from acme.integrations.exceptions import ProviderRefused
from acme.integrations.identity import IdentityProviderInterface
from acme.integrations.identity.twin import (
    TWIN_AUTHORIZE,
    TWIN_LOGOUT,
    IdentityProviderTwinImpl,
)
from acme.services.api.settings import LOCAL_ENVIRONMENTS

MAX_ADDRESS = 254
"""The longest address an email can carry, which the page takes."""

STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; margin: 0; background: #f4f4f5; color: #18181b; }
main { max-width: 24rem; margin: 12vh auto; padding: 2rem; background: #fff;
  border: 1px solid #e4e4e7; border-radius: 12px; }
h1 { font-size: 1.25rem; margin: 0 0 0.5rem; }
p { margin: 0 0 1rem; color: #52525b; }
label { display: block; font-weight: 600; margin-bottom: 0.25rem; }
input { box-sizing: border-box; width: 100%; padding: 0.5rem; font: inherit;
  border: 1px solid #a1a1aa; border-radius: 8px; margin-bottom: 1rem; }
button { width: 100%; padding: 0.5rem; font: inherit; font-weight: 600; color: #fff;
  background: #18181b; border: 0; border-radius: 8px; cursor: pointer; }
.error { color: #b91c1c; }
"""


def serving_twin(
    provider: IdentityProviderInterface, environment: str
) -> IdentityProviderTwinImpl | None:
    """The twin whose pages this process serves: the customers' identity
    provider when it is the twin and the environment is a local or test
    one; else None, and no page is mounted."""
    if isinstance(provider, IdentityProviderTwinImpl) and environment in LOCAL_ENVIRONMENTS:
        return provider
    return None


def page(title: str, body: str, status_code: int = 200) -> HTMLResponse:
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )
    # The sign-in page carries the sign-in's state, so no cache keeps it.
    return HTMLResponse(html, status_code=status_code, headers={"Cache-Control": "no-store"})


def sign_in_form(state: str, *, sign_up: bool, error: str | None = None) -> HTMLResponse:
    title = "Sign up" if sign_up else "Sign in"
    said = "" if error is None else f'<p class="error" role="alert">{escape(error)}</p>'
    return page(
        title,
        f"<h1>{title}</h1>"
        "<p>This stack signs in through the identity provider's twin, on a "
        "local or test stack alone. The address you give is the person you "
        "sign in as.</p>"
        f"{said}"
        f'<form method="post" action="{TWIN_AUTHORIZE}">'
        f'<input type="hidden" name="state" value="{escape(state)}">'
        '<label for="email">Email</label>'
        f'<input id="email" name="email" type="email" required maxlength="{MAX_ADDRESS}" '
        'autocomplete="email" autofocus>'
        '<button type="submit">Continue</button></form>',
        status_code=200 if error is None else 400,
    )


def refused(message: str) -> HTMLResponse:
    return page(
        "Not available",
        f"<h1>Not available</h1><p>{escape(message)}</p>",
        status_code=400,
    )


def an_address(value: str) -> bool:
    local, at, domain = value.partition("@")
    return bool(at and local and domain) and len(value) <= MAX_ADDRESS and value.isprintable()


def pages(twin: IdentityProviderTwinImpl) -> APIRouter:
    """The twin's sign-in and sign-out pages, over the one twin this process
    signs people in through."""
    router = APIRouter(include_in_schema=False)

    @router.get(TWIN_AUTHORIZE)
    async def twin_sign_in_page(
        state: str = "", redirect_uri: str = "", code_challenge: str = ""
    ) -> HTMLResponse:
        started = twin.started_sign_in(
            state, redirect_uri=redirect_uri, code_challenge=code_challenge
        )
        if started is None:
            return refused("No sign-in waits here: start again from the portal.")
        return sign_in_form(state, sign_up=started.sign_up)

    @router.post(TWIN_AUTHORIZE)
    async def twin_sign_in(request: Request) -> Response:
        form = parse_qs((await request.body()).decode(errors="replace"), max_num_fields=8)
        state = form.get("state", [""])[0]
        email = form.get("email", [""])[0].strip()
        if not an_address(email):
            return sign_in_form(state, sign_up=False, error="Give an email address.")
        try:
            back = twin.finish_sign_in(state, email)
        except ProviderRefused:
            return refused("This sign-in is finished, or was never started: start again.")
        return RedirectResponse(back, status_code=303)

    @router.get(TWIN_LOGOUT)
    async def twin_sign_out(session_id: str = "") -> Response:
        try:
            back = twin.sign_out(session_id)
        except ProviderRefused:
            return refused("No sign-out waits for that session.")
        if back is None:
            return page("Signed out", "<h1>Signed out</h1><p>The twin's session is over.</p>")
        return RedirectResponse(back, status_code=303)

    return router
