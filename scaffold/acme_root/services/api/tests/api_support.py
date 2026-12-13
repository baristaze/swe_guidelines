"""Helpers the API tests share: the test container, the sign-in flow,
which goes through the identity provider's twin as the portal's goes through
the provider (the twin issues the code a browser brings back, and the
callback route exchanges it), and a lease to hold."""

import asyncio
from collections.abc import AsyncGenerator, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
from store_support import local_store

from acme.infra.impl.local import InfraLocalImpl
from acme.integrations.identity.twin import IdentityProviderTwinImpl
from acme.integrations.impl.configured import IntegrationsOverImpl
from acme.integrations.root import IntegrationsInterface
from acme.om.base import EMPTY_UUID, new_id, utcnow
from acme.om.context import AppContext, AppType, OperatorRole, RequestContext, Role
from acme.om.leases.types.leasable_resource import LeasableResource, LeasableResourceKind
from acme.om.storage.impl.memory import StorageMemoryImpl
from acme.om.storage.root import StorageInterface
from acme.om.tenancy.types.identity import Identity
from acme.om.tenancy.types.issued import IssuedLogin
from acme.om.tenancy.types.membership import Membership
from acme.om.tenancy.types.user import User
from acme.services.api.container import AppContainer
from acme.services.api.settings import ApiSettings

OWNER = {"email": "ann@example.test", "name": "Ann"}
VERIFIER = "v" * 43
"""The PKCE verifier a test's callback sends: the twin checks one only for a
code issued with a challenge, and the helpers here issue none."""


def seed_request() -> RequestContext:
    """The request stage a test's seeding mints at its edge, as `make seed` does."""
    return RequestContext(request_id=new_id(), app=AppContext(type=AppType.CLI, version="cli@test"))


def build_container(
    tmp_path: Path,
    storage: StorageInterface | None = None,
    integrations: IntegrationsInterface | None = None,
    **overrides: object,
) -> AppContainer:
    """The test container over the memory storage root, the local infra
    root, and the identity provider's twins, one per project, which every
    test signs people and operators in through. A test that needs a bound or a deadline of its own names the
    settings it overrides, one that needs storage to behave a certain way
    passes its own root, and one that needs no provider passes
    `absent_integrations()`. The developer's `.env` is never read: its DSN
    would send every error a test raises on purpose to the local tracker."""
    settings = ApiSettings.model_validate(
        {
            "_env_file": None,
            "environment": "test",
            **overrides,
        }
    )
    return AppContainer.for_tests(
        storage or StorageMemoryImpl(),
        InfraLocalImpl(tmp_path),
        settings,
        integrations
        or IntegrationsOverImpl(
            IdentityProviderTwinImpl(), IdentityProviderTwinImpl(project="operators")
        ),
    )


def twin_of(container: AppContainer) -> IdentityProviderTwinImpl:
    """The identity provider's twin the container signs people in through."""
    provider = container.integrations.get_identity_provider()
    assert isinstance(provider, IdentityProviderTwinImpl), "this container has no twin"
    return provider


def callback_body(container: AppContainer, email: str, name: str = "") -> dict[str, str]:
    """What the portal posts to `/v1/auth/callback` once the person finished
    the provider's sign-in: the code the twin issued for them, and the
    verifier. A person nobody knew is signed up by it, with their personal
    org, named `name` when one is given."""
    first, _, last = name.partition(" ")
    code = twin_of(container).issue_code(email, first_name=first or None, last_name=last or None)
    return {"code": code, "code_verifier": VERIFIER}


async def login_token(client: httpx.AsyncClient, container: AppContainer, email: str) -> str:
    """A person signs in through the twin and the callback route: the login
    credential, before any tenant is chosen."""
    answer = await client.post("/v1/auth/callback", json=callback_body(container, email))
    assert answer.status_code == 200, answer.text
    return answer.json()["token"]


async def provider_login(container: AppContainer, email: str) -> IssuedLogin:
    """The same sign-in for a test that drives the manager and no route: the
    twin's code, finished by the manager's own callback."""
    code = twin_of(container).issue_code(email)
    return await container.managers.tenancy.sign_in.sign_in_with_code(seed_request(), code)


async def sign_in_as(
    client: httpx.AsyncClient, container: AppContainer, email: str, org_id: UUID
) -> dict[str, str]:
    """Signs a person in and chooses a tenant; returns the tenant headers."""
    session = await client.post(
        "/v1/auth/sessions",
        json={"org_id": str(org_id)},
        headers={"Authorization": f"Bearer {await login_token(client, container, email)}"},
    )
    assert session.status_code == 200, session.text
    return {
        "Authorization": f"Bearer {session.json()['token']}",
        "X-App": "portal",
        "X-App-Version": "portal@test",
    }


async def sign_in(client: httpx.AsyncClient, container: AppContainer) -> dict[str, str]:
    """Bootstraps an org, signs its owner in, and returns the tenant headers."""
    _, org = await container.managers.tenancy.bootstrap(
        seed_request(), "Ajax", "ajax", OWNER["email"], OWNER["name"]
    )
    return await sign_in_as(client, container, OWNER["email"], org.id)


async def minted_owner(client: httpx.AsyncClient, container: AppContainer) -> dict[str, str]:
    """Bootstraps an org and signs its owner in by the local mint, for a test
    whose container fronts no twin (no provider, or a stubbed WorkOS) and is
    about something past the sign-in; the container is built with
    `local_login_mint` on. Returns the tenant headers."""
    _, org = await container.managers.tenancy.bootstrap(
        seed_request(), "Ajax", "ajax", OWNER["email"], OWNER["name"]
    )
    login = await container.managers.tenancy.sign_in.mint_local_login(
        seed_request(), OWNER["email"]
    )
    session = await client.post(
        "/v1/auth/sessions", json={"org_id": str(org.id)}, headers=bearer(login.token)
    )
    assert session.status_code == 200, session.text
    return {**bearer(session.json()["token"]), "X-App": "portal", "X-App-Version": "portal@test"}


async def add_member(container: AppContainer, org_id: UUID, email: str, role: Role) -> User:
    """Seeds a second member straight into storage, as the seeding does."""
    storage = container.storage.get_tenancy_storage()
    now = utcnow()
    identity_id, user_id = new_id(), new_id()
    await storage.write_identity(
        Identity(
            id=identity_id,
            created_at=now,
            updated_at=now,
            created_by=identity_id,
            updated_by=identity_id,
            email=email,
        )
    )
    user = User(
        id=user_id,
        created_at=now,
        updated_at=now,
        created_by=user_id,
        updated_by=user_id,
        identity_id=identity_id,
        email=email,
        display_name=email.split("@")[0].title(),
    )
    await storage.write_user(org_id, user)
    await storage.write_membership(
        org_id,
        Membership(
            id=new_id(),
            created_at=now,
            updated_at=now,
            created_by=user_id,
            updated_by=user_id,
            user_id=user_id,
            role=role,
        ),
    )
    return user


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-App": "cli", "X-App-Version": "cli@test"}


def operators_twin_of(container: AppContainer) -> IdentityProviderTwinImpl:
    """The twin of the operators' project the container signs operators in through."""
    provider = container.integrations.get_operator_identity_provider()
    assert isinstance(provider, IdentityProviderTwinImpl), "this container has no operators' twin"
    return provider


async def granted_operator(container: AppContainer, email: str, role: OperatorRole) -> None:
    """An operator seeded into an org of their own and granted, as the grant
    job grants: on the allowlist, and linked to their user in the
    operators' project."""
    slug = email.split("@")[0]
    tenancy = container.managers.tenancy
    await tenancy.bootstrap(seed_request(), slug.title(), slug, email, "Op")
    await tenancy.grant_operator(seed_request(), email, role)


async def operator_poll(
    client: httpx.AsyncClient, container: AppContainer, email: str, permission: str
) -> httpx.Response:
    """The operators' device sign-in over the API: started, confirmed at the
    operators' twin by the person who holds `email` there, and polled for a
    token of `permission`. The poll's answer."""
    started = await client.post("/v1/auth/operator/device")
    assert started.status_code == 200, started.text
    operators_twin_of(container).confirm_device(started.json()["user_code"], email)
    return await client.post(
        "/v1/auth/operator/device/token",
        json={"device_code": started.json()["device_code"], "permission": permission},
    )


async def signed_in_operator(
    client: httpx.AsyncClient, container: AppContainer, email: str, role: OperatorRole
) -> dict[str, str]:
    """A granted operator signed in through the operators' project, over the
    API: the headers of the token the poll answered with the whole of the
    entry, which the plane reads and writes with."""
    await granted_operator(container, email, role)
    answer = await operator_poll(client, container, email, role.value)
    assert answer.status_code == 200, answer.text
    return bearer(answer.json()["token"])


async def a_dock(container: AppContainer, org_id: UUID, *labels: str) -> LeasableResource:
    """A resource its owner namespace registers, as no route does."""
    ctx = await container.managers.tenancy.service_context(seed_request(), org_id, EMPTY_UUID)
    now = utcnow()
    return await container.managers.leases.register(
        ctx,
        LeasableResource(
            id=new_id(), created_at=now, updated_at=now, created_by=EMPTY_UUID,
            updated_by=EMPTY_UUID, kind=LeasableResourceKind.NOOP, ref_id=new_id(), labels=labels,
        ),
    )  # fmt: skip


async def ask(
    client: httpx.AsyncClient, headers: dict[str, str], key: str | None = None, **body: Any
) -> httpx.Response:
    return await client.post(
        "/v1/leases/requests",
        headers={**headers, "Idempotency-Key": key or str(uuid4())},
        json={"kind": "noop", **body},
    )


async def a_held_lease(
    client: httpx.AsyncClient, container: AppContainer, headers: dict[str, str]
) -> str:
    """The id of a lease the caller holds: a resource of the caller's org,
    asked for and granted at once, since no one waits for it. The org is read
    from the credential, not from a route, so no budget but the ask's write
    is spent."""
    token = headers["Authorization"].removeprefix("Bearer ")
    ctx = await container.managers.tenancy.authenticate(seed_request(), token)
    dock = await a_dock(container, ctx.org_id)
    granted = await ask(client, headers, leasable_resource_id=str(dock.id))
    assert granted.status_code == 201, granted.text
    return str(granted.json()["lease"]["id"])


SMALL_BUDGET = 5
"""A rate limit's budget in a test that spends it: the settings' own is
sized for a crowd behind one address, far past what a test should send."""


@asynccontextmanager
async def client_over(container: AppContainer) -> AsyncGenerator[httpx.AsyncClient]:
    """The app over a container a test built with settings of its own, inside
    its lifespan, and a client of it."""
    from acme.services.api.app import create_app

    app = create_app(container)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    """For the few sync tests that need a manager call before the app runs."""
    return asyncio.run(coro)


async def send_parts(container: AppContainer, issued: dict[str, Any], data: bytes) -> list[int]:
    """Each part an issue answered, its slice of `data` PUT straight to the
    local store by its signed URL, as a browser sends it, and never through
    the API. Answers the numbers it sent."""
    sent: list[int] = []
    async with local_store(container.infra.get_buckets()) as store:
        for part in issued["parts"]:
            body = data[part["offset"] : part["offset"] + part["size_bytes"]]
            put = await store.put(part["url"], content=body)
            assert put.status_code == 200, put.text
            sent.append(part["number"])
    return sent


async def send_upload(
    client: httpx.AsyncClient,
    container: AppContainer,
    headers: dict[str, str],
    file_id: str,
    data: bytes,
) -> None:
    """The bytes of a started upload: ask for the parts the store does not
    hold, send each straight to the store, and ask again until none is
    missing. The confirm is the caller's."""
    while True:
        issued = await client.post(f"/v1/media/files/{file_id}/upload", headers=headers)
        assert issued.status_code == 200, issued.text
        if not issued.json()["parts"]:
            return
        await send_parts(container, issued.json(), data)


async def upload_file(
    client: httpx.AsyncClient,
    container: AppContainer,
    headers: dict[str, str],
    data: bytes,
    *,
    name: str = "report.pdf",
    content_type: str = "application/pdf",
) -> dict[str, Any]:
    """The whole flow a client makes: start, ask for the parts, send each
    straight to the store, ask again until none is missing, confirm."""
    started = await client.post(
        "/v1/media/files",
        headers={**headers, "Idempotency-Key": str(new_id())},
        json={"name": name, "content_type": content_type, "size_bytes": len(data)},
    )
    assert started.status_code == 201, started.text
    file_id = started.json()["id"]
    await send_upload(client, container, headers, file_id, data)
    confirmed = await client.post(f"/v1/media/files/{file_id}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()
