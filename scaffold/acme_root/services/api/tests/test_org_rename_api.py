"""`PATCH /v1/orgs/current`: who renames an org, what a name must be, what
every read answers afterwards, what the channel pushes, and what a deletion
confirms against."""

from pathlib import Path
from uuid import UUID

import httpx
from api_support import (
    OWNER,
    add_member,
    build_container,
    callback_body,
    run,
    seed_request,
    sign_in_as,
)
from starlette.testclient import TestClient

from acme.om.context import Role
from acme.services.api.app import create_app
from acme.services.api.container import AppContainer


async def test_an_owner_and_an_admin_rename_the_org_and_every_read_follows(
    client: httpx.AsyncClient, container: AppContainer, owner: dict[str, str]
) -> None:
    org = (await client.get("/v1/orgs/current", headers=owner)).json()
    org_id = UUID(org["id"])
    people = {}
    for name, role in (("cid", Role.ADMIN), ("bob", Role.MEMBER), ("vee", Role.VIEWER)):
        await add_member(container, org_id, f"{name}@example.test", role)
        people[name] = await sign_in_as(client, container, f"{name}@example.test", org_id)

    renamed = await client.patch("/v1/orgs/current", headers=owner, json={"name": " Ajax Labs "})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == org | {"name": "Ajax Labs"}
    # Bob's session, opened before the rename, reads the new name: in `me`,
    # in the org, and in the list of places a switch offers.
    bob = people["bob"]
    assert (await client.get("/v1/me", headers=bob)).json()["org"]["name"] == "Ajax Labs"
    assert (await client.get("/v1/orgs/current", headers=bob)).json()["name"] == "Ajax Labs"
    places = (await client.get("/v1/auth/memberships", headers=bob)).json()["items"]
    assert [p["org"]["name"] for p in places if p["org"]["id"] == org["id"]] == ["Ajax Labs"]

    by_admin = await client.patch(
        "/v1/orgs/current", headers=people["cid"], json={"name": "Ajax Works"}
    )
    assert by_admin.status_code == 200, by_admin.text

    for refused in (people["bob"], people["vee"]):
        answer = await client.patch("/v1/orgs/current", headers=refused, json={"name": "Mine"})
        assert answer.status_code == 403
        assert answer.json()["error"]["code"] == "not_authorized"
    for name in ("", "   ", "x" * 201):
        answer = await client.patch("/v1/orgs/current", headers=owner, json={"name": name})
        assert answer.status_code == 422, (name, answer.text)
    assert (await client.get("/v1/orgs/current", headers=owner)).json()["name"] == "Ajax Works"


async def test_a_deletion_is_confirmed_by_the_name_the_org_has_now(
    client: httpx.AsyncClient, owner: dict[str, str]
) -> None:
    before = (await client.get("/v1/orgs/current", headers=owner)).json()["name"]
    renamed = await client.patch("/v1/orgs/current", headers=owner, json={"name": "Ajax Labs"})
    assert renamed.status_code == 200, renamed.text

    by_old_name = await client.post(
        "/v1/orgs/current/deletion", headers=owner, json={"name": before}
    )
    assert by_old_name.status_code == 422
    assert (await client.get("/v1/orgs/current", headers=owner)).status_code == 200

    by_new_name = await client.post(
        "/v1/orgs/current/deletion", headers=owner, json={"name": "Ajax Labs"}
    )
    assert by_new_name.status_code == 200, by_new_name.text
    assert (await client.get("/v1/orgs/current", headers=owner)).status_code == 401


def test_the_channel_pushes_a_rename_to_the_orgs_sockets(tmp_path: Path) -> None:
    container = build_container(tmp_path)
    _, org = run(
        container.managers.tenancy.bootstrap(
            seed_request(), "Ajax", "ajax", OWNER["email"], OWNER["name"]
        )
    )
    app = create_app(container)
    with TestClient(app) as tc:
        login = tc.post("/v1/auth/callback", json=callback_body(container, OWNER["email"]))
        session = tc.post(
            "/v1/auth/sessions",
            json={"org_id": str(org.id)},
            headers={"Authorization": f"Bearer {login.json()['token']}"},
        )
        headers = {"Authorization": f"Bearer {session.json()['token']}", "X-App": "portal"}
        ticket = tc.post("/v1/realtime/tickets", headers=headers)
        with tc.websocket_connect(f"/v1/realtime?ticket={ticket.json()['ticket']}") as ws:
            hello = ws.receive_json()
            ws.send_json({"op": "subscribe", "topic": "entity_changed"})
            assert ws.receive_json()["type"] == "subscribed"
            renamed = tc.patch("/v1/orgs/current", headers=headers, json={"name": "Ajax Labs"})
            assert renamed.status_code == 200, renamed.text
            event = ws.receive_json()
            assert event["type"] == "change_event" and event["topic"] == "entity_changed"
            assert event["payload"]["kind"] == "tenancy.org.updated"
            assert event["payload"]["target_id"] == str(org.id)
            assert event["payload"]["seq"] > hello["seq"]
            # The socket stays open: a rename ends no membership.
            ws.send_json({"op": "ping"})
            assert ws.receive_json()["type"] == "pong"
