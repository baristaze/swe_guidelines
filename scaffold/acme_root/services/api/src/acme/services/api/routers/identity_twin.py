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
namespace's document. The app mounts them only where the container built
their service; with any other provider, or in any other environment, they
answer `404` as a route that does not exist does."""

from fastapi import APIRouter
from fastapi.responses import Response

from acme.integrations.identity.twin import TWIN_AUTHORIZE, TWIN_LOGOUT
from acme.services.api.gateway.identity_twin import TwinSignIn
from acme.services.api.services.identity_twin import IdentityTwinPagesInterface


def pages(service: IdentityTwinPagesInterface) -> APIRouter:
    """The twin's sign-in and sign-out pages, over the service the
    container built for the one twin this process signs people in through."""
    router = APIRouter(include_in_schema=False)

    @router.get(TWIN_AUTHORIZE)
    async def twin_sign_in_page(
        state: str = "", redirect_uri: str = "", code_challenge: str = ""
    ) -> Response:
        return await service.sign_in_page(state, redirect_uri, code_challenge)

    @router.post(TWIN_AUTHORIZE)
    async def twin_sign_in(form: TwinSignIn) -> Response:
        return await service.sign_in(form)

    @router.get(TWIN_LOGOUT)
    async def twin_sign_out(session_id: str = "") -> Response:
        return await service.sign_out(session_id)

    return router
