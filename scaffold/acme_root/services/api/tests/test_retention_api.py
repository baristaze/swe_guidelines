"""`GET /v1/retention` tells a session how long a deletion keeps what it
deletes, in the numbers this deployment runs on: the tenancy retention the
worker purges on, and the backups the deployment keeps. A client says them
and never writes them."""

from datetime import timedelta
from pathlib import Path

import httpx
from api_support import build_container, sign_in
from fastapi import FastAPI
from httpx import ASGITransport

from acme.om.tenancy.impl.manager import TenancyOptions
from acme.services.api.app import create_app


async def test_the_defaults_are_the_tenancy_options_and_no_backups(
    client: httpx.AsyncClient, owner: dict[str, str]
) -> None:
    answer = await client.get("/v1/retention", headers=owner)
    assert answer.status_code == 200
    assert answer.json() == {"org_days": TenancyOptions().retention.days, "backup_days": None}


async def test_the_settings_set_both_and_the_manager_purges_on_the_same(tmp_path: Path) -> None:
    container = build_container(tmp_path, tenancy_retention_days=45, backup_retention_days=7)
    app: FastAPI = create_app(container)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            owner = await sign_in(client, container)
            answer = await client.get("/v1/retention", headers=owner)
    assert answer.json() == {"org_days": 45, "backup_days": 7}
    options = container.managers.tenancy._options  # ty: ignore[missing-attribute]
    assert options.retention == timedelta(days=45)


async def test_a_session_is_needed(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/retention")).status_code == 401
