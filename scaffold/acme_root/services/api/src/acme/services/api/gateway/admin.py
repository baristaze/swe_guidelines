"""The operator gate: the identity stage the bearer reaches is admitted only
when the identity is an operator, and produces an OperatorContext. One
credential reaches it, an operator token, which carries one permission: a
person's comes from the operators' own sign-in, through their identity-
provider project (`POST /v1/auth/operator/device/token`), and a machine
identity's from the grant job. A sign-in, an auth session, or an API key is
refused. The tenancy manager's `admit_operator` decides. No TenantContext
exists on this path."""

from typing import Annotated

from fastapi import Depends, Request

from acme.om.context import OperatorContext
from acme.services.api.gateway.auth import Identity
from acme.services.api.gateway.resolve import container_of


async def current_admin(request: Request, identity: Identity) -> OperatorContext:
    """An operator the plane admits to its work: an operator token, whose
    admission carries a read or a write."""
    tenancy = container_of(request).managers.tenancy
    return await tenancy.admit_operator(identity)


OperatorCtx = Annotated[OperatorContext, Depends(current_admin)]
