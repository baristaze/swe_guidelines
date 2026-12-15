"""The pool bounds, held by a live Postgres.

The unit suite proves the engine is built with the numbers the settings name.
These cases prove the numbers do what they say on a real connection: every
contract case over Postgres runs under the settings' own deadline, a
statement past its deadline is cancelled by the database, and a checkout past
the pool waits its bound and fails. Through the storage funnel, both leave as
`Unavailable`, on every role and under both logins. Beside a full pool, a
holder's call is served from the pool's reserve and nothing else is. The cases
after the first set small bounds of their own, so each answers in a fraction
of a second; the defaults are not changed by anything here.

A short bound is held for the step a case measures and for nothing before it.
Every connection of these cases is open, and past its first statement, before
the case starts (`open_and_warm`): on a loaded host either can take longer
than the short bound, and a case would then fail on its own first step.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import AdaptedConnection, Dialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import ConnectionPoolEntry, QueuePool

from acme.om.base import EMPTY_UUID, new_id
from acme.om.change_events.storage.tables.change_events import ChangeEvents
from acme.om.exceptions import Unavailable
from acme.om.media.storage.tables.files import Files
from acme.om.storage.impl.pg_base import LoginSessions, PgStorageBase, SessionFactory
from acme.om.storage.impl.postgres import EngineKey, login_sessions
from acme.om.storage.reserve import as_holder_call
from acme.om.storage.roles import DatabaseRole
from acme.om.storage.settings import MigrationSettings, RolePool
from acme.om.tenancy.storage.tables.system_sizes import SystemSizes
from acme.om.work.storage.tables.work_items import WorkItems

pytestmark = pytest.mark.integration

QUERY_CANCELED = "57014"
"""Postgres's SQLSTATE for a statement cancelled by `statement_timeout`."""

ASKED = "statement_timeout_asked"
"""Where a connection's record keeps the deadline its engine asked for."""


async def open_and_warm(
    engines: Mapping[EngineKey, AsyncEngine], settings: MigrationSettings
) -> None:
    """Open every connection the engines' pools hold, each warm and under its
    engine's own deadline.

    A connection opens under the settings' own checkout bound and statement
    deadline, runs its first statement under them, and only then takes the
    deadline its engine asked for in the startup packet. So no short bound of
    a case covers a connection's opening or its first statement, and every
    later statement still runs under the number the engine was built with."""
    opening = settings.database_checkout_timeout_seconds
    patient = str(round(settings.database_statement_timeout_seconds * 1000))

    def open_within_the_settings_bounds(
        dialect: Dialect, record: ConnectionPoolEntry, args: list[Any], params: dict[str, Any]
    ) -> None:
        record.info[ASKED] = int(params["server_settings"]["statement_timeout"])
        params["timeout"] = opening
        params["server_settings"] = {**params["server_settings"], "statement_timeout": patient}

    def warm_then_take_the_deadline(
        connection: DBAPIConnection, record: ConnectionPoolEntry
    ) -> None:
        async def first_statements(driver: Any) -> None:
            await driver.execute("SELECT 1")
            await driver.execute(f"SET statement_timeout = {record.info[ASKED]}")

        cast(AdaptedConnection, connection).run_async(first_statements)

    for engine in engines.values():
        event.listen(engine.sync_engine, "do_connect", open_within_the_settings_bounds)
        event.listen(engine.sync_engine, "connect", warm_then_take_the_deadline)
    held = await asyncio.gather(
        *(engine.connect() for (_, pool, _), engine in engines.items() for _ in range(pool.size))
    )
    for connection in held:
        await connection.close()


@pytest.fixture
async def tight_sessions(
    migration_settings: MigrationSettings, migrated: dict[DatabaseRole, str]
) -> AsyncIterator[LoginSessions]:
    """The runtime login's sessions under one connection, a short checkout
    bound, and a short deadline.

    The short bound is what a case here means to exceed: the wait for a free
    connection, or the statement. Every connection is open and warm before
    the case starts (`open_and_warm`)."""
    pool = RolePool(size=1, checkout_timeout_seconds=0.3, statement_timeout_seconds=0.3)
    sessions, engines = login_sessions(
        migration_settings.role_urls(),
        dict.fromkeys(DatabaseRole, pool),
        system_urls=migration_settings.system_role_urls(),
    )
    await open_and_warm(engines, migration_settings)
    yield sessions
    for engine in engines.values():
        await engine.dispose()


async def test_the_contract_suites_run_under_the_settings_deadline(
    pg_sessions: LoginSessions, migration_settings: MigrationSettings
) -> None:
    """Every login the contract cases use carries the deadline the settings
    name, which a bare engine would not: Postgres's own default is none."""
    pools = migration_settings.role_pools()
    for factories in (pg_sessions, pg_sessions.system):
        for role in DatabaseRole:
            async with factories[role]() as session:
                shown = (await session.execute(text("SHOW statement_timeout"))).scalar_one()
            expected = round(pools[role].statement_timeout_seconds * 1000)
            assert shown in {f"{expected}ms", f"{expected // 1000}s"}, (role, shown)


async def test_a_statement_past_its_deadline_is_cancelled_by_postgres(
    tight_sessions: LoginSessions,
) -> None:
    started = time.monotonic()
    with pytest.raises(DBAPIError) as refused:
        async with tight_sessions[DatabaseRole.CORE]() as session:
            await session.execute(text("SELECT pg_sleep(5)"))
    assert getattr(refused.value.orig, "sqlstate", None) == QUERY_CANCELED
    assert time.monotonic() - started < 2.0


async def test_a_checkout_past_the_pool_waits_its_bound_and_fails(
    tight_sessions: LoginSessions,
) -> None:
    """One connection held, a second asked for: the pool opens none past its
    size, so the second waits the checkout bound and fails instead of queueing
    without end."""
    factory = tight_sessions[DatabaseRole.CORE]
    async with factory() as holder:
        await holder.execute(text("SELECT 1"))
        started = time.monotonic()
        with pytest.raises(PoolTimeoutError):
            async with factory() as second:
                await second.execute(text("SELECT 1"))
        waited = time.monotonic() - started
    assert 0.3 <= waited < 2.0


A_TABLE_OF: dict[DatabaseRole, type[Any]] = {
    DatabaseRole.CORE: Files,
    DatabaseRole.ACTIVITY: ChangeEvents,
    DatabaseRole.QUEUE: WorkItems,
    DatabaseRole.ADMIN: SystemSizes,
}
"""A table of each role, which is what routes a session to that role's pool.
The worker's claim is the queue role under the system login, and the outbox
relay's claim the core role under it; a request's reads and writes are every
role under the runtime login."""

LOGINS = ("runtime", "system")


def scope_of(login: str) -> UUID:
    """The system scope opens the system login's pool; a tenant's, the runtime one's."""
    return EMPTY_UUID if login == "system" else new_id()


@pytest.mark.parametrize("login", LOGINS)
@pytest.mark.parametrize("role", list(DatabaseRole))
async def test_a_statement_past_its_deadline_leaves_the_funnel_unavailable(
    tight_sessions: LoginSessions, role: DatabaseRole, login: str
) -> None:
    storage = PgStorageBase(tight_sessions)
    with pytest.raises(Unavailable) as refused:
        async with storage._session_for(A_TABLE_OF[role], org_id=scope_of(login)) as session:
            await session.execute(text("SELECT pg_sleep(5)"))
    assert refused.value.code == "unavailable"
    assert f"a statement on the {role.value} role ({login} login) passed its deadline" in (
        refused.value.message
    )
    assert isinstance(refused.value.__cause__, DBAPIError)


@pytest.mark.parametrize("login", LOGINS)
@pytest.mark.parametrize("role", list(DatabaseRole))
async def test_a_checkout_past_its_bound_leaves_the_funnel_unavailable(
    tight_sessions: LoginSessions, role: DatabaseRole, login: str
) -> None:
    """Another checkout holds the one connection of the pool the call would draw on."""
    storage = PgStorageBase(tight_sessions)
    pool = tight_sessions.system if login == "system" else tight_sessions
    async with pool[role]() as holder:
        await holder.connection()
        with pytest.raises(Unavailable) as refused:
            async with storage._session_for(A_TABLE_OF[role], org_id=scope_of(login)) as session:
                await session.execute(text("SELECT 1"))
    assert f"no connection to the {role.value} role ({login} login) within the checkout bound" in (
        refused.value.message
    )
    assert isinstance(refused.value.__cause__, PoolTimeoutError)


RESERVED = RolePool(size=1, checkout_timeout_seconds=0.3, statement_timeout_seconds=0.3, reserve=1)
"""One connection per pool, a reserve of one beside it, and the short bounds
of `tight_sessions`."""


@dataclass
class Reserved:
    """The sessions of both logins over pools of `RESERVED`, the URL each
    login's role is on, and the engines behind them by their key."""

    sessions: LoginSessions
    urls: dict[str, dict[DatabaseRole, str]]
    engines: dict[EngineKey, AsyncEngine]

    def pool(self, role: DatabaseRole, login: str, *, reserve: bool = False) -> QueuePool:
        """The pool a call of the role under the login draws on, or its reserve."""
        return cast(QueuePool, self.engines[(self.urls[login][role], RESERVED, reserve)].pool)

    def general(self, login: str) -> Mapping[DatabaseRole, SessionFactory]:
        """The sessions of the login's pools, as a test that holds one opens them."""
        return self.sessions.system if login == "system" else self.sessions


@pytest.fixture
async def reserved(
    migration_settings: MigrationSettings, migrated: dict[DatabaseRole, str]
) -> AsyncIterator[Reserved]:
    """As `tight_sessions`, with a reserve of one beside each pool."""
    urls = {
        "runtime": migration_settings.role_urls(),
        "system": migration_settings.system_role_urls(),
    }
    sessions, engines = login_sessions(
        urls["runtime"], dict.fromkeys(DatabaseRole, RESERVED), system_urls=urls["system"]
    )
    await open_and_warm(engines, migration_settings)
    yield Reserved(sessions, urls, engines)
    for engine in engines.values():
        await engine.dispose()


@pytest.mark.parametrize("login", LOGINS)
@pytest.mark.parametrize("role", list(DatabaseRole))
async def test_a_holders_call_beside_a_full_pool_is_served_from_its_reserve(
    reserved: Reserved, role: DatabaseRole, login: str
) -> None:
    """Another checkout holds the pool's one connection, as a slow database's
    writes do. A holder's call does not wait on it: the reserve hands it a
    session at once, well inside the checkout bound it would otherwise wait
    out. The clock holds that handing alone: the reserve's connection is open
    before it starts, and the call's own statement runs after it stops."""
    storage = PgStorageBase(reserved.sessions)
    async with reserved.general(login)[role]() as holder:
        await holder.connection()
        assert reserved.pool(role, login).checkedout() == 1
        with as_holder_call():
            started = time.monotonic()
            async with storage._session_for(A_TABLE_OF[role], org_id=scope_of(login)) as session:
                served = time.monotonic() - started
                assert (await session.execute(text("SELECT 1"))).scalar_one() == 1
                assert reserved.pool(role, login, reserve=True).checkedout() == 1
    assert served < RESERVED.checkout_timeout_seconds


@pytest.mark.parametrize("login", LOGINS)
async def test_a_holders_call_takes_the_pool_while_it_has_a_connection_to_give(
    reserved: Reserved, login: str
) -> None:
    """The reserve is for a full pool only: a pool with a connection free
    serves a holder's call, and the reserve gives none."""
    storage = PgStorageBase(reserved.sessions)
    role = DatabaseRole.CORE
    with as_holder_call():
        async with storage._session_for(A_TABLE_OF[role], org_id=scope_of(login)) as session:
            await session.execute(text("SELECT 1"))
            assert reserved.pool(role, login).checkedout() == 1
            assert reserved.pool(role, login, reserve=True).checkedout() == 0


@pytest.mark.parametrize("login", LOGINS)
@pytest.mark.parametrize("role", list(DatabaseRole))
async def test_a_call_outside_a_holders_never_takes_the_reserve(
    reserved: Reserved, role: DatabaseRole, login: str
) -> None:
    """With the pool full and its reserve free, any other call waits the
    checkout bound on the pool and is refused: bulk work cannot drain the
    reserve, however long it waits."""
    storage = PgStorageBase(reserved.sessions)
    async with reserved.general(login)[role]() as holder:
        await holder.connection()
        with pytest.raises(Unavailable) as refused:
            async with storage._session_for(A_TABLE_OF[role], org_id=scope_of(login)) as session:
                await session.execute(text("SELECT 1"))
        assert reserved.pool(role, login, reserve=True).checkedout() == 0
    assert f"no connection to the {role.value} role ({login} login) within the checkout bound" in (
        refused.value.message
    )


async def test_a_failing_statement_is_logged_without_the_values_bound_to_it(
    pg_sessions: LoginSessions, caplog: pytest.LogCaptureFixture
) -> None:
    """A bound value is a tenant's word or a person's address. The engine
    hides its parameters, so the exception of a statement that fails names
    the statement and the database's own message, and a traceback in a log
    line carries no value."""
    words = "WIPZ_DOWN_ALL_RULZ"
    statement = text("SELECT CAST(:name AS text), 1 / CAST(:zero AS integer)")
    with pytest.raises(DBAPIError) as failed:
        async with pg_sessions[DatabaseRole.CORE]() as session:
            await session.execute(statement, {"name": words, "zero": 0})
    with caplog.at_level(logging.ERROR):
        logging.getLogger(__name__).error("a statement failed", exc_info=failed.value)
    assert "division by zero" in caplog.text
    assert "hide_parameters=True" in caplog.text
    assert words not in caplog.text
