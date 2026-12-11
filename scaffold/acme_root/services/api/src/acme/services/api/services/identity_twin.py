"""The identity twin's pages: the stand-in for the identity provider's
hosted sign-in and sign-out pages, where the twin is the provider on a
local or test stack (ADR 0110). Each answer is a page or a redirect, as
the provider's are, so the service answers the response itself. The
container builds it only there, and no other process holds it."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from fastapi.responses import Response


@dataclass(frozen=True)
class TwinSignInForm:
    """What the twin's sign-in page posts: the sign-in's state, which the
    page carries, and the address the person typed."""

    state: str
    email: str


class IdentityTwinPagesInterface(ABC):
    @abstractmethod
    async def sign_in_page(self, state: str, redirect_uri: str, code_challenge: str) -> Response:
        """The page that asks for an address, for the sign-in the API
        started with this state, this redirect, and this challenge.
        `SignInRefused` for any other: one never started, one already
        answered, or an address that names another redirect or challenge."""
        ...

    @abstractmethod
    async def sign_in(self, form: TwinSignInForm) -> Response:
        """The redirect back to the sign-in's callback, with a code bound
        to its challenge and with its state; the sign-in is spent.
        `ValidationFailed` for a value that is not an address, and
        `SignInRefused` for a state no sign-in waits under."""
        ...

    @abstractmethod
    async def sign_out(self, session_id: str) -> Response:
        """Ends the twin's session that the API's sign-out named, and
        redirects to the return it checked, or answers a page that says the
        session is over when it named none. `ValidationFailed` for a session
        no sign-out named."""
        ...
