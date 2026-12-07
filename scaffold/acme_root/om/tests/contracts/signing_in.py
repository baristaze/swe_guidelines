"""How a person signs in, in the unit suites: through the identity
provider's twin, as everywhere. The twin issues the code a browser brings
back from the hosted sign-in, and the manager's own callback finishes it.
A manager a suite builds is handed a twin of each project, the customers'
and the operators', and `signing_in` remembers which, so a test names the
manager and nothing else."""

from typing import Any
from weakref import WeakKeyDictionary

from acme.infra.cache import CacheInterface
from acme.infra.root import InfraInterface
from acme.integrations.identity.twin import IdentityProviderTwinImpl
from acme.integrations.impl.configured import IntegrationsOverImpl
from acme.om.base import new_id
from acme.om.context import AppContext, AppType, RequestContext
from acme.om.outbox.relay import OutboxRelayInterface
from acme.om.root import Managers, build_managers, build_tenancy
from acme.om.storage.root import StorageInterface
from acme.om.tenancy import TenancyManagerInterface
from acme.om.tenancy.impl.manager import TenancyOptions
from acme.om.tenancy.storage import TenancyStorageInterface
from acme.om.tenancy.types.issued import IssuedLogin

_TWINS: WeakKeyDictionary[TenancyManagerInterface, IdentityProviderTwinImpl] = WeakKeyDictionary()
_OPERATORS: WeakKeyDictionary[TenancyManagerInterface, IdentityProviderTwinImpl] = (
    WeakKeyDictionary()
)


def operators_twin() -> IdentityProviderTwinImpl:
    """A twin of the operators' project, with its own issuer and secret."""
    return IdentityProviderTwinImpl(project="operators")


def signing_in[T: TenancyManagerInterface](
    manager: T, twin: IdentityProviderTwinImpl, operators: IdentityProviderTwinImpl | None = None
) -> T:
    """Remembers the twins `manager` was built over, for `provider_login`
    and the operators' sign-in."""
    _TWINS[manager] = twin
    if operators is not None:
        _OPERATORS[manager] = operators
    return manager


def twin_of(manager: TenancyManagerInterface) -> IdentityProviderTwinImpl:
    twin = _TWINS.get(manager)
    assert twin is not None, "this manager was built over no twin; build it with `signing_in`"
    return twin


def operators_twin_of(manager: TenancyManagerInterface) -> IdentityProviderTwinImpl:
    twin = _OPERATORS.get(manager)
    assert twin is not None, "this manager was built over no operators' twin"
    return twin


async def provider_login(
    manager: TenancyManagerInterface,
    email: str,
    name: str = "",
    rctx: RequestContext | None = None,
) -> IssuedLogin:
    """A person signs in through the twin: the login and the places it
    holds. A person nobody knew is signed up, with their personal org, named
    `name` when one is given."""
    first, _, last = name.partition(" ")
    code = twin_of(manager).issue_code(email, first_name=first or None, last_name=last or None)
    stage = rctx or RequestContext(
        request_id=new_id(), app=AppContext(type=AppType.PORTAL, version="portal@test")
    )
    return await manager.sign_in.sign_in_with_code(stage, code)


def tenancy_signing_in(
    storage: TenancyStorageInterface,
    relay: OutboxRelayInterface,
    cache: CacheInterface,
    options: TenancyOptions,
    *,
    twin: IdentityProviderTwinImpl | None = None,
    operators: IdentityProviderTwinImpl | None = None,
) -> TenancyManagerInterface:
    """`build_tenancy` over twins of its own, or the ones a test holds."""
    twin = twin or IdentityProviderTwinImpl()
    operators = operators or operators_twin()
    manager = build_tenancy(
        storage,
        relay,
        cache,
        options,
        identity_provider=twin,
        operator_identity_provider=operators,
    )
    return signing_in(manager, twin, operators)


def managers_signing_in(
    storage: StorageInterface,
    infra: InfraInterface,
    tenancy_options: TenancyOptions | None = None,
    **options: Any,
) -> Managers:
    """`build_managers` over twins of its own."""
    twin, operators = IdentityProviderTwinImpl(), operators_twin()
    managers = build_managers(
        storage, infra, tenancy_options, None, IntegrationsOverImpl(twin, operators), **options
    )
    signing_in(managers.tenancy, twin, operators)
    return managers
