"""The one settings object of the API process: storage, infra, and the
knobs that belong to this service, all under the ACME_ prefix."""

import ipaddress
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import SettingsConfigDict

from acme.infra.impl.settings import (
    CLOUD_ENVIRONMENTS,
    DAY,
    SECOND,
    InfraSettings,
    option_default,
)
from acme.integrations.settings import IntegrationsSettings
from acme.om.root import TenancyOptions
from acme.om.storage.settings import StorageSettings
from acme.om.tenancy.rules import MAX_OPERATOR_TOKEN_TTL

LOCAL_ENVIRONMENTS = frozenset({"local", "test"})
"""The environments a stack runs in on one machine. The local mint is
refused at boot anywhere else, the way a local backend is, and the identity
twin's pages are mounted nowhere else."""


class ApiSettings(StorageSettings, InfraSettings, IntegrationsSettings):
    model_config = SettingsConfigDict(env_prefix="ACME_", env_file=".env", extra="ignore")

    service_name: str = "api"
    # The namespaces whose routers this process mounts; empty mounts every one
    # the image hosts (`HOSTED` in `routers/`). Naming a subset is how
    # one namespace becomes a service of its own: the same image, another
    # value, and no code change. A name the image does not host refuses the
    # boot.
    namespaces: list[str] = []
    version: str = "0.1.0"
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # The proxies whose X-Forwarded-For names the client, as addresses or
    # CIDR blocks; never "*", which trusts every peer and so lets any caller
    # choose its own address for the rate limits. Empty, the peer is the
    # client and the header is ignored; the cloud passes the VPC block the
    # load balancer lives in.
    trusted_proxies: list[str] = []
    # What the portal's CDN distribution sends in the X-Acme-Edge header on
    # every request it forwards. The distribution appends the viewer's address
    # to X-Forwarded-For and the load balancer appends the distribution's, so
    # the trusted proxies above name the edge as the client; beside this
    # value, and only beside it, the address the edge appended names the
    # client instead. Any CDN customer's distribution appends an address, and
    # its owner can write the header before it, so the edge's own address
    # range is never trusted. Unset, a request through the edge is counted by
    # the edge's address. It needs trusted proxies: the edge is one hop
    # further in than they are.
    edge_secret: SecretStr | None = None

    # Every number in this file is illustrative, and deliberately generous:
    # this system is here to show the shape, and a limit that trips during a
    # demo teaches the wrong lesson. A team adopting it sets its own from
    # what its traffic does. What is not illustrative is where each bound
    # sits and what it protects.
    #
    # This budget is per address, and one address is a crowd: a company
    # behind one gateway, a school, a shared runner. So it is sized for a
    # crowd signing in, not for one person. It covers every sign-in route:
    # the start, the callback, and both projects' device sign-ins and their
    # polls. The identity provider guards its own sign-in, and asks the
    # operators' second factor itself.
    login_rate_limit: int = 2000
    login_rate_window_seconds: int = 60
    # Each session and each api key has a budget of its own, reads (GET,
    # HEAD) apart from writes, over one window. The subject is the
    # credential, so a crowd behind one address never shares it, and it is
    # sized for the busiest honest client: a tab that loads a page, follows
    # its hints, and refetches on focus, or a traffic run's stress profile at
    # its fastest. An integration that polls once a second spends 60 of it.
    #
    # A holder's calls, a lease's renewal and its release, have a budget of
    # their own, apart from the writes, so a holder that streams its output
    # never spends the renewals that keep its lease. It is sized to the
    # cadence a lease asks for: a holder renews at half of what is left, and
    # at most once a second. Ten leases renewed at that pace spend it all,
    # and a hundred on the default term of a minute spend a third of it.
    credential_rate_limit_reads: int = Field(default=3000, gt=0)
    credential_rate_limit_writes: int = Field(default=1200, gt=0)
    credential_rate_limit_holds: int = Field(default=600, gt=0)
    credential_rate_window_seconds: int = Field(default=60, gt=0)
    # Each address has a budget of failed authentications: a bearer the API
    # looked up and refused, because it is unknown, expired, or revoked. Once
    # it is spent, a request from that address is refused before its
    # credential is looked up, until the window ends. One address is a crowd
    # here too, and a crowd back from a weekend sends a burst of expired
    # sessions, one per open call of each tab, so it is sized for that.
    failed_authentication_limit: int = Field(default=1000, gt=0)
    failed_authentication_window_seconds: int = Field(default=60, gt=0)
    # How long a sign-in lasts before it must be exchanged for a session, and
    # how long a session lasts: from its exchange, whatever it is used for
    # (the absolute lifetime), and from its last use (the idle one). A
    # session ends at whichever passes first (ADR 0063). Each default is the
    # tenancy options' own.
    login_lifetime_seconds: int = Field(
        default=option_default(TenancyOptions, "login_ttl", SECOND), gt=0
    )
    auth_session_lifetime_seconds: int = Field(
        default=option_default(TenancyOptions, "auth_session_ttl", SECOND), gt=0
    )
    auth_session_idle_lifetime_seconds: int = Field(
        default=option_default(TenancyOptions, "auth_session_idle_ttl", SECOND), gt=0
    )
    # The longest an operator token lives, and what the operators' sign-in
    # and a mint that names no lifetime give. An hour at most, whoever mints
    # it.
    operator_token_max_lifetime_seconds: int = Field(
        default=option_default(TenancyOptions, "operator_token_ttl", SECOND),
        gt=0,
        le=MAX_OPERATOR_TOKEN_TTL // SECOND,
    )
    # Where a sign-in at the identity provider may come back to: this
    # environment's portal callback. A deployed environment names its own
    # and nothing else, over https, never a local address; the local stack
    # names the portal's two local ports. A redirect not named here is
    # refused, so a code is never sent anywhere else.
    sign_in_redirect_uris: list[str] = [
        "http://localhost:55173/auth/callback",
        "http://localhost:5173/auth/callback",
    ]
    # Where the identity provider's logout may send a person back to: this
    # environment's portal page that says they are signed out. Each is also
    # one of the WorkOS application's sign-out URIs. A deployed environment
    # names its own and nothing else, over https; the local stack names the
    # portal's two local ports. A return not named here is refused.
    sign_out_return_uris: list[str] = [
        "http://localhost:55173/signed-out",
        "http://localhost:5173/signed-out",
    ]
    # The local mint: a login for an address on the local database, with no
    # provider, for the machines that drive a local stack and have no
    # browser or mailbox. Off in every process but `acme-api
    # mint-local-login`, which turns it on, and refused at boot outside a
    # local or test environment. No route reaches it (ADR 0104).
    local_login_mint: bool = False
    # How long an invitation's link works, from its send or resend.
    invitation_lifetime_days: int = Field(
        default=option_default(TenancyOptions, "invitation_ttl_days"), ge=1, le=30
    )
    # How long a deleted org's rows are kept before the sweep purges them.
    # The worker purges on it and the API tells it, so both read this one
    # variable.
    tenancy_retention_days: int = Field(
        default=option_default(TenancyOptions, "retention", DAY), gt=0
    )
    # How many days the database's backups hold what was deleted: the
    # deployment's number, which it sets from its database module. 0, the
    # local stack's, keeps no backups.
    backup_retention_days: int = Field(default=0, ge=0)
    # The interactive API docs and the OpenAPI document, served locally for
    # a developer. A deployed environment turns them off: the document is in
    # the repository, and a production edge has no use for a console.
    interactive_docs: bool = True
    # The socket's two send lanes, each bounded on its own. The stream lane
    # holds the event hints, and a full one drops its oldest: the client that
    # sees the gap replays from storage. The control lane holds the frames
    # that say where the socket stands (hello, pong, subscribed,
    # unsubscribed, error), and it is small because a socket offers few of
    # them; a lane that fills is a fault of the process, not a burst.
    realtime_send_buffer_size: int = Field(default=256, gt=0)
    realtime_control_buffer_size: int = Field(default=16, gt=0)
    # How often an open socket asks again whether the credential behind it
    # still holds, in seconds. The bus closes a revoked socket at once; this
    # is the bound when the bus lost the message, and it costs each socket
    # one recheck per interval.
    realtime_recheck_seconds: float = Field(default=300.0, gt=0)
    # How long the tenant's head this process heard on the bus answers a
    # ping without a read, in seconds. It is the longest a hint the bus lost
    # stays hidden from a quiet socket. Zero reads the head on every ping.
    realtime_head_max_age_seconds: float = Field(default=60.0, ge=0)
    # The readiness probe's own deadline, shorter than its prober's timeout
    # (the deploy's check after a rollout gives up at 10 seconds), so a hung
    # database or an exhausted pool makes the probe answer "not ready"
    # instead of making it stop answering. Seconds.
    readiness_timeout_seconds: float = 2.0
    # Admission: the requests this process keeps in flight at once, counted
    # in three budgets, and what a refusal past any tells the client to
    # wait. Reads (GET, HEAD) and writes are budgeted apart so that a read
    # storm, which is what a client that was offline replaying its backlog
    # is, cannot take every slot from the commands. Together they are the one
    # bound the process had, which is a multiple of what it can actually work
    # on: the declared size of the pool it opens per role and no more, since
    # the pools carry no overflow. Reads are the many and writes the few, so
    # that is how the bound is split. A burst still waits briefly on a
    # checkout, which has a bound of its own, and only a flood is refused; it
    # is not the rate limits above, which are fairness between subjects and
    # fail open.
    #
    # A holder's calls have the third lane, so a slowdown that fills the
    # write lane still admits the renewals that keep a lease. Shed with the
    # writes, they would turn the slowdown into a wave of lost leases, each
    # with its work revoked mid-run. Admitted, a renewal takes a connection
    # of the pool when one is free and the pool's reserve when none is
    # (`database_pool_reserve`), so a pool the writes have filled still
    # serves it. A renewal is one short write, and holders are few beside the
    # writers, so the lane is a quarter of the write lane, and it still
    # has a bound of its own.
    admission_limit_reads: int = Field(default=400, gt=0)
    admission_limit_writes: int = Field(default=200, gt=0)
    admission_limit_holds: int = Field(default=50, gt=0)
    admission_retry_after_seconds: int = 1
    # The deadline of an admitted request, from the moment it takes its slot:
    # every call it makes to a provider or to AWS shares it, and a call still
    # waiting when it passes ends there, so a provider that hangs costs a
    # request this at most instead of its timeouts times its retries (ADR
    # 0069). It sits inside every bound on how long an answer can still reach
    # someone: the portal and the command line give up on a call at 30
    # seconds, a draining task has 45 (15 of deregistration, 30 to stop), and
    # the load balancer 60. The 10 seconds left under the clients' 30 carry
    # the refusal back and the database work around the calls. Seconds.
    request_deadline_seconds: float = Field(default=20.0, gt=0)

    @model_validator(mode="after")
    def local_doors_stay_local(self) -> ApiSettings:
        """The local mint is refused outside a local or test environment,
        and a deployed environment's sign-in and sign-out come back to its own
        https address and nowhere else. Each refusal names the setting."""
        if self.local_login_mint and self.environment not in LOCAL_ENVIRONMENTS:
            raise ValueError(
                "ACME_LOCAL_LOGIN_MINT=true is refused when "
                + f"ACME_ENVIRONMENT={self.environment}"
            )
        if self.environment in CLOUD_ENVIRONMENTS:
            for setting, uris, what in (
                ("ACME_SIGN_IN_REDIRECT_URIS", self.sign_in_redirect_uris, "sign-in"),
                ("ACME_SIGN_OUT_RETURN_URIS", self.sign_out_return_uris, "sign-out"),
            ):
                for uri in uris:
                    parts = urlsplit(uri)
                    if parts.scheme != "https" or parts.hostname in (
                        None,
                        "localhost",
                        "127.0.0.1",
                    ):
                        raise ValueError(
                            f"{setting} names {uri!r}; a deployed environment's "
                            f"{what} comes back to its own https address"
                        )
        return self

    @model_validator(mode="after")
    def the_edge_stands_behind_a_trusted_proxy(self) -> ApiSettings:
        """The edge's hop is counted from the trusted proxies' hops, so an
        edge secret with no trusted proxy has nothing to count from."""
        if self.edge_secret is not None and not self.trusted_proxies:
            raise ValueError("edge_secret is set and trusted_proxies is empty; the edge needs both")
        if self.edge_secret is not None and len(self.edge_secret.get_secret_value()) < 32:
            raise ValueError("edge_secret is shorter than 32 characters")
        return self

    @field_validator("trusted_proxies")
    @classmethod
    def proxies_are_addresses_or_blocks(cls, proxies: list[str]) -> list[str]:
        """Each proxy is an address or a CIDR block. uvicorn takes a wildcard as
        trust in every peer, and a name it cannot parse as a literal host, so
        both are refused here, where the mistake is one line to find."""
        for proxy in proxies:
            try:
                ipaddress.ip_network(proxy)
            except ValueError:
                raise ValueError(
                    f"trusted_proxies names {proxy!r}; each proxy is an address or a CIDR block"
                ) from None
        return proxies
