"""An operator's sign-in, for tests: the device sign-in of the operators'
identity-provider project, confirmed at the operators' twin, whose poll
answers the operator token the plane admits. The operator is granted first,
which makes their user in that project and links it."""

from acme.om.base import new_id
from acme.om.context import AppContext, AppType, OperatorContext, OperatorRole, RequestContext
from acme.om.tenancy import TenancyManagerInterface
from acme.om.tenancy.types.issued import IssuedOperatorToken

from contracts.signing_in import operators_twin_of


def operator_request() -> RequestContext:
    """The request stage of an operator's call, from the command line, as an
    agent's or a skill's is."""
    return RequestContext(request_id=new_id(), app=AppContext(type=AppType.CLI, version="cli@test"))


async def operator_token(
    manager: TenancyManagerInterface, email: str, operator_role: OperatorRole = OperatorRole.WRITE
) -> tuple[IssuedOperatorToken, str]:
    """A device sign-in at the operators' project, confirmed by the person
    who holds `email` there, and polled for a token of `operator_role`: the
    token and the operators' project's session that minted it."""
    twin = operators_twin_of(manager)
    started = await manager.sign_in.start_operator_sign_in(operator_request())
    session_id = twin.confirm_device(started.user_code, email)
    assert session_id is not None, "a confirmed sign-in has a session"
    issued = await manager.sign_in.finish_operator_sign_in(
        operator_request(), started.device_code, operator_role
    )
    return issued, session_id


async def signed_in_operator(
    manager: TenancyManagerInterface, email: str, operator_role: OperatorRole = OperatorRole.WRITE
) -> OperatorContext:
    """A granted operator signed in through the operators' project and
    admitted on the token that sign-in answered: the stage the plane reads
    and writes with."""
    issued, _ = await operator_token(manager, email, operator_role)
    return await manager.admit_operator(
        await manager.authenticate_login(operator_request(), issued.token)
    )
