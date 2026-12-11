"""What the identity twin's sign-in page posts into its route: the form's
state and address, read from the body as a browser sends it. The service
decides what they mean (ADR 0110)."""

from typing import Annotated
from urllib.parse import parse_qs

from fastapi import Depends, Request

from acme.services.api.services.identity_twin import TwinSignInForm

FORM_FIELDS = 8
"""The most fields the form's body is read for: it posts two."""


async def twin_sign_in_form(request: Request) -> TwinSignInForm:
    """The form's two fields; a body past the bound reads as an empty form,
    which the service refuses."""
    try:
        fields = parse_qs(
            (await request.body()).decode(errors="replace"), max_num_fields=FORM_FIELDS
        )
    except ValueError:
        fields = {}
    return TwinSignInForm(state=fields.get("state", [""])[0], email=fields.get("email", [""])[0])


TwinSignIn = Annotated[TwinSignInForm, Depends(twin_sign_in_form)]
