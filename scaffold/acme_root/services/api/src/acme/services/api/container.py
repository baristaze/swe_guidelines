"""Every process boots the same way: settings, then logging, the process name,
the trust store, error reporting, and tracing, then storage, infra, the managers,
and the services, in that order. Routers resolve them per request from this one
object."""

import logging
from datetime import timedelta

from acme.infra.impl.configured import InfraConfiguredImpl
from acme.infra.observability import (
    configure_error_reporting,
    configure_logging,
    configure_tracing,
    name_process,
)
from acme.infra.root import InfraInterface
from acme.infra.trust import install_trust_store
from acme.integrations.identity.twin import IdentityTwinBrowserInterface
from acme.integrations.impl.configured import IntegrationsConfiguredImpl, absent_integrations
from acme.integrations.root import IntegrationsInterface
from acme.om.root import Managers, TenancyOperatorOptions, TenancyOptions, build_managers
from acme.om.storage.impl.memory import StorageMemoryImpl
from acme.om.storage.impl.postgres import StoragePostgresImpl
from acme.om.storage.root import StorageInterface
from acme.services.api.gateway.ratelimit import RateLimit, RateLimitOptions, RefusedAddresses
from acme.services.api.services import ServicesInterface
from acme.services.api.services.identity_twin import IdentityTwinPagesInterface
from acme.services.api.services.impl.identity_twin import IdentityTwinPagesImpl
from acme.services.api.services.impl.root import build_services
from acme.services.api.settings import LOCAL_ENVIRONMENTS, ApiSettings
from acme.services.api.types.tenancy import RetentionView

log = logging.getLogger(__name__)

_booted = False


def boot(settings: ApiSettings) -> None:
    """Settings first, then logging, the process name, the trust store, error
    reporting, and tracing. Every entry point calls it before it builds a
    container; it runs once per process.

    Naming the process is a step of its own, second: every line this boot
    writes carries the service and the environment, and a boot that configures
    no error reporting still names them."""
    global _booted
    if _booted:
        return
    configure_logging(settings.log_level, settings.log_json)
    name_process(settings.service_name, settings.environment)
    install_trust_store()
    configure_error_reporting(
        settings.sentry_dsn, settings.environment, settings.service_name, settings.version
    )
    configure_tracing(
        settings.otel_endpoint,
        settings.service_name,
        timedelta(seconds=settings.otel_timeout_seconds),
    )
    _booted = True


def tenancy_options(settings: ApiSettings) -> TenancyOptions:
    return TenancyOptions(
        login_ttl=timedelta(seconds=settings.login_lifetime_seconds),
        auth_session_ttl=timedelta(seconds=settings.auth_session_lifetime_seconds),
        auth_session_idle_ttl=timedelta(seconds=settings.auth_session_idle_lifetime_seconds),
        operator_token_ttl=timedelta(seconds=settings.operator_token_max_lifetime_seconds),
        sign_in_redirect_uris=tuple(settings.sign_in_redirect_uris),
        sign_out_return_uris=tuple(settings.sign_out_return_uris),
        local_login_mint=settings.local_login_mint,
        invitation_ttl_days=settings.invitation_lifetime_days,
        retention=timedelta(days=settings.tenancy_retention_days),
    )


def retention_view(settings: ApiSettings) -> RetentionView:
    """What the API tells a client a deletion keeps: the tenancy retention
    the worker purges on, and the backups the deployment keeps."""
    return RetentionView(
        org_days=settings.tenancy_retention_days,
        backup_days=settings.backup_retention_days or None,
    )


def operator_options(settings: ApiSettings) -> TenancyOperatorOptions:
    return TenancyOperatorOptions()


def rate_limit_options(settings: ApiSettings) -> RateLimitOptions:
    return RateLimitOptions(
        login=RateLimit(
            limit=settings.login_rate_limit,
            window=timedelta(seconds=settings.login_rate_window_seconds),
        ),
        reads=RateLimit(
            limit=settings.credential_rate_limit_reads,
            window=timedelta(seconds=settings.credential_rate_window_seconds),
        ),
        writes=RateLimit(
            limit=settings.credential_rate_limit_writes,
            window=timedelta(seconds=settings.credential_rate_window_seconds),
        ),
        holds=RateLimit(
            limit=settings.credential_rate_limit_holds,
            window=timedelta(seconds=settings.credential_rate_window_seconds),
        ),
        failed_authentications=RateLimit(
            limit=settings.failed_authentication_limit,
            window=timedelta(seconds=settings.failed_authentication_window_seconds),
        ),
    )


def postgres_storage(settings: ApiSettings) -> StorageInterface:
    """The storage root over the database the settings name: the one place a
    process of this service opens its pools."""
    return StoragePostgresImpl(
        settings.role_urls(),
        settings.role_pools(),
        system_urls=settings.system_role_urls(),
    )


def memory_storage() -> StorageInterface:
    """The storage root in memory, for a command that reads the app's shape
    and no data: each namespace's OpenAPI document is emitted over it."""
    return StorageMemoryImpl()


def identity_twin_pages(
    settings: ApiSettings, integrations: IntegrationsInterface
) -> IdentityTwinPagesInterface | None:
    """The twin's pages, when the customers' identity provider is the twin
    and the environment is a local or test one (ADR 0110); else None. The
    integrations root refuses the twin in every other environment before
    this is asked."""
    provider = integrations.get_identity_provider()
    if isinstance(provider, IdentityTwinBrowserInterface) and (
        settings.environment in LOCAL_ENVIRONMENTS
    ):
        return IdentityTwinPagesImpl(provider)
    return None


class AppContainer:
    def __init__(
        self,
        settings: ApiSettings,
        storage: StorageInterface,
        infra: InfraInterface,
        integrations: IntegrationsInterface,
        managers: Managers,
        services: ServicesInterface,
        rate_limits: RateLimitOptions,
        twin_pages: IdentityTwinPagesInterface | None,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.infra = infra
        self.integrations = integrations
        self.managers = managers
        self.services = services
        self.rate_limits = rate_limits
        # The identity twin's own pages, where it is the provider on a local
        # or test stack; None everywhere else, and no page is mounted.
        self.twin_pages = twin_pages
        # What the shared count said of each address that spent its budget of
        # failed authentications, until that window ends (ADR 0059).
        self.refused_addresses = RefusedAddresses()

    @classmethod
    def build(cls, settings: ApiSettings) -> AppContainer:
        return cls.over(
            settings,
            postgres_storage(settings),
            InfraConfiguredImpl(settings),
            IntegrationsConfiguredImpl(
                settings, settings.environment, settings.is_cloud_environment
            ),
        )

    @classmethod
    def for_tests(
        cls,
        storage: StorageInterface,
        infra: InfraInterface,
        settings: ApiSettings | None = None,
        integrations: IntegrationsInterface | None = None,
    ) -> AppContainer:
        settings = settings or ApiSettings.model_validate(
            {
                "_env_file": None,
                "environment": "test",
            }
        )
        # No identity provider unless the test hands one in.
        integrations = integrations or absent_integrations()
        return cls.over(settings, storage, infra, integrations)

    @classmethod
    def over(
        cls,
        settings: ApiSettings,
        storage: StorageInterface,
        infra: InfraInterface,
        integrations: IntegrationsInterface,
    ) -> AppContainer:
        """Managers, then services, over whichever roots the caller chose."""
        managers = build_managers(
            storage,
            infra,
            tenancy_options(settings),
            operator_options(settings),
            integrations,
        )
        services = build_services(
            managers,
            infra,
            integrations,
            timedelta(seconds=settings.realtime_head_max_age_seconds),
            retention_view(settings),
        )
        return cls(
            settings,
            storage,
            infra,
            integrations,
            managers,
            services,
            rate_limit_options(settings),
            identity_twin_pages(settings, integrations),
        )

    async def start(self) -> None:
        await self.infra.start()
        await self.integrations.start()
        chosen = [*self.infra.describe(), *self.integrations.describe()]
        log.info("%s started with %s", self.settings.service_name, ", ".join(chosen))
        if not self.integrations.get_identity_provider().configured:
            log.warning("no identity provider: every sign-in through one answers 503")
        if not self.integrations.get_operator_identity_provider().configured:
            log.warning("no operators' identity project: every operator's sign-in answers 503")

    async def close(self) -> None:
        await self.integrations.close()
        await self.infra.close()
        await self.storage.close()
