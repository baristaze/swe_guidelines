from html import escape

from fastapi.responses import HTMLResponse, RedirectResponse, Response

from acme.integrations.exceptions import ProviderRefused
from acme.integrations.identity.twin import TWIN_AUTHORIZE, IdentityTwinBrowserInterface
from acme.om.exceptions import SignInRefused, ValidationFailed
from acme.services.api.services.identity_twin import IdentityTwinPagesInterface, TwinSignInForm

MAX_ADDRESS = 254
"""The longest address an email carries, and the longest the page takes."""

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
"""


def page(title: str, body: str) -> HTMLResponse:
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>"
    )
    # The sign-in page carries the sign-in's state, so no cache keeps it.
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


def an_address(value: str) -> bool:
    local, at, domain = value.partition("@")
    return bool(at and local and domain) and len(value) <= MAX_ADDRESS and value.isprintable()


class IdentityTwinPagesImpl(IdentityTwinPagesInterface):
    """The pages over the one twin the process signs people in through. A
    refusal is raised, and the gateway answers it as it answers every
    other."""

    def __init__(self, twin: IdentityTwinBrowserInterface) -> None:
        self._twin = twin

    async def sign_in_page(self, state: str, redirect_uri: str, code_challenge: str) -> Response:
        started = self._twin.started_sign_in(
            state, redirect_uri=redirect_uri, code_challenge=code_challenge
        )
        if started is None:
            raise SignInRefused("no sign-in waits here: start again from the portal")
        title = "Sign up" if started.sign_up else "Sign in"
        return page(
            title,
            f"<h1>{title}</h1>"
            "<p>This stack signs in through the identity provider's twin, on a "
            "local or test stack alone. The address you give is the person you "
            "sign in as.</p>"
            f'<form method="post" action="{TWIN_AUTHORIZE}">'
            f'<input type="hidden" name="state" value="{escape(state)}">'
            '<label for="email">Email</label>'
            f'<input id="email" name="email" type="email" required maxlength="{MAX_ADDRESS}" '
            'autocomplete="email" autofocus>'
            '<button type="submit">Continue</button></form>',
        )

    async def sign_in(self, form: TwinSignInForm) -> Response:
        email = form.email.strip()
        if not an_address(email):
            raise ValidationFailed("the twin signs in an email address")
        try:
            back = self._twin.finish_sign_in(form.state, email)
        except ProviderRefused as error:
            raise SignInRefused(f"the sign-in was refused: {error.message}") from None
        return RedirectResponse(back, status_code=303)

    async def sign_out(self, session_id: str) -> Response:
        try:
            back = self._twin.sign_out(session_id)
        except ProviderRefused as error:
            raise ValidationFailed(f"the sign-out was refused: {error.message}") from None
        if back is None:
            return page("Signed out", "<h1>Signed out</h1><p>The twin's session is over.</p>")
        return RedirectResponse(back, status_code=303)
