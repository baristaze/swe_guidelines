"""The integrations root picks the provider from settings, and refuses the
twin anywhere but a local environment."""

import json
from typing import Any

import httpx
import pytest

from acme.integrations.exceptions import ProviderUnavailable, UnsafeIntegration
from acme.integrations.identity import workos
from acme.integrations.identity.absent import IdentityProviderAbsentImpl
from acme.integrations.identity.twin import IdentityProviderTwinImpl
from acme.integrations.identity.workos import IdentityProviderWorkOSImpl
from acme.integrations.impl.configured import (
    IntegrationsConfiguredImpl,
    absent_integrations,
)
from acme.integrations.settings import IntegrationsSettings

DEPLOYED = frozenset({"dev", "staging", "production"})


def settings(**values: object) -> IntegrationsSettings:
    return IntegrationsSettings.model_validate({"_env_file": None, **values})


@pytest.mark.parametrize("environment", ["dev", "staging", "production"])
def test_the_twin_is_refused_in_a_deployed_environment(environment: str) -> None:
    with pytest.raises(UnsafeIntegration, match="ACME_IDENTITY_PROVIDER=twin"):
        IntegrationsConfiguredImpl(
            settings(identity_provider="twin"), environment, environment in DEPLOYED
        )


@pytest.mark.parametrize("environment", ["local", "test"])
def test_the_twin_runs_locally(environment: str) -> None:
    root = IntegrationsConfiguredImpl(
        settings(identity_provider="twin"), environment, environment in DEPLOYED
    )
    assert isinstance(root.get_identity_provider(), IdentityProviderTwinImpl)


@pytest.mark.parametrize("key", [None, "", "off", " OFF "])
def test_workos_without_its_key_is_absent(key: str | None) -> None:
    root = IntegrationsConfiguredImpl(
        settings(identity_provider="workos", workos_client_id="client_x", workos_api_key=key),
        "staging",
        True,
    )
    provider = root.get_identity_provider()
    assert isinstance(provider, IdentityProviderAbsentImpl) and not provider.configured
    assert "ACME_WORKOS_API_KEY" in provider.describe()


def test_the_operators_project_holds_no_key_where_none_is_given() -> None:
    """The API's: the client id and the webhook secret; the grant job's: the
    key as well. Its absence is said by the operators' own setting."""
    serving = IntegrationsConfiguredImpl(
        settings(
            identity_provider="workos",
            workos_operators_client_id="client_ops",
            workos_operators_webhook_secret="whsec_ops",
        ),
        "staging",
        True,
    )
    operators = serving.get_operator_identity_provider()
    assert isinstance(operators, IdentityProviderWorkOSImpl) and operators.configured
    assert "no key" in operators.describe() and "client_ops" in operators.describe()
    granting = IntegrationsConfiguredImpl(
        settings(
            identity_provider="workos",
            workos_operators_client_id="client_ops",
            workos_operators_api_key="sk_ops",
        ),
        "staging",
        True,
    )
    assert "no key" not in granting.get_operator_identity_provider().describe()
    none = IntegrationsConfiguredImpl(settings(identity_provider="workos"), "staging", True)
    assert "ACME_WORKOS_OPERATORS_CLIENT_ID" in none.get_operator_identity_provider().describe()
    twins = IntegrationsConfiguredImpl(settings(identity_provider="twin"), "local", False)
    assert twins.get_operator_identity_provider().issuer != twins.get_identity_provider().issuer


def test_workos_without_its_client_id_is_absent() -> None:
    root = IntegrationsConfiguredImpl(
        settings(identity_provider="workos", workos_api_key="sk_test"), "local", False
    )
    assert "ACME_WORKOS_CLIENT_ID" in root.get_identity_provider().describe()


def test_workos_with_both_is_the_real_client_and_says_so_without_the_key() -> None:
    root = IntegrationsConfiguredImpl(
        settings(
            identity_provider="workos", workos_client_id="client_x", workos_api_key="sk_secret"
        ),
        "staging",
        True,
    )
    assert isinstance(root.get_identity_provider(), IdentityProviderWorkOSImpl)
    described = " ".join(root.describe())
    assert "client_x" in described and "sk_secret" not in described
    assert "sk_secret" not in repr(settings(identity_provider="workos", workos_api_key="sk_secret"))


async def test_the_settings_key_is_the_exchanges_secret_and_the_management_calls_bearer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.path == "/user_management/authenticate":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(201, json={"link": "https://setup.example/portal"})

    class OverTheFake(httpx.AsyncClient):
        def __init__(self, **options: Any) -> None:
            options["transport"] = httpx.MockTransport(answer)
            super().__init__(**options)

    monkeypatch.setattr(workos.httpx, "AsyncClient", OverTheFake)
    root = IntegrationsConfiguredImpl(
        settings(
            identity_provider="workos", workos_client_id="client_app", workos_api_key="sk_app"
        ),
        "staging",
        True,
    )
    await root.start()
    provider = root.get_identity_provider()
    await provider.portal_link(organization_id="org_1", intent="sso", return_url="https://x")
    await root.close()
    check, link = sent
    assert json.loads(check.content)["client_secret"] == "sk_app"
    assert json.loads(check.content)["client_id"] == "client_app"
    assert link.headers["authorization"] == "Bearer sk_app"


def test_no_provider_is_the_default_and_refuses_every_call() -> None:
    root = IntegrationsConfiguredImpl(settings(), "production", True)
    provider = root.get_identity_provider()
    assert not provider.configured
    with pytest.raises(ProviderUnavailable):
        provider.authorization_url(redirect_uri="https://x/cb", state="s", code_challenge="c")


async def test_the_absent_provider_refuses_every_call() -> None:
    absent = IdentityProviderAbsentImpl("closed")
    for call in (
        absent.authenticate_code("c", code_verifier="v"),
        absent.start_device(),
        absent.authenticate_device("d"),
        absent.ensure_organization(external_id="e", name="n"),
        absent.get_organization("o"),
        absent.rename_organization("o", "n"),
        absent.send_invitation(email="e@x.test", organization_id="o", expires_in_days=1),
        absent.find_pending_invitation(email="e@x.test", organization_id="o"),
        absent.resend_invitation("i"),
        absent.revoke_invitation("i"),
        absent.accepted_invitation(organization_id="o", user_id="u", email="e@x.test"),
        absent.portal_link(organization_id="o", intent="sso", return_url="https://x"),
        absent.ensure_user(email="e@x.test", external_id="i"),
    ):
        with pytest.raises(ProviderUnavailable, match="closed"):
            await call
    root = absent_integrations()
    await root.start()
    assert root.describe() == [
        root.get_identity_provider().describe(),
        root.get_operator_identity_provider().describe(),
    ]
    with pytest.raises(ProviderUnavailable, match="closed"):
        absent.verify_delivery(b"{}", "t=1, v1=x")
    await root.close()
