# Software Design and Architecture Guidelines

This document describes how we design and build a multi-tenant,
service-based system in Python, from the object model at the center to
the apps at the edge. It is opinionated on purpose: every rule below is
one we apply, and every shape is one we use.

It is written for a small team: one process, one database, and no
appetite for a rewrite when the system grows. Most rules exist so that
the next step, when load asks for it, is a deployment change and not a
code change. It assumes that an agent writes most of the code and a
person reads it. Some rules, the second impl of every interface above
all, are cheap on that assumption and a tax without it.

## How to Read This

The document has two readers, a person and an agent. It tells the story:
what each part is, and why. Where code can speak, it links the code. The
code is the scaffold, [`scaffold/acme_root/`](scaffold/acme_root/): the
domain-agnostic core of a system in this shape, which a new project
copies and grows. Where a rule needs a domain noun, the text borrows one
from a commerce platform: a catalog, orders, inventory. The nouns are
illustrative; the shapes are not.

A section that deserves one carries a tag, alone on the line under its
heading. There are four:

- `core`: one of the invariants that make a system this architecture. A
  departure is a different architecture.
- `default`: a named choice, a technology or a starting value. A
  project substitutes it through [Technology Choices and How to
  Override Them](#technology-choices-and-how-to-override-them), and a
  substitution is not a deviation.
- `optional`: adopted when its trigger arrives. Its absence is no gap.
- `style`: a house convention, kept for consistency. A departure is a
  low finding at most.

Untagged text is the rule. A departure from it is recorded as a
deviation, in an ADR of the project's own. A tag covers the text under
its own heading, up to the next heading of any level. So a `##` tag
never reaches the `###` sections under it: each carries its own tag, or
none. A principle takes its section's tag. Nuance that only an agent
needs sits in a short `agents-only` comment inside its section, which a
rendered page does not show.

The detail lives in the tools, and that is a choice. This document
tells the story. The [lenses](lenses/README.md) and the skills hold the
detail, and they are stricter than the story on purpose: a lens names
the exact field, call, and breach. The checker (`arch-check`) and the
gates are stricter still, because a program holds only what it can
decide. That ladder keeps the story clean and lets the tools carry the
weight.

## The Core

These are the invariants. Each links the section that states it.

- [One source of truth](#the-domain-as-the-source-of-truth): the object
  model, a library every layer depends on.
- [Entities are frozen](#immutability); an update is a copy written
  back.
- [Every id is a `uuid_v7`](#identifiers), minted above storage.
- [Namespaces are swimlanes](#namespaces-as-swimlanes), each with the
  same shape.
- [Three layers](#separation-of-layers), each depending on the one below
  through interfaces. Managers authorize; storage enforces tenancy.
- [Every layer is defined by interfaces](#interfaces), and each can run
  without its technology.
- [Dependencies arrive through constructors](#injectability), typed by
  interface.
- [All ambient state rides the context](#tenantcontext), every operation's
  first argument.
- [A context stage is evidence](#stages), and only a transition makes
  one.
- [Tenant and operator operations never mix](#the-operator-context).
- [Every write authorizes, verifies, copies, and
  writes](#shape-of-an-operation), with its outbox rows, in one storage
  call.
- [A storage call is short and whole](#storage-principles); every read
  filters by tenant, and every write checks it.
- [Every table has one database role](#database-roles), and nothing
  crosses a role.
- [A migration is compatible with the release before
  it](#migrations).
- [Infrastructure is capabilities behind
  interfaces](#infrastructure-principles); the object model imports
  them, never the reverse.
- [A blob crosses by a presigned URL](#buckets), never through a
  service, and every upload is multipart, so it resumes.
- [The gateway is the only edge](#the-gateway), and it mints the
  context.
- [Domain services are stateless](#stateless-vs-stateful-services).
- [Wire types project the object model](#public-types), and each
  namespace's OpenAPI document is its contract.
- [Calls flow downward](#direction-of-calls).
- [Every handler is idempotent](#idempotency-on-the-consumer-side) on a
  key its producer set.
- [Every push is also a record](#realtime-at-the-edge); the socket
  carries hints.
- [Background work runs in workers](#workers-not-web-service-side-jobs),
  never in a web service.
- [Durable work is a row](#the-work-queue), claimed under a lease and
  fenced by a token.
- [Apps are dumb](#apps-are-dumb).
- [Every process ships from one commit](#deployment), and what two
  releases share changes expand-then-contract.
- [An operational task is a skill](#operations) a person runs with an
  agent, and its credential is the boundary.

## Contents

<!-- toc -->
- [How to Read This](#how-to-read-this)
- [The Core](#the-core)
- [The Domain as the Source of Truth](#the-domain-as-the-source-of-truth)
- [Naming Entities](#naming-entities)
  - [Entities, Value Objects, and Read Models](#entities-value-objects-and-read-models)
  - [Immutability](#immutability)
  - [Identifiers](#identifiers)
- [Namespaces as Swimlanes](#namespaces-as-swimlanes)
  - [Pure Rules](#pure-rules)
- [Separation of Layers](#separation-of-layers)
- [Interfaces](#interfaces)
  - [Multiple impls per interface](#multiple-impls-per-interface)
  - [Composition by decoration](#composition-by-decoration)
  - [Injectability](#injectability)
- [TenantContext](#tenantcontext)
  - [Stages](#stages)
  - [Scopes](#scopes)
  - [The Operator Context](#the-operator-context)
- [The Business Layer](#the-business-layer)
  - [Shape of an Operation](#shape-of-an-operation)
  - [Parameters](#parameters)
  - [Cross-Manager Dependencies](#cross-manager-dependencies)
  - [Operations Without a Principal](#operations-without-a-principal)
- [The Storage Layer](#the-storage-layer)
  - [Storage Principles](#storage-principles)
  - [Namespace Shape](#namespace-shape)
  - [Storage Root](#storage-root)
  - [Defining ORM Classes](#defining-orm-classes)
  - [Translation](#translation)
  - [A Storage Impl](#a-storage-impl)
  - [Cross-Storage Dependencies](#cross-storage-dependencies)
  - [Database Roles](#database-roles)
  - [The Second Fence](#the-second-fence)
  - [Migrations](#migrations)
- [Infrastructure](#infrastructure)
  - [Infrastructure Principles](#infrastructure-principles)
  - [InfraInterface Root](#infrainterface-root)
  - [Cache](#cache)
  - [Buckets](#buckets)
  - [Topics](#topics)
  - [Queues](#queues)
  - [Secrets](#secrets)
  - [Feature Flags](#feature-flags)
  - [Idempotency](#idempotency)
- [The Network Layer](#the-network-layer)
  - [How It Starts and Where It Goes](#how-it-starts-and-where-it-goes)
  - [Web Services as Scalability Units](#web-services-as-scalability-units)
  - [Domain Services vs App-Specific Services](#domain-services-vs-app-specific-services)
  - [Custodian Services](#custodian-services)
  - [At a Glance](#at-a-glance)
  - [Stateless vs Stateful Services](#stateless-vs-stateful-services)
  - [Service Interfaces and Impls](#service-interfaces-and-impls)
  - [The Gateway](#the-gateway)
  - [Auth: the Gateway Verifies, the Tenancy Domain Owns](#auth-the-gateway-verifies-the-tenancy-domain-owns)
  - [Intra-Service Communication](#intra-service-communication)
  - [Public Types](#public-types)
  - [From OM to Wire](#from-om-to-wire)
  - [Clients Live in One Place](#clients-live-in-one-place)
  - [Direction of Calls](#direction-of-calls)
  - [Idempotency on the Consumer Side](#idempotency-on-the-consumer-side)
  - [Realtime at the Edge](#realtime-at-the-edge)
  - [Wait-for-Response vs Fire-and-Forget](#wait-for-response-vs-fire-and-forget)
  - [Long-Running Orchestrations](#long-running-orchestrations)
- [Worker Roles](#worker-roles)
  - [Workers, Not Web-Service Side Jobs](#workers-not-web-service-side-jobs)
  - [The Work Queue](#the-work-queue)
  - [Shape of a Worker](#shape-of-a-worker)
  - [Shutdown](#shutdown)
  - [Maintenance Without a Scheduler](#maintenance-without-a-scheduler)
  - [Leases on a Leasable Resource](#leases-on-a-leasable-resource)
  - [Implementation Options](#implementation-options)
- [Apps](#apps)
  - [Apps as Products](#apps-as-products)
  - [Apps Are Dumb](#apps-are-dumb)
  - [Push-First Apps](#push-first-apps)
- [Client App Architecture](#client-app-architecture)
  - [Stack](#stack)
  - [Client Rendering](#client-rendering)
  - [State and Data](#state-and-data)
  - [Views, View-Models, Models](#views-view-models-models)
  - [API Access](#api-access)
  - [One Tenant at a Time](#one-tenant-at-a-time)
  - [Flags in the Client](#flags-in-the-client)
  - [Realtime: One Channel per App](#realtime-one-channel-per-app)
  - [The Operator Console](#the-operator-console)
  - [The CLI Is Different](#the-cli-is-different)
- [Deployment](#deployment)
  - [Cloud: AWS](#cloud-aws)
  - [Infrastructure as Code](#infrastructure-as-code)
  - [Migrating a Deployed Database](#migrating-a-deployed-database)
  - [Local: Docker Compose](#local-docker-compose)
  - [Twins for External Services](#twins-for-external-services)
  - [What a Process Refuses](#what-a-process-refuses)
  - [Security Defaults](#security-defaults)
- [Operations](#operations)
  - [Operator Roles](#operator-roles)
  - [Operator Credentials](#operator-credentials)
  - [Operational Skills](#operational-skills)
  - [Dashboards and Alarms as Code](#dashboards-and-alarms-as-code)
  - [Scale-Out as a Lever](#scale-out-as-a-lever)
  - [Cost Boundaries](#cost-boundaries)
  - [Creating and Destroying an Environment](#creating-and-destroying-an-environment)
  - [Traffic and Stress](#traffic-and-stress)
  - [The Telemetry Round Trip](#the-telemetry-round-trip)
- [Monorepo Folder Structure](#monorepo-folder-structure)
  - [Layout Conventions](#layout-conventions)
- [Documentation as Code](#documentation-as-code)
  - [A README at Every Level](#a-readme-at-every-level)
  - [The Knowledge Map](#the-knowledge-map)
- [Telemetry](#telemetry)
  - [Logs](#logs)
  - [Traces and Metrics](#traces-and-metrics)
  - [Error Tracking](#error-tracking)
  - [Correlation Across a Handoff](#correlation-across-a-handoff)
- [Cross-Cutting Conventions](#cross-cutting-conventions)
  - [Exceptions](#exceptions)
  - [Configuration](#configuration)
  - [The App Container](#the-app-container)
  - [Records of Decisions](#records-of-decisions)
  - [Tests](#tests)
- [Technology Choices and How to Override Them](#technology-choices-and-how-to-override-them)
  - [Versions](#versions)
  - [Overriding a Choice](#overriding-a-choice)
- [Scalability by Design](#scalability-by-design)
- [Resilience by Design](#resilience-by-design)
- [What This Document Does Not Cover](#what-this-document-does-not-cover)
- [Next: An End-to-End Reference Implementation](#next-an-end-to-end-reference-implementation)
<!-- /toc -->

## The Domain as the Source of Truth

`core`

Good design starts with a clear domain: the nouns we use to describe the
product, and how they relate. For a commerce platform they are
`Product`, `Order`, `Shipment`, `Warehouse`, and `Invoice`. Every layer
refers back to them, so they are defined in one place.

That place is an object model (OM) of the business domain:
handwritten, pure Python classes on Pydantic, shipped as a standalone
library rather than a service or an app. Every application that
depends on it shares its vocabulary, and it lives in the monorepo with
them, so the domain evolves with the system.

The OM is the source of truth for entities. The wire format is not, and
neither is the table layout. The network layer projects entities onto
the wire, and the storage layer onto rows. Neither projection changes
the OM to suit itself.

> **Principle:** The domain has one source of truth: a standalone OM
> library. Every layer depends on it; nothing redefines it.

## Naming Entities

Every entity in the domain is named by a class in the object model.

A noun the scaffold brings is qualified by what it does, and the bare
everyday noun is the product's. A system copies the scaffold, so the
scaffold's nouns and the product's share one codebase, one database,
one API, and one portal. A clinic needs its sessions, a ticketing
product its events, a staffing tool its resources, and a factory its
lines and steps. So the scaffold signs a person in with an
`AuthSession`, records a change as a `ChangeEvent`, leases a
`LeasableResource` to the head of its `WaitLine`, and lands what an
orchestration writes as an `OrchestrationStep`; its root is `OmBase`.
A noun stays bare when no product gives it a meaning of its own: it
names a mechanism, or it means the same in every product. The
scaffold's `Org`, `User`, `Membership`, `Identity`, `Invitation`,
`Lease`, `File`, and `Orchestration` are bare by design.
The qualifier names the mechanism, never the product that adopts it,
and no name says "domain". It holds on every surface the noun reaches:
the class, the table, the route, the kinds, the settings, and the
labels.

First comes a small set of mixins, each one trait. An entity composes
the mixins it needs, in a fixed order, so its signature reads as a
description. The base module holds them, with the root and the two
helpers every constructor needs, `new_id()` and `utcnow()`
([`base.py`](scaffold/acme_root/om/src/acme/om/base.py)):

``` python
def new_id() -> UUID:
    return uuid7()  # time-ordered, from the standard library

def utcnow() -> datetime:
    return datetime.now(UTC)

class OmBase(BaseModel):  # the root; holds no fields
    model_config = ConfigDict(frozen=True, extra="forbid")

class Identifiable(OmBase):
    id: UUID  # uuid_v7, from new_id()
class Named(OmBase):
    name: str
class Created(OmBase):
    created_at: datetime
class Trackable(Created):
    updated_at: datetime
    created_by: UUID
    updated_by: UUID
class SoftDeletable(OmBase):
    deleted_at: datetime | None = None
    deleted_by: UUID | None = None
```

A warehouse is `Identifiable`, `Named`, `Trackable`, and
`SoftDeletable`: identity first, then the label, the lifecycle, and the
cross-cutting traits. It takes a mixin only where an operation exercises
it: `Trackable` where an update exists, `SoftDeletable` where a delete
does.

| Mixin           | What the entity promises                    |
|-----------------|---------------------------------------------|
| `Identifiable`  | it has an identity                          |
| `Named`         | it carries a human-facing label             |
| `Created`       | it has a birth time, and nothing more       |
| `Trackable`     | its lifecycle is recorded, by whom and when |
| `SoftDeletable` | it can be hidden without being purged       |

An append-only record, a change event or a ledger line, is `Identifiable`
and carries its time in a field of its own: `created_at` from `Created`,
or a name of its own, as a change event's `produced_at`. It is never updated,
so it has no `updated_at`, and never hidden, so no `deleted_at`. The one
write it takes after its birth is erasure, which redacts a person's
fields in place.

A row the system writes for its own bookkeeping composes `Created`,
since no person made it. Two are touched by every namespace, and each is
declared once, in its own namespace: the `OutboxRow` that announces a
write and the `IdempotencyRecord` that owns a retry. A work item looks
like bookkeeping and is `Trackable`: the person who enqueued it is its
attribution, and the system signs its later writes with `EMPTY_UUID`.

The base module also names `PROVENANCE_FIELDS`, which no caller
rewrites, and each entity declares `MANAGER_OWNED_FIELDS`, which its
manager sets ([Shape of an Operation](#shape-of-an-operation)).
`extra="forbid"` on the root makes a misspelled field a construction
error, on every class of the chain.

> **Principle:** Inheritance expresses abstraction, not code reuse.
> Each mixin is a promise about what the entity is.

### Entities, Value Objects, and Read Models

Three kinds of class live on the base chain. An **entity** has an
identity and is stored: `Order`, `Warehouse`. A **value object** is a
typed piece of an entity with no identity of its own, an `Address` or a
`Money` amount, stored inline with its owner. A **read model** is a
shape a manager returns that is not an entity, such as `StockLevel`
across warehouses. It carries no mixins, and a stored copy of one is
derived and rebuildable.

Typed filters and groupings, `OrderFilter` and `StockGroupBy`, are
value objects too. They pass through manager and storage interfaces
unchanged, so an aggregation runs in SQL on one storage impl and in
Python on the other while the caller writes the same code.

### Immutability

`core`

> **Principle:** OM entities are immutable. Updates happen by
> copy-and-write, never by mutation.

Everything on the base chain is frozen, so a `Warehouse` read from
storage is a snapshot, not a live handle. An update takes the entity,
makes a modified copy, and passes the copy to a write. Shared
references stay safe across async tasks. The copy is `model_copy` when
every new value already has its field's type, and `model_validate` from
a dict when it carries dumped data, so the values are validated.

Frozen reaches inside. Fields are tuples and frozen models, never a
`list` or a `dict`, and a mapping field is a `FrozenMapping`, which
wraps what pydantic builds, all the way down, in a `MappingProxyType`.
The one exception is the SQLAlchemy row classes, which the session must
mutate. They never leave the storage impl.

<!-- agents-only
- A bare `Mapping` on a frozen model still holds a mutable dict.
  `FrozenMapping` freezes on the way in, nested lists into tuples, and
  its serializer dumps plain dicts and lists on the way out.
- Pydantic does not validate a default, so an empty `FrozenMapping` is
  `Field(default_factory=dict, validate_default=True)`.
- `model_validate` given an instance returns it unvalidated: pass it a
  dict.
-->

### Identifiers

`core`

Every id is a `uuid_v7`: a millisecond timestamp in front and randomness
behind. It is time-ordered, and that buys index locality: an insert
lands at the tail of its B-tree, and a list in id order pages by id. An
id is not a clock, though. Two processes mint with two clocks, so its
time is near the truth and never the truth. When a record's time
matters, it is a field of its own, such as `created_at`. The one place
an id's time is read, on purpose, is the lease of a pending idempotency
record: it runs from the attempt's `attempt_id`, a `uuid_v7`, and a
lease needs no more than near the truth
([`attempt.py`](scaffold/acme_root/om/src/acme/om/idempotency/types/attempt.py)).

Whoever constructs the entity mints its id, above the storage layer,
with `new_id()`. The database never assigns one, and nothing reads one
back. The one exception is a record a second run must find rather than
make again: what an outside delivery creates, or what a step of an
orchestration makes. Its id is `derived_id(key, at, part)`, a v7 whose
time is `at` and whose random bits come from a key that names the
record: the delivery's key, or the orchestration record with the row
as `part` ([`base.py`](scaffold/acme_root/om/src/acme/om/base.py)). A
second run presents the same id, so its create meets the row already
there and creates nothing.

`EMPTY_UUID`, the zero UUID, means the system: not a tenant and not a
person. It is the `org_id` of cross-tenant reference data, and the value
of a required reference nobody owns, such as `updated_by` on a work
item the system claimed. A reference that is genuinely optional is
`None`.

> **Principle:** Every id is `uuid_v7`, minted above storage with
> `new_id()`, or with `derived_id()` from a key that names the record,
> so a second run makes the same id. The order is for the index; the
> time is a field, save for the one lease that reads an attempt's id.

## Namespaces as Swimlanes

`core`

The object model is split into namespaces, each a swimlane of the
product. A warehouse is a long-lived thing we maintain. An order is
something we create, fulfil, and report on. The two interact constantly
and stay separate domains, and neither is buried under the other.

Every namespace has the same shape. The scaffold's `media` is the plain
case ([`om/media/`](scaffold/acme_root/om/src/acme/om/media/)):

```text
acme/om/orders/
    __init__.py    # re-exports OrderManagerInterface
    manager.py     # the manager interface
    types/         # entities, value objects, read models
    impl/          # the manager impl
    storage/       # storage interface, impls, tables
    rules.py       # pure functions, when there are any
```

Names follow the namespace: `OrderManagerInterface`,
`OrderStorageInterface`, and an impl with its technology last,
`OrderStoragePostgresImpl`. A storage operation reads or writes
(`read_orders`, `write_order`). A manager operation names what the
caller asks for (`get_orders`), or the domain's own verb
(`place_order`). A work handler is `<Kind>HandlerImpl`, its kind in
CamelCase.

Cross-cutting concerns are namespaces like any other: tenancy, change
events, the outbox, idempotency, work. None is a utility off the root.
Audit, who did what and from which app, is a kind of change event: an
audit entry is a `ChangeEvent` with an audit kind, in the change events
namespace's stream
([Realtime at the Edge](#realtime-at-the-edge)). Audit becomes a
namespace of its own when it gains a reader of its own, such as a
screen that lists who did what, or an export, or when it must be kept
longer than the stream.

### Pure Rules

A namespace with real business logic keeps its pure part in one module
of plain functions, `rules.py`: pricing, eligibility, a table a decision
reads ([`rules.py`](scaffold/acme_root/om/src/acme/om/media/rules.py)).
They take values and return values, and read no storage, clock, or
settings. So they test without infrastructure, and two storage impls
that compute the same aggregate call the same function. A rule the
engine must evaluate inside a statement is spelled there once more,
named, and the contract case that runs both impls holds the two
spellings together.

> **Principle:** A namespace's rules are pure functions in one module,
> called by its storage and its managers alike.

## Separation of Layers

`core`

The system has three layers. **Network** receives requests, shapes
responses, and enforces protocols. **Business** is the object model:
entities, managers, operations. **Storage** is persistence, under the
object model and apart from it. An upper layer depends on the
interfaces of a lower one, never on its internals, and infrastructure is
injected into any of them without leaking a technology across.

Managers authorize; storage enforces tenancy. Permissions are a business
decision, so they sit in the manager beside the operation they guard.
Tenancy is a data boundary, so it sits in storage, where every query
carries the tenant. So a request that reaches storage was authorized,
and a query that reaches the database cannot cross a tenant.

In the scaffold, the network layer is
[`services/api/`](scaffold/acme_root/services/api/), the object model
and its storage are [`om/`](scaffold/acme_root/om/), and the
capabilities are [`infra/`](scaffold/acme_root/infra/):

``` mermaid
flowchart TD
    App[Apps] --> GW[Gateway: mints the context]
    GW --> Svc[Service impls: translate, compose]
    Svc --> Mgr[Managers: authorize, decide]
    Mgr --> Sto[Storage: tenancy, persistence]
    Sto --> DB[(Database roles)]
    Svc -.-> Infra[Infrastructure capabilities]
    Mgr -.-> Infra
```

> **Principle:** Three layers: Network, Business, Storage. Upper
> depends on lower through interfaces only. Infrastructure cross-cuts
> without leaking technology. Managers authorize; storage enforces
> tenancy.

## Interfaces

`core`

Every layer is defined by its interfaces. A manager, a storage, a
service: each exposes a `*Interface`, an `ABC` of async methods whose
signatures are the contract
([`manager.py`](scaffold/acme_root/om/src/acme/om/media/manager.py)):

``` python
class MediaManagerInterface(ABC):
    @abstractmethod
    async def get_file(self, ctx: TenantContext, file_id: UUID) -> File: ...
    @abstractmethod
    async def confirm_file(self, ctx: TenantContext, file_id: UUID) -> File: ...
```

The interface describes a capability; the impl decides how to deliver
it. That split makes impls mockable and injectable, and an impl that
forgets a method will not instantiate.

### Multiple impls per interface

Every interface can be satisfied without its technology. A storage, a
capability, and an external service each get an in-memory impl or a
deterministic twin beside the real one: `InventoryStoragePostgresImpl`
and `InventoryStorageMemoryImpl`. A manager needs no second class: over
the memory roots it already runs without technology. A service interface
pairs its in-process impl with the typed client, written the day a
process stops holding what the callee needs.

The memory impl is a full second implementation, not a stub, and one
suite of contract cases runs both: the named atomic methods, the
compare-and-set, every unique key. Without those cases, a lenient
memory impl passes where the engine refuses, and the pair is two impls
of two contracts. For a person the pair is overhead; for an agent it is
cheap, and it lets a whole application run in-process in a test.

### Composition by decoration

Because an impl depends on an interface, impls compose. A mixed cache
holds a local and a cloud `CacheInterface` and is itself one, and the
caller cannot tell where a hit came from. Retry, metrics, and tracing
wrappers take the same shape. A manager takes a decorated capability;
it never wraps its storage.

A dependency that is down does not fail fast: every call pays the full
timeout, and the timeouts exhaust the pool. A breaker cuts it off. It
counts consecutive failures, refuses at once for a cool-down past a
bound from settings, and then lets one call through
([`breaker.py`](scaffold/acme_root/infra/src/acme/infra/breaker.py)). An
open breaker answers the way the dependency's own failure answers: the
unavailable exception where the interface raises, and a miss over a
cache, whose failure is a miss. It declines to pay the timeout, never to
keep the contract.

A breaker protects only the process that holds it, and every other
process pays the same timeouts before its own opens. Processes that call
one provider share what they learn of it through the outage signal
([`outages/`](scaffold/acme_root/infra/src/acme/infra/outages/)). A mark
names the provider and the credential, the org that holds it and the
secret's name, never its value, and carries a time to retry. A caller
marks the pair when its calls fail together, reads it before it calls,
and clears it when a call succeeds. One process takes the null signal,
which never marks, since its breaker holds what its calls learned.
Processes on a shared cache share one signal there, and it fails open as
the cache does: a cache that cannot answer is a pair with no mark. A
step that reads a mark does not call. It parks its record on
`provider_unavailable` until the retry time. Every park on one mark
lands the same wake for then, which resumes the org's parked records
staggered
([Long-Running Orchestrations](#long-running-orchestrations)).

### Injectability

`core`

> **Principle:** Dependencies are injected through constructors and
> typed by interface, never by impl.

A root constructs the impls in order and wires them: storage, managers,
services. A constructor takes what is structural and lives as long as
the process: storages, peer managers, capabilities, and a frozen options
object built once from settings. What one operation needs, the actor
and the request, arrives in the context, per call. Managers never read
the environment. When two managers need each other, the cycle is
broken above them: move the shared operation down, or pass a narrow
callable.

## TenantContext

`core`

Every operation takes a context first. It says who is acting, for which
tenant, with what role, from which app, under which request. `TenantContext`
is a tenant operation's context, the one most operations take
([`context.py`](scaffold/acme_root/om/src/acme/om/context.py)):

``` python
class SecurityContext(OmBase):
    user_id: UUID
    org_id: UUID
    role: Role
    permissions: tuple[Permission, ...]
    teams: tuple[UUID, ...] = ()
    credential_kind: CredentialKind
    credential_id: UUID = EMPTY_UUID  # the auth session or key; EMPTY_UUID for internal contexts

class RequestContext(OmBase):
    request_id: UUID
    app: AppContext
    trace_id: str | None = None
    traceparent: str | None = None
    caused_by_request_id: UUID | None = None
    deadline: datetime | None = None  # when this request's time runs out

class TenantContext(RequestContext):
    security: SecurityContext  # org_id, user_id as properties; require(), in_team()
```

Permissions are a pure function of role, one table in the tenancy
namespace's `rules.py`. A credential never carries a role above its
issuer's, at every use: an API key acts at the lower of its own role and
its issuer's current one. The role reserved for services is no rung a
person can mint. Teams are a second axis inside a tenant, read with
`ctx.in_team`.

The context carries ids and facts, never entities. `request_id` is
stamped once, at the edge, and reaches every log line, audit row, and
error envelope. `caused_by_request_id` is empty at the edge and names
the request behind a handoff. `ctx.require(Permission.WRITE)`, which
raises `NotAuthorized`, at the top of a manager method keeps
authorization in the business layer. A context is immutable, and
nothing reaches around it through a global or a thread local.

> **Principle:** All ambient state flows through the context. No
> globals, no thread locals, no hidden lookups.

### Stages

`core`

A request proves who is behind it in steps, and each step is a type
([`context.py`](scaffold/acme_root/om/src/acme/om/context.py)):

```text
RequestContext            a request exists; nobody is known yet
  ├─ IdentityContext      a person is verified by their own sign-in
  │    └─ OperatorContext the person is on the operator allowlist
  └─ TenantContext        a membership: one tenant, one user, one role
```

A stage subclasses the stage it refines, so a function asking for the
weaker one accepts the stronger, never the reverse. `TenantContext` does
not refine `IdentityContext`: an API key or a worker has no sign-in
behind it. The chain grows below `TenantContext` only when operations come
to rely on a role instead of requiring a permission.

The request stage is minted at an edge: the gateway, the worker loop,
the bootstrap command. Every stage above it comes from a transition, an
operation of the tenancy manager that consults the evidence and returns
the next stage or refuses: `authenticate` for `TenantContext`,
`admit_operator` for `OperatorContext`. Nothing else constructs one,
and `arch-check` holds the construction sites to that.

The stage is the proof. An operation takes the weakest stage that proves
what it needs and never checks it again, and the type checker refuses a
caller holding less. A sign-in route cannot reach a tenant manager.

A stage lives as long as what minted it. A socket holds its `TenantContext`
and closes when the evidence goes: at the auth session's expiry, on a change
on the bus that ends it, such as `tenancy.auth_session.revoked`, and on a
recheck that finds the auth session or the membership ended or the role
changed. The recheck runs every `realtime_recheck_seconds`, a setting of
the realtime service beside its other bounds. It is not activity and
never moves `last_seen_at`. The server does not cap a connection's life,
since the recheck bounds its trust, and closing a socket never ends its
auth session.

> **Principle:** A context stage is evidence. Only a transition
> produces it, its type is the proof, and an operation takes the
> weakest stage that proves what it needs.

### Scopes

Some consumers need less than a stage carries, and should not see the
permissions. Each declares a scope: a `Protocol` naming what it reads,
which a stage satisfies by carrying the members. `TenantScope` is
`org_id`, and `ActorScope` adds `user_id`. `ProvenanceScope` joins the
actor and the request, and `outbox_row` takes it to stamp provenance.
A scope is a view a context already satisfies, not a contract an impl
is written to, so it is a `Protocol` and not an `ABC`.

A combination gets a name only when it is a domain concept, as
provenance is. A scope never proves a stage, since anything with the
right fields satisfies one, so a tenant operation still takes
`TenantContext`. And a manager never arrives on a context, as a request id
never arrives in a constructor.

> **Principle:** Scopes are typed capability boundaries. A consumer
> declares the narrowest scope it needs, a context satisfies it
> structurally, and no scope carries the object graph.

### The Operator Context

`core`

The people who run the system ask what no tenant context answers:
usage across organizations, health, global configuration. That is a
second plane with its own context, `OperatorContext`: the identity stage
refined by `admit_operator` when the identity is on the operator
allowlist. It has no `org_id`, on purpose.

An operation takes `TenantContext` or `OperatorContext`, never a choice
between them. Only three kinds take a weaker stage: a transition, an
identity's own operations before any tenant, and [Operations Without a
Principal](#operations-without-a-principal). An operator reads a
tenant's rows only by naming the tenant, and every such read is
recorded.

> **Principle:** Tenant operations take `TenantContext`; operator
> operations take `OperatorContext`. The two never mix in one
> signature.

## The Business Layer

The business layer is where the object model comes alive. A manager
exposes operations through its interface, takes a context first, and
returns entities or read models. Its impl holds its storage, the peers
it composes, and its capabilities, all injected, and `build_managers`
wires every manager at boot into one frozen object
([`root.py`](scaffold/acme_root/om/src/acme/om/root.py)).

An interface is read whole by whoever touches one operation of it. When
a manager's interface passes what one reader holds, the manager keeps
its core and delegates its other duties. A delegate is an interface and
an impl of the same namespace, named after the namespace and the duty:
`TenancyCredentialsManagerInterface`. The root builds each delegate and
hands it to the manager, and a caller outside the namespace reaches it
through the manager, as `managers.tenancy.credentials`
([`manager.py`](scaffold/acme_root/om/src/acme/om/tenancy/manager.py)).
Inside the namespace, the root may hand a delegate a sibling it calls,
or a narrow callable for one operation of the manager.

No count decides a split: a count cannot tell one duty from several.
Past twenty operations, or the number the project sets, `arch-check`
names a manager interface and fails none, and a review reads it. The
manager delegates when its operations fall into duties its callers use
apart. It stays whole when they are one duty a split would cut, and the
review says so.

### Shape of an Operation

`core`

Every write takes four steps: authorize, verify, copy, write. Read it
once and you can read every manager
([`manager.py`](scaffold/acme_root/om/src/acme/om/media/impl/manager.py)):

``` python
async def confirm_file(self, ctx: TenantContext, file_id: UUID) -> File:
    ctx.require(Permission.WRITE)             # authorize
    file = await self.get_file(ctx, file_id)  # verify: it exists, in this tenant
    ...                                       # and its object has arrived
    stored = file.model_copy(                 # copy
        update={"status": FileStatus.STORED, "updated_at": utcnow(), "updated_by": ctx.user_id}
    )
    await self._write(ctx, stored, "updated")  # write
    return stored

async def _write(self, ctx: TenantContext, file: File, action: str) -> None:
    rows = (outbox_row(ctx, f"media.file.{action}", file.id, {}),)
    await self._storage.write_file(ctx.org_id, file, rows)  # the row and its outbox rows, one call
    await self._relay.relay_all(ctx.org_id, rows)
```

The row and the outbox rows that announce it land in one storage call.
Relaying them at once is optional, and never raises: the write has
committed, so a failure is left to the sweep.

A create receives the entity whole, its id from `new_id()`. The id
stays as constructed, and the manager's copy stamps the times, the
actor, and the fields that are its own to decide. A create
whose id is already written returns the row as stored, because the only
way to present an id twice is a retry.

An update starts from the stored row, and two sets stay as stored:
`PROVENANCE_FIELDS` (`created_at`, `created_by`, `deleted_at`,
`deleted_by`) and the entity's `MANAGER_OWNED_FIELDS`, such as a status
its transitions own. The caller's fields come in by `model_validate`.
The manager sets `updated_at` and `updated_by` on every update, and the
`deleted_*` pair on a soft delete, and returns what it wrote. A partial
update is the service impl's: it reads the entity, applies the set
fields, and hands over the whole.

Last writer wins by default. An entity whose concurrent edits matter
carries a `version`, and its update is a compare-and-set against the
version the caller names, the `If-Match` of a `PATCH` or an
`expected_version` field, never one re-read inside the update. A
mismatch is `PreconditionFailed`.

<!-- agents-only
- A create that issues a secret stores its digest and shows the secret
  once. Its rerun under the same idempotency key re-mints the secret on
  the row it finds, guarded by the record's `attempt_id`, and a replay
  returns the row with the secret absent (NET-25, NET-31).
- A `PATCH` on a versioned entity with neither `If-Match` nor
  `expected_version` is `ValidationFailed`.
-->

### Parameters

Parameters run from the broadest scope to the narrowest. A storage
method starts with `org_id`, then `user_id` where the scope is personal.
A manager method takes the context, which holds both, so `(ctx,
customer_id, order_id, line_id)` peels customer, order, line. Optional
filters follow as keywords with defaults.

### Cross-Manager Dependencies

A manager that needs another takes it in its impl's constructor, and
its interface does not change. It calls a peer for a fact its own
decision rests on. A step that joins two namespaces' operations,
reserving stock and then placing the order, belongs to the service
impl, because a split may put one behind a wire.

### Operations Without a Principal

A few operations run before any principal exists, or across every
tenant, and take the request stage, `RequestContext`. Some produce a
stage: signing up, signing in, claiming work, starting a sweep. A
webhook's lookup of the integration that owns its token takes it too,
and produces none. Some are bookkeeping, relaying the outbox or expiring
a lease, and read across tenants, getting each row's tenant back. And a
handoff of a row a tenant's write produced takes the tenant id alone. A
sweep that performs a tenant operation asks for one service context per
tenant, whose user is `EMPTY_UUID`. A deleted tenant keeps its context
until a pass finds nothing of it left and marks it purged. A purge
across tenants that finds a tenant's row, and must act in that tenant
before the row goes, such as asking another manager to erase the files
attached to it, asks `sweep_context` for the context the pass minted
for the tenant. Under the pass's request stage that reads nothing. A
tenant marked purged has none, and its row goes as it is. Each is
declared on its interface, and a test names every one.

An integration that acts for a person produces a stage too.
`member_context` turns its request stage into the `TenantContext` of
the live member whose address it names, found by the address's digest,
with the member's own role and the credential kind `INTERNAL`. The
address counts only once the person's sign-in through the identity
provider proved it. Only an integration's handler passes one, and only
an address its provider vouches is the acting person's own: one the
provider verified and carried as the actor's in the payload it signed,
or one the handler read from the provider by the actor id that payload
carries. An address the actor typed at the provider, such as a
message's sender or a commit's author, is never one, signed or not. A
person who is no member, a removed member, or an unproven address gets
none, and the call acts as nobody.

## The Storage Layer

The storage layer persists what the business layer gives it and returns
it on request. It does not orchestrate. It does not decide. It never
surprises.

### Storage Principles

`core`

- The code never relies on a relationship the database knows about: no
  assumed cascade, no join the schema happens to allow.
- No transaction outlives a storage call. An operation is one statement
  or one short unit whose commit the impl owns. An invariant two rows
  hold together, a queue claim or a core row and its outbox rows, is one
  named atomic method.
- Joins stay inside an impl. No trigger, no database function: what
  happens, happens in our code.
- Ids are passed top-down, from `new_id()` or `derived_id()`, and never
  read back.
- Defaults live in the object model.
- A new engine changes only `impl/`, and a swap is done when the
  contract suite passes, not when it compiles.
- Every read that returns a list is bounded in its statement, by a bound
  the caller picks.
- Tenancy is enforced on every read and checked on every write. The
  `org_id` predicate is the fence, and a case that presents another
  tenant's id is its evidence.
- Row-level security is a second fence, taken by default. It holds a
  query whose predicate went missing, and nothing assumes it is there.

### Namespace Shape

Storage has the namespace shape, under its namespace: an interface, the
impls under `impl/`, and the table classes under `tables/`, never
exposed
([`storage/`](scaffold/acme_root/om/src/acme/om/media/storage/)). Every
operation takes `org_id`, and a scope that is personal within a tenant
takes `user_id` too; both appear in every `WHERE`. The interface never
names its technology.

A write on a `core`-role entity takes the outbox rows that announce it,
landed in the same transaction, and a write that also starts work adds
a row of kind `work.<kind>`. Create and update are two methods: an
insert that reports an existing id without touching it, and an upsert.
A create with more than one unique key returns which collided, an
`InsertOutcome`. The outbox row carries its own `org_id`, because the
relay runs with no context, and the provenance of the write
([`row.py`](scaffold/acme_root/om/src/acme/om/outbox/types/row.py)):

``` python
class OutboxRow(Identifiable, Created):
    org_id: UUID    # the relay runs with no context
    kind: str       # "<namespace>.<entity>.<action>", or "work.<kind>"
    target_id: UUID
    payload: FrozenMapping = Field(default_factory=dict, validate_default=True)
    actor_id: UUID  # the write's principal; EMPTY_UUID for the system
    request_id: UUID
    traceparent: str | None = None
    app: str
    done_at: datetime | None = None
    attempts: int = 0
    next_attempt_at: datetime | None = None
    last_error: str | None = None
    failed_at: datetime | None = None
```

A row the relay cannot carry keeps its error and waits a growing delay,
so it stops nothing behind it, and past its last attempt it is failed, a
dead letter that an audit entry names.

A few tables hold no tenant's rows. A global table's methods take no
tenant, an identity table's take `identity_id`, a cross-tenant sweep
returns `(org_id, entity)` pairs, and the lookups before an identity is
known name no one. The project names each of them in one list, which
`arch-check` holds the code to
([`pyproject.toml`](scaffold/acme_root/pyproject.toml)). A signature
only offers the tenant, so every storage method arrives with a case that
presents another tenant's identifier and finds nothing.

### Storage Root

One root, `StorageInterface`, has a getter per namespace storage,
`healthcheck()`, and `close()`. Two impls exist from day one,
`StoragePostgresImpl` and `StorageMemoryImpl`, and each builds every
namespace impl and wires their dependencies
([`root.py`](scaffold/acme_root/om/src/acme/om/storage/root.py)).

### Defining ORM Classes

Table classes mirror the OM mixins
([`base.py`](scaffold/acme_root/om/src/acme/om/storage/tables/base.py)).
`IdentifiableMixin` carries `id` and the storage-only `org_id`, indexed
on its own unless the table sets `__org_id_index__ = False` because
`org_id` already leads one of its compound indexes.
`GlobalIdentifiableMixin` carries `id` alone, for a global table, and a
table whose rows belong to an identity declares its identity column,
which the scope map names. `TrackableMixin` carries `created_at`,
`updated_at`, `created_by`, and `updated_by`, and `SoftDeletableMixin`
carries `deleted_at` and `deleted_by`, in the OM's order. Every datetime
column carries its time zone.

Tables carry `org_id`; tenant entities do not, save one whose reader
has no tenant, such as the outbox row. Row classes are mutable and never
leave the impl. Mixin columns come first, pinned by negative
`sort_order` bands, and a new column goes last. Indexes follow what the
SQL filters on. A unique key a tenant supplies leads with `org_id`, and
one on a `SoftDeletable` table is unique among the living.

### Translation

Three module-level helpers translate
([`translation.py`](scaffold/acme_root/om/src/acme/om/storage/utils/translation.py)):
`to_row` builds a row, `to_model` reads one, and `apply_row` updates one
in place. Value objects go into JSON columns, so a namespace with plain
shapes writes no translation code. A stored value object only gains
optional, defaulted fields, staged across a rollout
([Deployment](#deployment)), and a rename is a migration first.

### A Storage Impl

A Postgres impl extends `PgStorageBase`, which holds the two write
primitives: `_insert`, which reports an existing id or key, and
`_upsert`, which checks the tenant of the row it replaces and refuses
another's as `Conflict`
([`pg_base.py`](scaffold/acme_root/om/src/acme/om/storage/impl/pg_base.py)).
Outbox rows land only when the insert won. An id another tenant holds is
reported the same way, and the manager's read-back under its own tenant
finds nothing and refuses the create as `Conflict`.

Every statement passes one funnel, `_session_for(stmt, *, org_id,
user_id, identity_id)`. It routes the statement to its role's engine,
uses the system login only for the system scope, `EMPTY_UUID`, and sets
the scope on the transaction for [The Second Fence](#the-second-fence).
Each operation opens and commits its own short session, and every
statement carries a deadline from settings.

### Cross-Storage Dependencies

A storage impl that needs another takes it through its constructor: the
order storage reads a pick list's warehouses through
`InventoryStorageInterface`, under the same tenant, rather than joining
another namespace's table.

### Database Roles

`core`

Tenant metadata is small and read on every request. Event streams are
append-only. A work queue is hot and tiny. One schema would give them
one pool and one backup, and a scan would compete with a claim.

A **database role** is a schema with its own connection URL and its own
migration chain; our word, not a Postgres login role. Every table has
exactly one, named in one map
([`roles.py`](scaffold/acme_root/om/src/acme/om/storage/roles.py)):

| Role       | Holds                                                  |
|------------|--------------------------------------------------------|
| `core`     | the system of record: tenancy, catalog, orders, config |
| `activity` | append-only streams: change events, audit, ledgers     |
| `queue`    | the work queue and the channels that wake workers      |
| `admin`    | the operator plane's own state, global rows            |

In the cloud, one instance holds every role, for its price. When metrics
demand it, a role moves to its own, and the cut-over is one URL. The
local stack runs each role on an instance of its own, so every local run
proves that nothing crosses a role
([Local: Docker Compose](#local-docker-compose)). A login and a grant
live on one instance, so the migrate command makes them on each one a
role lives on. Each role's pool declares its size, its wait bound, and
the reserve a holder's call takes when it is full
([The Gateway](#the-gateway)), and the connection budget counts every
process that can run at once.

Nothing crosses a role, so a handoff after a core write is never a
second write a manager remembers. The manager writes the core row and
its outbox rows in one atomic method, and the relay carries each row to
where its `kind` says, at once or from the sweep, and marks it done. An
entity change becomes a `ChangeEvent` in `activity` and an `ENTITY_CHANGED`
publish; a `work.<kind>` row becomes a work item in `queue` and a
`WORK_AVAILABLE` wake-up. The relay is idempotent on the row's key. This
is the transactional outbox
([`relay.py`](scaffold/acme_root/om/src/acme/om/outbox/impl/relay.py)):

``` mermaid
flowchart LR
    Mgr[Manager write] -->|one transaction| Core[(core: row + outbox rows)]
    Core --> Relay[Outbox relay: now, or the sweep]
    Relay -->|append, seq| Act[(activity: ChangeEvent)]
    Relay -->|publish| Bus[[Topic bus]]
    Relay -->|enqueue| Q[(queue: work item)]
    Bus --> Sock[Sockets on every replica]
    Q --> Wrk[Worker claims]
    Sock -.->|reconnect: after_seq| Act
```

An entity change is done when its change event is appended and the bus took the
publish, so a dropped push is relayed again. A work row is done once its
item is queued: the wake-up is a hint, and workers also poll. Relaying
from the sweep alone, every second or two, is the cheaper first step;
relaying at once buys a push in milliseconds for three round trips.

Analytics across tenants reads a mirror, never a role the application
writes. Every database is backed up and its restore rehearsed, and a
role restored behind its siblings is reconciled from the outbox, whose
done rows outlive the backup window. Purge, after retention, is the one
hard delete, save one. A person who deletes their account is either
soft-deleted and purged after its retention, which leaves a grace
period to restore it, or gone at once: one atomic write deletes their
identity and every user, membership, and credential it holds, outside
the sweep, so the fields they asked to lose wait out no retention. What
they made in a team org stays the org's, under their id. Payloads and
change events, audit entries among them, carry ids, never a personal value, so
an erasure has nothing to redact in them.

<!-- agents-only
When `activity` or `queue` comes back to an earlier point than `core`,
the restore runbook's last step clears `done_at` on every outbox row
created after the restored role's point, and the sweep relays them
again, harmlessly, since the relay is idempotent. When `core` comes back
earlier, nothing is replayed: a work item whose record is gone fails as
not found (STO-31).
-->

> **Principle:** Every table has one role. The role is its schema, its
> pool, and its migration chain. Nothing crosses a role.

### The Second Fence

> **Principle:** Every table declares its tenancy scope, and the
> database carries the policy that scope implies. The predicate in the
> query is still the fence the business layer relies on. The policy is
> what catches the predicate that went missing.

A table's **tenancy scope** says whose rows it holds, declared once per
table beside the role map
([`scopes.py`](scaffold/acme_root/om/src/acme/om/storage/scopes.py)):
`system` (no policy), `org`, `identity`, or `both`, which narrows the
`org` policy by a person column, or by an identity column, when the
transaction names one. The map names the column each policy rests on.
The funnel sets the call's scope as transaction-local settings, so a
pooled connection hands nothing on
([`pg_base.py`](scaffold/acme_root/om/src/acme/om/storage/impl/pg_base.py)),
and each table carries the policy on them, forced on its owner too
([`the_core_role.up.sql`](scaffold/acme_root/om/migrations/sql/core/202610142241_the_core_role.up.sql)):

``` sql
SELECT set_config('app.org_id', :org_id, true);

ALTER TABLE core.orgs ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.orgs FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_fence ON core.orgs
    USING (
        org_id = NULLIF(current_setting('app.org_id', true), '')::uuid
        OR (
            current_setting('app.org_id', true) = '00000000-0000-0000-0000-000000000000'
            AND current_user = 'acme_system'
        )
    )
    WITH CHECK (...);  -- the same
```

A transaction that names no tenant fails closed. The system scope,
`EMPTY_UUID`, is the one bypass, spelled out so it can be found, and
only the system login passes it.

Three logins reach the database, none a superuser and none with
`BYPASSRLS`. The migration login owns the schema and runs only in the
deploy's migration task. The runtime login serves requests, owns
nothing, and holds only `SELECT`, `INSERT`, `UPDATE`, and `DELETE`, so
nothing it runs can drop a policy. The system login runs the listed
system-scope methods. Tests assert each fact on a live connection, and
read `pg_class` and `pg_policies` to hold the policies to the scope map.

<!-- agents-only
Each method that takes no tenant is declared `tenantless` beside it,
on its interface, and no other takes none
([`context.py`](scaffold/acme_root/om/src/acme/om/context.py)).
Among them:

- the sweeps' claims and purges across tenants, such as `claim_next`,
  `purge_items`, `purge_done`, and `purge_records`;
- the five lookups before an identity is known:
  `read_identity_by_email_digest`, `read_identity_by_issuer_subject`,
  `read_api_key_by_digest`, `read_auth_session_by_digest`, and
  `redeem_socket_ticket`;
- the reads and writes of the global tables, the operator's size read
  among them.

The operator plane's idempotency records take `org_id` like any other,
keyed under `EMPTY_UUID` with the operator's identity id as the user. A
new cross-tenant sweep joins the list by name. A table whose
system-scope statement plans badly may carry one policy per login, kept
only where a measurement in its migration shows it (STO-28).
-->

### Migrations

`core`

Migrations live with the OM, which owns the schema timeline: a pair of
hand-written SQL files per change, `YYYYMMDDHHMM_<slug>.up.sql` and
`.down.sql`, under their role, with a thin wrapper Alembic runs
([`om/migrations/`](scaffold/acme_root/om/migrations/)). Each role has
one chain, and the minute stamp is the revision id. The chain is
ordered by each revision's parent, its `down_revision`, never by its
stamp: a stamp names a migration and orders nothing. So a chain has one
head and holds every parent it names. An applied file is never edited.

A copy of the scaffold keeps the chain its databases applied: a
scaffold migration a move brings stays out, and the copy writes its own
migration for that change. A tree whose own scaffold builds on this one
applies no database. It takes each scaffold migration under its name,
and a move re-points only its first own migration's parent, onto the
new head. No migration is renamed to sort above another, so every tree
built on it holds the same files under the same names.

A chain may be folded: one revision holds the head's schema under the
head's revision id, so a reader finds the schema in one file and a
database at the head has nothing to apply. A fold needs every database
that exists at that head, and a schema dump of the chain equal to the
fold's. A tree built on a base, a copy of the scaffold or a tree whose
own scaffold builds on it, folds only the revisions it owns: those the
render of its base does not hold. Its fold's parent is the last
rendered revision its chain holds, and every rendered file stays as the
render gave it, so the next move of its base merges with no conflict
there.

A migration is compatible with the release before it, because a rollout
runs both ([Deployment](#deployment)): add and backfill, switch the
code, drop in a later release. The release before a drop no longer maps
the column at all, since the ORM writes every mapped column. CI holds
it: on a pull request that changes a migration, the release before runs
its own integration suite on the branch's schema
([`scripts/release_before.sh`](scaffold/acme_root/scripts/release_before.sh)).

A backfill runs under the fence, which binds the owner, so a data
migration lifts `FORCE` for its own statements and restores it in the
same transaction. It counts the rows it means to touch and fails on a
difference, and a test with two tenants' rows catches a missing lift.
`make migrate-check` holds the ORM to a migrated database.

## Infrastructure

Managers need more than rows. A cache skips an expensive read, a bucket
parks a blob, a topic wakes other processes, a secret store resolves a
credential, and a flag turns a path off without a deploy. These are
capabilities, not a layer: a manager takes one the way it takes a
storage, in its constructor.

### Infrastructure Principles

`core`

- Every capability is an interface with swappable impls, and a caller
  does not know which it holds.
- The OM imports infra interfaces. Infra imports nothing from the OM.
- Tenancy is a keying concern. Cache, buckets, secrets, flags, and the
  outage signal take `org_id` first, and topic payloads carry it.
- Cross-tenant reference data uses `EMPTY_UUID` as its `org_id`, which
  infra knows by value, without importing the OM.
- A handle arrives through a constructor, wired by the app container at
  boot, never through a global or a context.
- Observability is used through its vendor API. Anything else a vendor
  provides sits behind an interface with a twin.
- Every impl can `describe()` itself, and the container logs its
  choices once at start.

### InfraInterface Root

One root, under `acme.infra`, has a getter per capability, such as
`get_cache(scope)`, and `start()` and `close()` for the capabilities
that hold connections
([`root.py`](scaffold/acme_root/infra/src/acme/infra/root.py)). The app
container picks each impl from settings, so environments differ without
a manager changing.

### Cache

A cache is scoped by a `CacheScope` so consumers do not collide, and a
manager receives its `CacheInterface` already scoped
([`cache/`](scaffold/acme_root/infra/src/acme/infra/cache/)). Every call
takes `org_id`. `increment` is the one atomic primitive, for rate limits
and generations.

A cached read sits below authorization: the manager caches the tenant's
data and applies the caller's visibility on every call. A read cache is
a projection with a generation
([`ReadCache`](scaffold/acme_root/infra/src/acme/infra/cache/read.py)).
Its key carries the tenant's generation. A write bumps that generation
once its transaction commits, never before, so no read caches the old
value under the new number. Older keys expire, with the TTL as a
backstop and the bound on staleness. A cache fails open, an unreachable
backend is a miss, and nothing that must be correct lives only in a
cache. Caching is a manager's decision, never a storage impl's.

A degraded answer is declared where it is chosen. There are three: this
cache, the rate limit ([The Gateway](#the-gateway)), and the channel
that degrades to polling ([Push-First Apps](#push-first-apps)). A fourth
is named the same way or it does not exist.

### Buckets

Buckets hold large blobs, with an S3-like shape: put, get, exists, a
bounded list in key order that pages after the last key, delete, a
multipart upload, and presigns
([`buckets/`](scaffold/acme_root/infra/src/acme/infra/buckets/)). Every
call takes `org_id`, which prefixes the key.

Every blob that crosses between a client and a bucket goes by a
short-lived presigned URL, whatever its size. No route takes or serves a
blob's bytes, so no service holds a transfer, and one path serves every
size. A download is a presigned GET. A service's own write, such as a
worker's export, is a put.

Every upload is multipart, so every upload resumes. The service starts
the upload for a declared size and type, and signs each part for its own
number and length. The client sends the parts straight to the store,
which refuses a part longer than its URL names. A client cut off asks
again: the service lists the parts the store holds and signs only the
missing ones, under the same upload id. The complete is refused unless
the parts sum to the declared size, and then nothing lands. A bucket
that takes uploads aborts one left incomplete within days, so no part is
kept forever.

<!-- agents-only
No presign returns `None`: every backend signs, the local one included.
A part's URL is SigV4, with `Content-Length` among its signed headers;
the older signature signs no length. `part_sizes` plans the parts from
the size alone, so the signer, the client, and the complete agree, and
an issue signs a bounded window of the missing parts. The local impl
signs with a key of its own and answers its URLs with its own store app,
which a test mounts as the store's host and no service route serves. It
refuses a key that is absolute or climbs out of its root with `..`.
-->

### Topics

Topics carry wake-ups and live updates. Names are an enum, each payload
type is fixed by a map, and every payload extends `TopicPayload`, with a
producer-set `idempotency_key`, `produced_at`, `org_id`, and a
`truncated` flag
([`topics/`](scaffold/acme_root/infra/src/acme/infra/topics/)). That key
is the observable id through the whole pipeline, and the producer and
every consumer log it.

A topic is best effort, at most once, and that is what makes it cheap:
`LISTEN/NOTIFY`, a pub/sub channel, or an in-process dispatcher all
satisfy it. So durable work and any effect a handler must bring about
ride an outbox row or a work item, and a topic carries the hint. A
missed publish costs polling latency, never lost work. `publish()`
answers whether the bus took it, and no broker id.

### Queues

A queue takes work from outside producers that cannot be told to wait:
inbound webhooks, partner deliveries, bulk uploads
([`queues/`](scaffold/acme_root/infra/src/acme/infra/queues/)). Internal
work is [The Work Queue](#the-work-queue), not a queue. An inbound
webhook is authenticated by the provider's signature over its body and a
timestamp, never by its URL, and the route keys it with a UUID v5 over
the provider and its delivery id, so a retried delivery carries the same
key. A queue is at-least-once with no deduplication knob, and dead
letters are visible: an audit entry names each, and a metric counts it.

<!-- agents-only
Queue names are a `Queues` enum. `send()` returns `None`, as `publish()`
returns no broker id: the observable id is the key the body carries. A
received message's `receipt` is the handle of one delivery, which
`delete` and `change_visibility` take, and never an id. `depth()`
reports the visible, the in-flight, and the dead-lettered counts.
-->

### Secrets

A secret store holds values, and the object model holds only references.
A secret belongs to a tenant: every call takes `org_id`, under the
tenant's own prefix
([`secrets/`](scaffold/acme_root/infra/src/acme/infra/secrets/)). A
carrier integration carries `credential_ref`, the secret's name, which
its manager sets and lists in `MANAGER_OWNED_FIELDS`, so no caller
writes it. The value is resolved for one operation and never enters an
entity, a log, an audit payload, an error, or a subprocess's
environment. The process's own credentials, injected at start, are
another kind. Each reaches only the processes whose work uses it
([`environment/`](scaffold/acme_root/deployment/terraform/modules/environment/)),
so what a broken process can do is what it holds. One whose reach is
far wider than its callers' use may live in a
[custodian](#custodian-services).

### Feature Flags

A feature flag is a release toggle or a kill switch: it turns a path
off without a deploy, for everyone, for an org, or for a person in it.
What a tenant may do is not a flag but a modelled entity
([Configuration](#configuration)). Every flag is declared in code, in
the `Flag` enum, with its default and a mark that says whether a client
may read it
([`flags/`](scaffold/acme_root/infra/src/acme/infra/flags/)).

One call, `evaluate(org_id, user_id)`, answers a `FlagSet`: every
declared flag's value for one audience, the org and, when given, the
person inside it. A rule on the person wins over a rule on the org,
that over the provider's default, and that over the code's. A flag the
provider does not know, or a provider that fails, reads its default.
A server check reads one value, and the operation it gates is refused
on the server, whatever a client shows. A client reads a snapshot of
the flags marked for it, from the API, never from the provider
([Flags in the Client](#flags-in-the-client)).

The deployed impl evaluates in the process through OpenFeature, the
vendor-neutral flag API, over the provider of the vendor the settings
name. Its targeting key is the org, so a rollout is sticky per org,
and `user_id` is an attribute a rule targets. Nothing outside the flags
package imports OpenFeature or a vendor's SDK. The flag provider is
chosen apart from the identity provider: no flag impl imports the
identity integration or tenancy.

<!-- agents-only
A manager takes `FlagsInterface`, from `InfraInterface.get_flags()`, in
its constructor. `ACME_FLAGS_BACKEND` is `memory` (a rules file, local
only), `launchdarkly` (refused at boot without its key), or `none`
(every flag reads its default, and the boot line says so); a deployed
environment refuses `memory`. `FlagSet.for_clients()` holds the flags a
client may read, and `GET /v1/flags` serves them with an `ETag`, `304`
to a matching `If-None-Match`. A gated operation raises a typed error,
`FeatureOff`.
-->

### Idempotency

Every topic payload, queued message, and work item carries a
producer-set `idempotency_key` by construction, so every handler has
something to dedupe on ([Idempotency on the Consumer
Side](#idempotency-on-the-consumer-side)).

## The Network Layer

### How It Starts and Where It Goes

A system starts as one API process: behind one gateway, a router module
and a wire-types module per namespace, and the realtime channel, beside
a few workers. The boundary that matters at first is between
interactive traffic and background work, and one process is the
cheapest to deploy and debug. A namespace is a module boundary from day
one, so growth is mechanical: splitting one out moves its router and
types into another container, and no manager changes.

### Web Services as Scalability Units

`optional`

When a namespace's load differs from the rest, it gets its own service:
`catalog` gets `catalog-api`, at first the same image mounting only its
routers, and an image of its own only once its code diverges. A split
lets each service scale and be exposed on its own. It splits processes,
not data: every service runs the same OM on the same roles, so the data
tier splits by role, never by service. A service still calls other
namespaces through their in-process service impls, and a wire hop
between processes that share the OM is a recorded decision.

### Domain Services vs App-Specific Services

A **domain service** wraps one namespace for any caller: `orders-api`.
An **app-specific service** serves one client app, `portal-web-svc`,
composing domain services into the shape that app needs. It is thin, an
app talks only to its own, and in one process it is a router module and
its service impl.

### Custodian Services

`optional`

A **custodian** is a service split off for authority, not load. It
holds one outside credential whose reach is far wider than its callers'
use, such as a payment provider's key that acts for every tenant. It
exposes only the operations its callers use, through the typed client
they already call. A process broken into then holds those operations,
never the key.

It has no gateway route, takes calls only under the
[internal credential](#intra-service-communication), and acts for the
tenant that credential names. It holds no other outside credential
beyond what [every process boots with](#the-app-container), such as its
database login. Through that login it reads the tenant's account at the
provider, under the tenant the internal credential names, never from an
argument. It owns no namespace, signs no one in, and forwards no request
as it came: it builds each call itself, for an operation it exposes.

It is earned in order. First, narrow the credential at its issuer: a
scoped, short-lived, or per-tenant token. Then place it
([Secrets](#secrets)). A custodian comes only when neither is enough,
and a process that would hold the credential answers the internet or
reads untrusted content, such as a tenant's upload.

It costs a hop, a deploy unit, and a failure its callers handle as the
provider's outage. A call on a hot path pays the most. So a custodian is
a recorded decision. It is no proxy for every outside call, and no
second authority.

### At a Glance

The target shape, served from
[`services/api/`](scaffold/acme_root/services/api/) until a split:

``` mermaid
flowchart TD
    User[Product users] --> App[Apps: portal, CLI, operator console]
    API[External API users] --> GW
    App --> GW[Gateway: auth and the context]
    GW --> AppSvc[App-specific services]
    GW --> DomSvc
    AppSvc -->|composes| DomSvc
    subgraph Container [Service container]
      DomSvc[Domain services] --> Core[OM and storage library]
    end
```

### Stateless vs Stateful Services

`core`

A service scales out only while it is ephemeral: a process's memory
must rebuild from durable sources. Domain services are always
stateless. An app-specific service that holds a WebSocket is lightly
stateful, narrowly: the connection, the `TenantContext` its ticket produced,
the subscriptions, and a bounded send buffer.

> **Principle:** Domain services are always stateless. App-specific
> services hold only the open socket, the context that opened it, its
> subscriptions, and a bounded buffer. Never session data, never
> accumulated business state.

### Service Interfaces and Impls

Each service declares its operations on a `*ServiceInterface`, and a
`ServicesInterface` root holds a getter per service
([`services/`](scaffold/acme_root/services/api/src/acme/services/api/services/)).
A router declares the route and the dependencies that mint the context
and the idempotency key, then calls one service operation. The service
impl translates: arguments in, one manager call, a view out. Routers
call through the interface from day one, so a split is a wiring change,
and a decision a router starts making moves into a manager.

### The Gateway

`core`

The gateway is the only layer that talks to the public internet. It
mints the request stage, runs the transitions that authenticate it, and
routes. No service builds a context from a raw header. In one process it
is a package inside the API
([`gateway/`](scaffold/acme_root/services/api/src/acme/services/api/gateway/)),
and at the second service it becomes a distribution every service
imports. It owns the edge concerns, each done once.

**Credentials.** Each credential kind has its own prefix, which decides
who accepts it. A person signs in with a credential that names no
tenant, then exchanges it for an auth session in one tenant. An agent presents a
membership-scoped, expiring API key. A socket opens with a single-use
ticket, never a long-lived credential in a URL. A request id is
accepted only as a UUID, or minted.

**Error envelope.** One handler turns `OmException` and
`InfraException` into `{"error": {"code", "message", "request_id"}}`,
and a catch-all makes anything else a 500 of that shape.

**Rate limits.** A per-route dependency counts in the shared cache,
keyed on the credential, so every replica spends one budget. A refusal
is `429` with `Retry-After`. The limits fail open: fairness, not a
security boundary.

**Admission.** A process bounds the requests it has in flight, one
budget for reads, one for writes, and one for a holder's calls, and
refuses past any at once. That is self-defense, and it fails closed.

**A holder's calls.** A holder keeps what it holds only while its calls
get through: a lease's renewal and its release, a heartbeat, a work
item's result, a report on the work. So a system marks each such route
a holder's call, and it is counted apart from every other write: in a
lane of its own at admission, in a budget of its own per credential,
sized to the cadence a lease asks for, and in a reserve of its own at
the database pool. A write budget the holder's own writes have spent
does not refuse a renewal at the rate limit, and a full write lane does
not refuse it at admission. The lane and the budget each keep a bound,
so a client that renews too often is still refused.

The reserve is a few connections beside each pool that only a holder's
call takes, sized in settings beside the pool. The call takes a
connection of the pool when one is free and the reserve only when none
is. So a slow database that fills the pool with writes still serves the
renewal that keeps a lease, and the writes never reach the reserve. The
mark reaches every statement of the call, its authentication included,
as a context variable that admission sets and only the storage funnel
reads
([`reserve.py`](scaffold/acme_root/om/src/acme/om/storage/reserve.py)).
It chooses connections and decides nothing the call returns.

**Edge idempotency.** A creating `POST` accepts an `Idempotency-Key`,
and an `IdempotencyRecord`, the marker, owns the retry
([`record.py`](scaffold/acme_root/om/src/acme/om/idempotency/types/record.py)).
`begin` writes it pending, per tenant and principal, with the request's
digest, the id the create will use, and an `attempt_id`; `finish` stores
the outcome, which a retry replays, saying so in a header. Another
digest under the key is refused. A `4xx` is stored, while a `5xx` or a
`429` releases the marker, and the retry reruns on the same id. A stale
attempt's lease lets a retry take over, and `finish` conditions on the
`attempt_id`.

**Health.** `/healthz` answers liveness with no I/O. `/readyz` checks
storage under a deadline shorter than its poller's. `/metrics` is for
the collector.

**Versioning.** The prefix, `/v1`, is applied once, where routers are
mounted.

The operator plane has its own gate, for the routes under `/v1/admin/*`
that the same process serves. It admits an operator token alone, never
a sign-in, an auth session, or an API key; then `admit_operator` checks
the allowlist. An operator token names one identity and one permission
its entry grants (`write` implies `read`). It expires within the hour,
and it is stored as its digest, found by `read_auth_session_by_digest`.
A person's comes from the operators' own sign-in, and the grant job
mints the provisioner's and the smoke identity's.

The operator plane reads across tenants, so its people sign in apart:
through an identity-provider project that holds operators alone, beside
the customers' project, with one of the provider's environments per
deployed environment. No setting of the customers' project reaches
operator access. The operators' project requires a second factor at
every sign-in, and enrolls it at the first, so the factor is asked of
operators alone. Its sessions end within the hour an operator token
lasts. The email code is its one method, and OAuth is off
there. Single sign-on is off too: the provider's environment-wide
requirement of a second factor skips a person who signs in through it,
and the operator plane must not. Sign-up is off, since the grant job
creates every user there.

A person signs in through the operators' project's device sign-in. The
poll that finds it confirmed answers the operator token, with no step of
the app's own between. The token carries the permission asked for, never
wider than the allowlist entry. The plane refuses every sign-in, auth
session, and code of the customers' project.

The device sign-in finds the operator by the issuer and the subject the
operators' project answers, never by an email, so a customer's account
never becomes an operator by sharing an address. The grant job creates
the user in that project, and links it to the identity in the commit
that writes the allowlist entry. The project's events arrive at a
webhook route of its own, checked with its own signing secret. They end
tokens: a revoked session ends the token it minted, and a deleted user
every token of the identity. No event of the customers' project ends an
operator token. The project's API key reaches only the processes whose
calls use it, the grant job among them.

<!-- agents-only
A person's token records the provider session that minted it, which is
how a revoked session's event finds it.
-->

### Auth: the Gateway Verifies, the Tenancy Domain Owns

The gateway verifies and owns nothing. The tenancy namespace owns the
identity model, from organizations to auth sessions, and issues the tokens
([`tenancy/`](scaffold/acme_root/om/src/acme/om/tenancy/)). Sign-up,
invitations, and roles are business logic in the OM.

Every path that adds a member to an org lands the same rows through one
create, `add_member_to`: an accepted invitation, a single sign-on, the
operator plane, and the seeding. Where a system bounds who may join an
org, as a cap on its members does, the create takes the org's gate: a
member's admission. The gate is asked once the person is known to be
new to the org, so a repeated add never asks it and never counts a
member twice. Its refusal comes before anything is written. The outbox
rows it answers ride the add's commit, so what it counts moves only
with a member who landed.

An org's name is its owner's to change. An owner or an admin renames
the org, under the rule that holds a new org's name. The rename is
announced like any other change, so every client that shows the org
reads its new name with no sign-out. The org's id and its slug stay. A
deletion confirms against the name as it stands.

The system keeps no password. A person signs in through the identity
provider, an integration: by an email code, an OAuth provider such as
Google, Microsoft, Apple, or GitHub, or the org's single sign-on. The
tenancy manager exchanges the provider's code for an issuer, a subject,
and a verified address. It finds the identity by the first two, else by
the address, else creates it with its personal org, and produces the
`IdentityContext`. A first sign-in is the sign-up, and an unverified
address is refused. The operators' sign-in is the one exception: it
finds an operator by the first two alone, and creates nothing
([The Gateway](#the-gateway)). Recovery is the provider's email code,
so an operator resets nothing.

A person finds their invitations without the email. At the identity
stage, before any tenant, the tenancy manager answers two calls of the
person's own. `get_identity_invitations` lists the open invitations sent
to the address their sign-in proved, in any org, each with its org's
name, its role, and who invited them. `accept_invitation` accepts one,
and the membership lands as a sign-in through the link lands it: through
`add_member_to`, past the org's gate. The sign-in keeps the address it
proved on the credential it issues, and each session exchanged from it
carries it. Both calls read it there, never from the caller and never
from the identity, which keeps the address it was made with. So an
invitation sent to another address is neither listed nor found, and a
person who changed their address at the provider reads the invitations
of the new one alone. A credential that proved no address, as the local
mint's, reads none and accepts none. Accepting an invitation again
answers the same place and adds nothing. An accept writes only while
the invitation is still pending, so one that overlaps a revoke lands no
membership.

Every stack signs in through the provider, a local one through the
provider's development environment, and no route of the system signs a
person in by an address alone. The provider's twin is its one
stand-in. On a `local` or `test` stack that runs it as the provider, the
twin's own page answers a sign-in the system started: it takes an address and
issues the provider's code, which the sign-in exchanges as it does the
provider's ([Twins for External Services](#twins-for-external-services)). A
machine on a local stack with no browser or mailbox, such as
the traffic generator, takes a sign-in token from a local mint: a
command on the local database, refused outside `local` and `test`.
Nothing stored can be presented as a credential: a key, an auth
session, or a ticket is a digest, shown once in the `Issued...View`
that minted it.

### Intra-Service Communication

Services run in one private network, and only the gateway has a public
address. Calls between tasks use TLS wherever the runtime offers it. A
service-to-service call carries a short-lived internal credential,
minted by the caller, naming the principal, the tenant, the request, and
its audience. The callee rebuilds `TenantContext` from it and trusts no bare
header.

One key is one trust domain: any process holding it can speak for
anyone. That is a decision, made for a system whose processes are all
its own and ship together. A process trusted less gets a key of its
own, which attributes, and a declaration of what it may assert, which
contains. Outbound TLS trusts the operating system's store.

<!-- agents-only
The trust store is injected by a small entry module before the process
is imported, never as an import side effect: injecting it replaces
`ssl.SSLContext`, and a library that bound the old class first
(urllib3, and the cloud SDK through it) recurses until the process
dies. Twins open no cloud client, so a test per process replays the
start in a fresh interpreter and opens a cloud client's TLS context
([`trust.py`](scaffold/acme_root/infra/src/acme/infra/trust.py)).
-->

### Public Types

`core`

What a service exposes is a curated projection of the OM, and the OM
never changes to match it. Wire types are hand-written, one module per
namespace, on two bases: `View`, frozen, and `RequestBody`, which
forbids unknown fields
([`types/`](scaffold/acme_root/services/api/src/acme/services/api/types/)).
`...View` is returned, `...Request` accepted, and `Issued...View` is the
one response with a fresh secret. A request carries no id and no
timestamps; the server assigns them. A list is bounded by a
server-clamped `limit`, or paged by `next_cursor` or, for a stream,
`after_seq`, and never by an offset.

Each namespace owns its OpenAPI document: its routes, tagged with its
name, and the wire types its module defines. What every namespace
shares, the bases and the error envelope, is a document of its own,
`common`. A document names another namespace's type by a file `$ref`,
so each type is defined once. Inside a document a name does not repeat
its namespace, since the file is the namespace. A namespace's operator
routes live in its own router too, so no router and no document gathers
several namespaces, and a change to one namespace rewrites its own files
([`clients/openapi/`](scaffold/acme_root/clients/openapi/)).

Inside `/v1` a view only gains fields and a request only gains optional
ones; a removal is a new prefix. A reader ignores a field it does not
know, so a topic payload or an envelope only gains optional, defaulted
fields. A stored payload and a new request field are staged across a
rollout ([Deployment](#deployment)): the service accepts a field one
release before an app sends it.

### From OM to Wire

`Warehouse` lives in the OM, `WarehouseView` decides the wire, the
service impl translates, and the router binds the route. The app emits
each namespace's OpenAPI document, and they are committed. CI fails on
a change or a new file, so an API change shows in the documents every
client builds against.

### Clients Live in One Place

> **Principle:** One client per language per service. Every consumer
> imports it. Nobody builds their own.

The clients live under `clients/`, one folder per language, and both
follow the namespaces. The TypeScript client generates its types from
each namespace's document into a file of its own, re-exports them
through a facade of one module per namespace, and sends through one
transport client
([`clients/typescript/`](scaffold/acme_root/clients/typescript/)).
Every browser app imports it, and names a type by its owner:
`tenancy.MeView`. A Python consumer imports one typed client, whose
types and calls are one module per namespace
([`clients/python/`](scaffold/acme_root/clients/python/)). Every
outbound call carries a timeout from settings, a request a deadline, and
a work handler its lease. Nothing runs unbounded.

### Direction of Calls

`core`

Calls flow downward. A **domain service impl** calls other domain
services and its own managers, never an app-specific service. An
**app-specific service impl** calls domain services, never a sibling. A
**manager** calls managers and storages; `services.*` exists only in the
network layer. A **storage impl** calls other storages.

So orchestration across services lives in the service impl, which
composes and never decides. Placing an order reserves stock through
`InventoryServiceInterface`, then hands the reservation to the order
manager as a plain argument. The id the gateway minted travels into the
reservation as its key, so a retry finds what it made, and the key is in
the service interface's signature before any split, not after.

A retry that arrives is owned at the edge. A retry we send is
classified, only a failure that can differ, bounded, with a growing,
jittered delay, and retries never stack. A chain that must survive a
crash is a durable record advanced by a worker, with the irreversible
step last and compensation for each before it: a saga.

> **Principle:** Calls flow downward: services to services and
> managers; managers to managers and storage; storage to storage.
> Nothing reaches up.

### Idempotency on the Consumer Side

`core`

> **Principle:** Every queue is at-least-once. Every handler must be
> idempotent, keyed on a producer-generated idempotency key.

A client retries after a disconnect, a handler crashes between its work
and its mark, an operator replays a backlog. So every message carries a
key its producer set, a `uuid_v7` or a UUID v5 over an outside
delivery, and every handler dedupes on it before working, through a
unique index or an upsert. The key lives on the row the effect produces,
or marker and effect are one atomic write. A marker marked done before
its effect turns a crash into lost work.

### Realtime at the Edge

`core`

Pushes travel on the topic bus. Every process that holds sockets
subscribes, a producer publishes once, and each socket filters by tenant
and stream, so no process needs to know which replica holds whom
([`realtime/`](scaffold/acme_root/services/api/src/acme/services/api/realtime/)).

Every push is also a record: a `ChangeEvent` in `activity`, with `org_id`,
`seq`, `kind`, `target_id`, `actor_id`, the request, and the app, and a
payload of ids
([`change_event.py`](scaffold/acme_root/om/src/acme/om/change_events/types/change_event.py)).
One atomic method appends it and takes `seq` from a cursor row per
tenant, so the sequence is gapless and a client reads a gap as a loss.
`seq` orders change events, not writes. An audit entry is a change
event with an audit kind, so one stream records both.

The stream is a stream of hints: a frame names the change, and its
`version` when the entity has one, and nothing else of it, so a client
reads the entity through the authorized read. By default there is one
stream per tenant, travelling whole. A socket opens with no
subscription: the client subscribes to the topics it reads with a
`subscribe` frame, as the portal does on every open, and the socket
confirms each. A product where a record's existence is itself restricted
keeps a stream per visibility scope, which a client subscribes to by
name.

Replay from storage is the durability. A socket's send buffer is
bounded, and a burst drops the oldest hint, never a control frame: the
hello frame, a pong, a subscription confirmed or ended, an error. The
hello frame and every pong carry the tenant's head `seq`, so a quiet
socket cannot hide a loss, and a reconnect asks for everything after
the last contiguous `seq`. A socket takes only subscribe, unsubscribe,
and ping; commands go over REST.

Replay reaches back as far as the stream is kept. The stream's
retention is a setting of the worker that trims it, longer than the
backups and the outbox keep theirs, so a restore never needs a trimmed
change event. The trim deletes the oldest run of change events past the
retention and, in the same transaction, moves the tenant's floor to the last
`seq` it deleted. The stream is gapless above the floor. A read below
the floor is `410 stream_truncated`, naming the floor and the head.
Asking again never succeeds, so the client reads afresh what it shows
and goes on from the head.

<!-- agents-only
- A dropped stream frame is logged. The control lane has a small bound
  of its own, and its overflow is logged as such, since it means the
  socket produces state faster than it can be written.
- A change that ends a socket's evidence rides the stream like any
  other: `tenancy.auth_session.revoked` and `tenancy.api_key.deleted` name the
  credential, `tenancy.user.deleted` the user,
  `tenancy.membership.updated` the membership, and `tenancy.org.deleted`
  the org, and each closes every socket it names
  ([`realtime.py`](scaffold/acme_root/services/api/src/acme/services/api/services/impl/realtime.py)).
-->

### Wait-for-Response vs Fire-and-Forget

Waiting is the client's choice, per operation, and the server answers
the same way. A short CLI command waits. Long work answers `202` with an
id at once: the CLI may follow it to an exit code, and the portal
returns to its loop and trusts a push.

### Long-Running Orchestrations

Work that takes minutes or hours is a durable record, with a status and
a cursor, advanced by stateless workers. A worker claims it, does a
step, writes the cursor, and hands off; if it dies, another picks up
where the row says
([`orchestrations/`](scaffold/acme_root/om/src/acme/om/orchestrations/)).
A record succeeds, fails, or **parks**: stops with a reason and, where
known, a time to resume, keeping everything achieved. The event that
clears the reason, the time its park named, a sweep, or a person wakes
it.

A wake is not a parked record's only way out. A person **cancels** a
running or a parked record, and it settles `cancelled`, keeping
everything achieved. A cancel is not a failure, since only a bound
fails, and no wake revives it. Its write names the version it read, so
a step already under way lands nothing after it. Whoever may resume a
record may cancel it. A kind a person starts says what a second start
does while one is open: it answers the open record, it is refused, or
it starts another beside it.

So a record is never in a state it cannot name, and every state short
of its end has a way out: a running record steps, parks, fails, or is
cancelled, and a parked one is woken or cancelled. A step a dead worker
may have done runs again and does once, since its handler is
[idempotent](#idempotency-on-the-consumer-side) on its key and what it
makes takes an id derived from the record and the row. A creating
request is marked begun before it runs ([The Gateway](#the-gateway)),
so a retry finds it in progress, never missing, and reruns it on the
same id once the attempt's lease has passed.

> **Principle:** A guard parks, a bound fails, a person cancels. A
> safety check leaves the work resumable; only a real limit, or a
> person who may resume it, terminates it.

## Worker Roles

Some work runs on its own schedule, and some drains a queue with nobody
waiting. A worker role is a process that claims a unit of work, does
it, writes the result, and notifies whoever should know. Workers sit
next to web services, never inside them.

### Workers, Not Web-Service Side Jobs

`core`

> **Principle:** Web services do not spawn background jobs or schedule
> recurring tasks. Every such need is an explicit worker role.

A service that fires off a job is no longer stateless: the job outlives
the request, and only the process remembers it. A worker role has its
own container and deployment, so its work is observable, restartable,
and scaled on its own. A subscriber that only forwards to its own
process's sockets is part of the network tier; anything that writes,
retries, or outlives a connection is a worker.

### The Work Queue

`core`

Durable work is a row in the `queue` role
([`work_item.py`](scaffold/acme_root/om/src/acme/om/work/types/work_item.py)):

``` python
class WorkItem(Identifiable, Trackable):
    kind: KindName             # a kind the registry holds, in capitals
    target_id: UUID            # the record it advances
    idempotency_key: UUID      # unique per tenant
    request_id: UUID           # the request that caused it
    traceparent: str | None = None
    payload: FrozenMapping = Field(default_factory=dict, validate_default=True)
    lane: str = "default"
    status: WorkStatus = WorkStatus.QUEUED
    available_at: datetime     # not before
    claimed_by: str | None = None       # for an operator; never a fence
    claim_token: UUID | None = None     # the fence
    lease_expires_at: datetime | None = None
    attempts: int = 0
    max_attempts: int = 3
    last_error: str | None = None
```

Enqueue is a create that never resets a claim: a key already held
reports `KEY_EXISTS`, and the enqueue reads that row back by its key. An
enqueue that won publishes `WORK_AVAILABLE`, a wake-up, and workers also
poll, so a dropped wake costs one interval. Work that follows a core
write rides the write's `work.<kind>` outbox row, enqueued by the relay
under the row's id.

The claim takes the oldest available row in a lane, skips rows others
locked, and stamps a claim token and a lease in one statement.
Completion marks it done, requeues it with a growing delay, or fails it
as a dead letter when attempts run out.

A lane that tenants share can cap how many items one tenant holds
claimed on it, so one tenant cannot hold every worker. One tenant can
also have a cap of its own on a lane, which an operator sets through
the operator plane, with no deployment. It holds for that tenant in
place of the lane's cap, on a lane with a cap or without one. The claim
holds the caps in its one statement: it takes the oldest available item
whose tenant holds fewer items than its cap claimed under a live lease.
A tenant at its cap is passed over. Its items wait where they are,
unwritten, and spend no attempt, and the first claim after one of its
items ends takes the next. A tenant with neither cap is never passed
over. A tenant whose work still starves its neighbours gets a lane of
its own.

<!-- agents-only
- A worker passes its lane's cap to `claim` as `tenant_cap`, and None,
  the default, sets none. A tenant's own cap is a `TenantCap` row
  ([`tenant_cap.py`](scaffold/acme_root/om/src/acme/om/work/types/tenant_cap.py)),
  one per tenant and lane, in the `queue` role under the one policy
  every tenant table has: the transaction's tenant, or the system scope
  on the system login alone. The work operator manager sets and clears
  it with `OperatorPermission.WRITE`, and reads it with `READ`, at
  `/v1/admin/orgs/{org_id}/work/lanes/{lane}/cap`. No row leaves the
  claim as it was.
- The claim's statement leaves out the tenants that hold their cap on
  the lane (`rules.cap_for`, `rules.is_at_cap`), counted once per
  statement over the claim's index and joined to their own caps there.
  With a lane cap, a tenant's cap is its own or the lane's; with none,
  only a tenant with a cap of its own is counted. Two claims that commit
  at once can each miss the other, so a tenant can run past its cap by
  the claims of that moment, until one of its items ends.
-->

Each kind is registered once, with a spec: its name, the shape of its
payload, the permission that asks for it, and its lane
([`kinds.py`](scaffold/acme_root/om/src/acme/om/work/kinds.py)). The
work namespace declares its own kinds, and any other namespace declares
its own in a module beside its manager. The root that builds the
managers composes them into the one registry a process holds
([`root.py`](scaffold/acme_root/om/src/acme/om/root.py)), and the work
manager reads every kind through it. A name registered twice is
refused, so no namespace takes over another's kind. A row's kind is a
name the registry holds, never a closed set the wire repeats.

A kind can have a lane of its own too, such as a long-held kind kept
apart from short ones. Its spec names the lane, and the relay and a
worker of the kind's own both read it there, so the two never disagree.
A replica of a worker that serves many kinds takes the lane from its
deployment, spelled as the spec spells it. An outbox row carries no
lane, so the relay lands each item on its kind's lane: the default one,
unless its spec names another. A direct create carries the lane its
caller sets. A long-held item on a lane of its own counts against no
cap of the lane of short items. A kind's own lane is a field of its
spec, never an edit of the relay.

<!-- agents-only
- A spec is `WorkKindSpec(name, payload, permission, lane="default")`,
  its name held to `KIND_NAME`. The work namespace's own are
  `WORK_KINDS`; another namespace's are a tuple of specs in its
  `kinds.py`, named for it. `KINDS` in `root.py` is a `WorkKinds`
  built from `WORK_KINDS` and, below the marker line, each namespace's
  tuple.
- The worker keys its `handlers` by the kind's name and refuses at
  build a handler for a kind the registry does not hold. Its test holds
  one handler for each registered kind, and each kind's permission to
  its handler's calls.
-->

Every write after the enqueue is the system's, signed `EMPTY_UUID`.
`created_by` is the person who asked, so the claim rebuilds their
principal under the role reserved for services, and the run names the
item's request as its `caused_by_request_id`. When the enqueuer holds no
live membership, or is the system, the claim builds the tenant's
service context instead. The person authorized the work once, at
enqueue, so the permission that enqueues a kind covers every call its
handler makes. The tenant arrives beside each item, and an item whose
tenant is gone is failed.

### Shape of a Worker

A worker is a small loop
([`loop.py`](scaffold/acme_root/workers/maintenance/src/acme/workers/maintenance/loop.py)):
claim when a slot is free, do the work through managers and services,
write the result through a manager, whose outbox rows notify, and
complete the item. A handler implements `WorkHandlerInterface`, one impl
per kind, whose `handle(ctx, item)` takes the run's `TenantContext`, and it
is idempotent on the item's key.

A worker runs items up to a capacity, and two fences hold one completion
per item. Each item renews its lease on a timer, and a renewal refused
with `Conflict` cancels the task at once. Every write to the queue row
conditions on the claim token. Neither fence covers the record, which
lives in another role, so the handler is idempotent and a record whose
edits matter carries a `version`. A worker beats its liveness in memory
for `/healthz`, and publishes it as a key with a TTL under the system
scope and `WORKER_LIVENESS`, best effort: a publish that fails is logged
and counted and never pauses claiming.

### Shutdown

On a stop signal a worker stops claiming, cancels its tasks, and
releases their items; then the heartbeat stops, and then it goes
offline. It is alive until its work is back in the queue. A rollout
stops an old worker before it starts a new one.

### Maintenance Without a Scheduler

Housekeeping is a sweep every worker runs on its own timer: requeue
expired leases, resume parked records, open the next period of a record
kept per period, relay what a crash left, and purge what is past
retention. It is idempotent and serialized by the database, so it needs
no leader, lock, or scheduler. Resumes are staggered.

Most of it runs across tenants: one call in the system scope finds what
is due, whatever its tenant, a batch at a time. The requeue, the relay,
a purge past retention, and the end of a [leasable resource's
lease](#leases-on-a-leasable-resource) past its expiry run so. Such a
call that must act in the tenant of a row it found stays one call: it
takes that tenant's context from the pass ([Operations Without a
Principal](#operations-without-a-principal)). A duty that needs a
tenant's own context is a **chore**: a step per tenant, run under that
tenant's service context, such as opening the next period of a record
kept per period. One read across tenants names the tenants where a chore
is due, so a tenant with none due costs a pass nothing. Each pass has a
time budget. Past it, the pass takes no new tenant, but always takes
one, and a cursor carries the next pass on from the last tenant it ran.
So every tenant due is reached in turn, however many are due
([`loop.py`](scaffold/acme_root/workers/maintenance/src/acme/workers/maintenance/loop.py)).

### Leases on a Leasable Resource

`optional`

Some things serve one holder at a time: a loading dock, a label
printer. Work that needs one cannot carry it as it carries its own row,
so the thing gets a lease, and whoever waits for it gets a wait line
([`leases/`](scaffold/acme_root/om/src/acme/om/leases/)). The trigger
is the first such thing; until a kind registers, the code sits unused.

A **leasable resource** is one row per leasable thing. It stands for a
row of another namespace by a registered kind and that row's id, unique
with the org. It carries labels, free text that says what it offers, its
bound on one lease, its availability, and the **anchor**: the highest
token granted on it, the lease that holds it, and until when. The
namespace that owns the row registers the leasable resource in the same
commit, updates its labels, its bound, and its availability with the
row, and retires it with the row. After a registration or an update, the
owner offers the leasable resource to its wait line: a request its
labels now match may be granted, and one they no longer match leaves
that wait line. A lease it holds keeps its term, and a new bound holds
from the lease's next renewal.

A **lease** is one grant of one leasable resource to one principal,
under a fencing token one above the anchor's. Its holder renews it, for
a length it names or for its term again, within the bound, and releases
it. Both are [a holder's calls](#the-gateway), counted apart from its
other writes. It ends when a manager revokes it, or once its expiry and
a skew margin have passed, so a holder whose clock runs slow has
stopped before the leasable resource goes on. Whatever acts on the
leasable resource for a holder presents the token. A fence on the
leasable resource's own side keeps the highest token it has seen: it
refuses a lower one, and stops and resets the leasable resource before
it admits a higher one
([`leases.py`](scaffold/acme_root/clients/python/src/acme/client/leases.py)).

A holder whose work runs through a [worker](#shape-of-a-worker) asks for
a lease whose grant starts a **job**: a [work item](#the-work-queue) the
grant writes in its own commit, carrying the lease's id and token. The
worker that claims the job acts for the holder, who may be gone by then:
it starts the lease, renews it, and ends it. It presents the lease's
token and the item's claim token, so once the queue takes the item back,
the old claim is refused. The holder keeps its own right to release, and
no one else gains one. The grant gives the job a window to start in, and
the lease runs to the window's end. From the job's start, the lease runs
its full term. A job that waited in its lane still starts while the
lease holds the leasable resource, up to the skew margin past the
window's end, since nothing has acted under the lease yet. A job that
misses its window lets the lease lapse.

A **request** waits in line. It names one leasable resource, or a
selector: a kind and the labels it needs. One rank order serves every
wait line of a tenant, so a selector request stands in each wait line it
matches with one place, and a manager's reorder moves one request
between two neighbours. A request answers its place, and an estimate of
its wait replayed from each leasable resource's measured holds, and a
leasable resource's wait line answers the same for each request in it,
from one replay. An ask is idempotent by its [key](#idempotency), and a
direct ask never passes anyone waiting. Before it waits, its kind may
refuse it, for who asks or for what it asks, and nothing of it lands.

A grant is a side effect of a leasable resource freeing: a release, an
expiry, a revocation, or its availability back. It goes to the head of
the wait line, decided under the anchor's row lock, for a request still
waiting that the leasable resource, as its row stands then, still
serves. The lease, the anchor, the request's answer, and what the grant
starts land in one commit, as rows and their outbox rows. A unique index
over a leasable resource's active leases is a second fence. Before it
grants, it asks the waiter whether it still waits, and the kind whether
the request may still be granted; a no cancels the request, and the next
is asked.

A kind registers as a work kind does, with its hooks: what a grant
starts, whether a request may still be granted, and, when it needs one,
a check at the ask. A **waiter** registers the same way. A [long-running
record](#long-running-orchestrations) parks on the reason
`leasable_resource`, and the grant wakes it with its lease. A request
that leaves its wait line without one wakes its waiter too, which reads
the end; a waiter that ends leaves every wait line. A kind keeps facts
of its own about a lease in its own table, keyed by the lease's id. The
[sweep](#maintenance-without-a-scheduler) ends each lease past its
expiry and the margin, expires each request past its wait, and offers
each free leasable resource to its wait line; retention purges what
settled. Until then a leasable resource's leases, and the org's, are a
history: newest first, a page at a time, ended ones included, each with
the request it answered. A tenant reads only its own.

> **Principle:** One holder at a time, under a token that only grows.
> The row lock and the index fence the grant, and the token fences
> every act after it.

<!-- agents-only
- The anchor's row is locked first and the request's second, in every
  write that moves a lease or a wait line, so two writers queue and
  never deadlock. `grant` lands only while the anchor holds
  `expected_token`, and while the request still stands in the anchor's
  wait line as the row stands under the lock, with the lease's term and
  window within its bound (`grant_fits`).
- A kind is registered by its name with a
  `LeasableResourceKindInterface`: its ask's shape (`ASK`), `may_grant`
  reads the asker's standing live, and `grant_rows` returns the rows the
  grant lands. A kind that refuses some asks registers an
  `AskCheckInterface` beside them: its `check_ask` runs at the ask under
  the asker's context, with the request as it would land and the
  leasable resource it names, before anything lands, and refuses by
  raising `NotAuthorized` or `ValidationFailed`. A kind with none
  accepts every ask. A waiter is registered by its name with a
  `WaiterInterface`: `still_waits`, `wake_rows`, `end_rows`, and
  `revoke_rows`. An orchestration waits as
  `ParkReason.LEASABLE_RESOURCE`.
- The owner lands a leasable resource with its row through
  `register_statement`, updates it through `update_statement` with a
  `LeasableResourceUpdate`, which changes the fields it names and keeps
  the rest, and retires it through `retire_statement`
  (`land_leasable_resource`, `land_update`, and `land_retirement` in
  memory). After the commit that registered or updated it, the owner
  calls the manager's `offer`; the manager's own `register` and `update`
  offer at once, and the sweep offers what a crash left. The owner's
  commit knows no waiter, so the requests that name a retired leasable
  resource leave their wait line through the manager, at once or at the
  next sweep, each with its waiter's wake.
- `list_leases` reads a leasable resource's leases, or the org's, newest
  first by `created_at` and then `id`, each with its request from one
  join, at most `history_limit` a page; the next page starts after the
  last lease's `HistoryMark`, which the route's opaque cursor carries.
  `wait_line` answers each request's `Place`, its place and estimate,
  from one replay over the reads it makes.
- The sweep reads the due orgs in the order of their ids and reads on
  past a deleted one, so deleted orgs never fill its batch.
- The client's `Fence` keeps the highest token per leasable resource;
  its `LeaseClock` counts on a monotonic clock from the send of the ask
  or the renewal, never from the answer.
- A grant's job is the one `work.<kind>` row among the kind's
  `grant_rows`, and a grant starts one at most. The lease keeps the
  row's id as `job_key`, the key the relay gives the item. The worker
  presents a `JobClaim`, and the manager reads it live through the work
  manager's `holds`, the fence every write to the item conditions on.
  The job's acts are the manager's alone: a worker reaches the manager
  in process, so no route carries a claim token.
- A request's `start_seconds` is its job's window, `term_seconds` its
  term; both, and a renewal's length, stay within the leasable
  resource's `max_term_seconds`, at most seven days. `start` lands under
  the anchor's lock while the lease is active, not started, and its
  expiry is after the clock less the margin; a renewal needs an expiry
  after the clock. A started lease is answered as it is.
- A `Label` is free text of 1 to 200 characters with no control
  character, matched as written, and a leasable resource offers up to
  `MAX_LABELS`, 160.
-->

### Implementation Options

`default`

Worker roles run as always-on containers, a web service's shape without
the public surface. A worker that needs more compute gets a bigger box.

## Apps

### Apps as Products

Apps are products that consume the system: the portal, the CLI, the
operator console. Each sits at the outermost layer and reaches the
system through the gateway and its own backing service.

### Apps Are Dumb

`core`

> **Principle:** Apps are intentionally dumb. Only UI, input, and
> browser- or terminal-specific behavior live in the app. Business
> logic and orchestration belong on the server.

Logic that means something to one app moves to that app's service;
logic for more than one moves to a domain service or the OM. The app
stays thin and cheap to replace.

### Push-First Apps

> **Principle:** Polling is a workaround for the absence of push. The
> moment any single corner of an app wants a push, the app earns a
> realtime channel.

A realtime channel is one WebSocket, opened at startup and read for the
session. Every push rides it as a typed envelope, routed by its type.
Another envelope costs nothing; another transport is a new operational
surface. The channel degrades and does not disappear: the client
reconnects with backoff, then shows a banner and polls slowly until the
socket is back. Its ping interval and the load balancer's idle timeout
are pinned in one shared file both sides test.

> **Principle:** One realtime channel per app, not per feature. Every
> push rides the same connection as a typed envelope.

## Client App Architecture

### Stack

`default`

Browser apps are React and TypeScript on Vite, built to a static bundle
([`apps/portal/`](scaffold/acme_root/apps/portal/)). The CLI is Python.
Vite builds nothing but the bundle, so there is nowhere in the app to
put backend logic.

> **Principle:** One React + TypeScript stack for every browser app.
> The CLI stays Python.

### Client Rendering

Rendering happens in the client. The bundle talks to its backing
services, the realtime channel, a presigned URL it was handed, and the
error tracker, and nothing else.

### State and Data

`default`

Server state lives in TanStack Query, with one key factory per domain;
client state, what only the UI knows, in Zustand. A push writes into the
query cache: a hint reads the one entity it names and places it, a read
that finds nothing removes it, and a collection is read again only where
placement cannot decide. A hint that names a version the cache already
holds reads nothing. Hints that arrive together are read together: an
entity named twice is read once, and a burst past a bound reads its
collections once instead. A late answer never overwrites a newer
version.

> **Principle:** Zustand for client state, TanStack Query for server
> state. Realtime writes into the query cache.

<!-- agents-only
- The portal's reader is `apps/portal/src/realtime/hints.ts`. It knows
  no entity: an entity hands it its read of one record, its placement,
  and its ledger of versions (`queries/ledger.ts`), as
  `queries/userCache.ts` does for a user, whose push it reads.
- A window closes `HINT_WINDOW_MS` after its last new entity, or
  `HINT_WINDOW_MAX_MS` after its first. Past `HINT_BURST` entities it
  reads the collections instead.
- An entity without a version orders its answers by when each read was
  issued. A query being read while an entity is placed has it placed
  again once that read lands.
- A page read back from the stream routes the last push of each record
  a reader reads, and the last push of each other entity.
-->

### Views, View-Models, Models

`style`

A screen has a **Model**, a pure module of builders, codecs, and
predicates tested without React; a **View-Model**, a hook combining
queries, stores, and the model; and a **View**, a component that renders
what the hook gives it.

### API Access

Feature code never calls `fetch`. The transport client attaches the
bearer, parses the envelope into a typed error with the request id, and
clears the auth session on a 401. The bearer lives in memory and session
storage, never local storage. The distribution sends a
`Content-Security-Policy` that names only the origins the app uses.

### One Tenant at a Time

A person may hold several memberships, and the portal works in one at a
time. It signs in once, picks a membership, and exchanges it for one
auth session in that tenant. The org chip switches it with a second
exchange, which ends the old auth session, and the app drops every
cache of the old tenant and mounts afresh.

> **Principle:** The app works in one tenant at a time. A switch is a
> second exchange that drops the old tenant's caches. The app never
> holds two auth sessions.

### Flags in the Client

A browser app reads its auth session's flags from its own API, as one
snapshot of the flags marked for clients
([Feature Flags](#feature-flags)). It reads the snapshot once the
exchange is done and keeps it in the query cache under a key of its key
factory, so a switch drops it with the old tenant's caches. It reads it
again when the window regains focus and on an interval. It polls because
no push names a flag's change, which is no change event the system records, and
the snapshot's `ETag` turns a read that finds nothing new into a `304`.
Until the snapshot arrives, a flag reads off.

The flags are not a claim in the token. A token outlives a change to a
flag, and a kill switch must reach a tab that is already open. Nor does
the browser call a flag provider: that would put the provider's key and
its rules in the bundle, and split the source of truth between the app
and its API. A flag in the client only shows or hides. The server checks
it again on the operation it gates.

> **Principle:** A client reads its flags as one snapshot from its own
> API, never from a flag provider. What a flag hides, the server
> refuses.

<!-- agents-only
The portal's snapshot is `flagsQuery` under `keys.flags`
([`queries/flags.ts`](scaffold/acme_root/apps/portal/src/queries/flags.ts)),
read by the signed-in shell, and a view-model reads one flag through
`useFlag`. No browser app's `package.json` names OpenFeature or a flag
vendor's SDK.
-->

### Realtime: One Channel per App

One provider component owns the portal's socket
([`realtime/`](scaffold/acme_root/apps/portal/src/realtime/)). Envelopes
are parsed by their `type` and routed into the query cache or the store,
never into components. A hidden app may pause the socket and resume with
a fresh ticket and a replay.

Most records only refresh what the person sees. A few are told to them
as well: a notice, such as an invitation accepted. A replay routes only
the last record of each entity on a page, so a notice could hide behind
a later record of its entity. So the channel keeps notices apart and
hands each over once, when the cursor passes it. A push is handed over
at once. A replay hands over its notices together when it ends, in
stream order, from all its pages. It ends at the head, or when a read
fails partway. Either way the cursor has passed what it read, and no
later replay reads it again. Routing tells the person nothing, so a
notice is told only by its hand-over. A stopped channel hands over
nothing, so a switch never shows the old tenant's notice in the new one
([One Tenant at a Time](#one-tenant-at-a-time)).

<!-- agents-only
- The portal's channel asks `isAnnounced` which records are notices and
  hands them to `announce`
  ([`channel.ts`](scaffold/acme_root/apps/portal/src/realtime/channel.ts)).
  The first catch-up hands over the notices it reads as a replay does.
  The scaffold tells of no record, so its provider passes neither.
- A push past a gap the replay cannot close yet is routed and not told.
  The replay that passes it tells it.
-->

### The Operator Console

The operator console is a separate app. It shares the portal's stack,
design, and client, and never its security context: its own origin and
routes under `/v1/admin/*`, no tenant, and authority from the operator
allowlist alone.

### The CLI Is Different

The CLI is a Python app whose UI is the terminal
([`apps/cli/`](scaffold/acme_root/apps/cli/)). It talks REST with an API
key scoped to one membership, so it never holds two credentials, sends
an idempotency key with every create, and turns a followed operation
into an exit code.

## Deployment

`core`

Every process ships from one commit. A deploy builds every image and
bundle of that commit and rolls them all out, so no two services run
versions that were not built and tested together. A rollout still takes
a window: the runtime replaces tasks in steps, and for that window the
old release and the new one serve side by side. So whatever two releases
share changes expand-then-contract: a table, a stored payload, a topic
payload, a wire type. One release adds the new shape and tolerates its
absence; a later one, after every reader has moved, removes the old.
[Migrations](#migrations), [Translation](#translation), and [Public
Types](#public-types) apply this to the schema, stored shapes, and the
wire. No other rollout order is assumed.

### Cloud: AWS

Every environment has a cloud account of its own, and the account is
the boundary: no credential or root reaches two. Environment roots share
one module graph and differ by variables. The one crossing is named:
staging's replication writes images and bundles into production's
account ([`terraform/`](scaffold/acme_root/deployment/terraform/)).

Staging is `main`: every merge deploys it. Production is `release`,
moved only by the release workflow, which a person dispatches, as a
fast-forward to the last commit staging deployed, and it applies after a
person approves the plan. Production never rebuilds: it promotes
staging's images by digest and bundles by commit, copied into its own
account and checked against a record kept outside staging's. A revert is
the rollback, and a revert never removes an applied migration. Browser
apps ship from a private bucket through a CDN, built once and configured
at start by a `config.json`.

<!-- agents-only
- A rollout that fails is rolled back by the runtime's circuit breaker.
  The apply waits for steady state, so it fails too, and the next apply
  writes the running shape again. The fast rollback swaps images and
  bundle back to the previous release only, running no migration and no
  plan (DEL-50).
- The previous release runs on the current schema, and CI proves it. A
  job on every pull request runs the integration suite of the merge base
  and of `release`'s tip on the branch's migrated schema, when the branch
  changes a migration. It always reports, so the ruleset can require it:
  a path filter never reports on a pull request it skips (DEL-50).
- The approver reads the plan's text rendering, which masks sensitive
  values. The `release` ruleset forbids a push, a force push, and a
  deletion, with the repository host's app as its one bypass actor.
- The distribution answers every path that is not a file with
  `index.html`, caches hashed assets as immutable, and never caches
  `index.html` or `config.json`. Every response carries the security
  policy, `Strict-Transport-Security`, `frame-ancestors`, and
  `X-Content-Type-Options: nosniff`. The system sets no cookie on a
  parent domain. The deployed edge serves no interactive API docs.
- Each registry keeps a bounded number of images and never expires one
  production runs: the production deploy adds a tag under a prefix the
  retention spares, and never moves a tag. Bundles expire after a
  retention that outlasts the last few releases.
-->

> **Principle:** One cloud account per environment, and nothing spans
> two but the replication into production. Production promotes the
> copy of what staging ran. A revert is the rollback.

### Infrastructure as Code

Every cloud resource is declared in Terraform, in the monorepo, so an
environment change is a pull request. Each environment has a **bootstrap
root**, which the administrator applies, holding what the pipeline needs
first, and an **environment root**, which the pipeline applies on every
deploy. One file,
[`environments.json`](scaffold/acme_root/deployment/cloud/environments.json),
names every account, and every provider pins its own. The deployer is
fenced by a permissions boundary it cannot change, and no secret value
lands in state or in a plan.

<!-- agents-only
- A change to what a bootstrap root holds, a new process's image
  repository among them, is a pull request and then a create run in
  each account; the service and worker scaffolds say so.
- The deployer is refused a role or a user created without the
  boundary, and refused an access key outright.
- A generated password reaches the database and the secret store
  through write-only attributes. Its rotation bumps the write-only
  version into the task definition, so services roll and pools are
  replaced. With a password the database service manages, a process
  builds its URL from the host and the secret at start, and a pool
  reconnects on an authentication failure by reading the secret again.
-->

### Migrating a Deployed Database

The deploy migrates, as a one-off task on the new image before the
rollout, inside the apply, and a failure leaves the old tasks serving.
The first operator is granted by the same kind of task, from a pipeline
job a person dispatches, so production's grant waits behind the same
approval as its apply.

A migration's wait for a lock is bounded. Its DDL waits behind any
transaction that holds its table, and every statement that arrives
after it queues behind it, so one long transaction and one waiting
migration stop the table. The migration's connection carries
`lock_timeout` from settings, a few seconds and under the serving
statements' deadline. It carries no statement deadline, since a
backfill may run long. A migration past the bound rolls its role back
and exits with a code of its own that asks for another run. The deploy
runs it again a bounded number of times, then fails the apply with the
old tasks serving.

<!-- agents-only
The grant job also mints the operator tokens of the provisioner and the
smoke identity into the secret store, as
`<root-slug>-<env>-provisioner-token` and `<root-slug>-<env>-smoke-token`,
and never prints one. Until it has run, the create run writes the
operator's file with its token line empty (CTX-38).
-->

### Local: Docker Compose

Every dependency runs locally in one compose stack, with the cloud's
image or a wire-compatible stand-in, and the application runs on the
host, so a change is a restart
([`local/`](scaffold/acme_root/deployment/local/)). Each
[database role](#database-roles) runs on its own Postgres there, with
its own port and volume, where the cloud runs one instance for all of
them. A statement or a test that leans on two roles sharing an instance
fails on the first local run. Developer dashboards sit in an optional
`devx` profile. `make up` starts everything, migrates, seeds, and prints
every local URL, and the steps it wraps run one at a time for a gate.

> **Principle:** Every dependency runs in a local container. The
> application runs on the host.

### Twins for External Services

A hosted service the system depends on has an interface, a real
client, and a deterministic twin that speaks its wire shapes, signs its
own synthetic deliveries, and runs in-process or on disk
([`twin.py`](scaffold/acme_root/integrations/src/acme/integrations/identity/twin.py)).
Tests, the local stack, and CI run the twin, and the real client is
proven against recorded fixtures. On the local stack, a person signs
in through the identity provider itself. A local stack that runs the
identity twin as its provider signs a browser in through the twin's own
page, which no other stack serves. A twin refuses to run outside a
local environment.

### What a Process Refuses

A process refuses at boot, naming the setting, what is safe only
locally: the file secrets backend in a deployed environment, a twin
outside `local`, and the development seed against a remote database.

### Security Defaults

Every environment takes these from its first apply, and a team departs
only by a named choice: private subnets with a named egress, encryption
at rest and TLS to every store, an audit trail per account, a stated
position on the web firewall, a production database that survives a zone
and restores to a point in time, a second factor at every cloud and
operator sign-in, a protected `main`, and a scan of every image.

<!-- agents-only
An environment that reaches the cloud's services through private
endpoints instead of a NAT gateway keeps a narrow egress path for the
error tracker, the identity provider's keys, and every outside
provider, or names each one it goes without (DEL-48).
-->

## Operations

`core`

A deployed system is an operated one. People steer, agents maintain:
every operational task is a skill a person runs with an agent. The
person chooses; the agent does.

The safety boundary is the credential the skill holds, never the prompt.
A credential that only reads cannot break anything, so an agent holding
one may look everywhere. A cloud credential that writes is held by the
pipeline, or by the administrator for creating and destroying an
environment. The administrator is also the break-glass: granted to a
person for an incident, time-bound and recorded, and what they change by
hand is reconciled by a pull request. A stale state lock has a narrower
answer first: a workflow, dispatched by a person, that unlocks a named
lock under the deployer.

> **Principle:** Every operational task is a skill a person runs with
> an agent. The boundary is the credential. A cloud credential an agent
> holds reads and never writes.

### Operator Roles

Four roles operate a system. The **administrator** creates and
destroys an environment and nothing else, granted per run. The
**deployer** is the pipeline, trusted only for one environment's jobs on
that environment's branch. The **investigator** reads every signal and
the infrastructure's state and writes nothing. The **supporter** is the
investigator plus a read of one named tenant through the operator plane.
People sign in through the identity center with a second factor, so no
cloud user or long-lived key exists, and an agent's profile chains from
a person's session.

<!-- agents-only
- The investigator plans without a refresh and without the lock: a
  refresh reads each secret's version, which only the plan role may,
  and the lock is a write.
- Roles are named `<product>-<verb>-<environment>`. Folders under
  `deployment/terraform/` spell production `prod`; every name a process,
  a role, or the repository host reads spells it `production`.
-->

### Operator Credentials

A skill names its profile, and before it reads anything it checks that
it holds that role, in the expected account, and nothing wider. The rest
an operator holds, the `read` operator token among it, lives in one
owner-only file per environment outside the repository, which every
skill that reads sources. A `write` token lives in a file of its own
beside it, read only by the command that needs it, so a skill that
reads never holds one. No credential enters the repository, a skill, a
log, or a report. The local stack is an environment too.

### Operational Skills

Every system ships with an operational skill per task that repeats,
written into the tree by the scaffold. The skills live in
[`.agents/skills/`](scaffold/acme_root/.agents/skills/), the folder
every agent that reads the [Agent Skills](https://agentskills.io/specification)
standard shares, and `.claude/skills` links to it for Claude Code.

| Skill                            | Role          | Answers                                         |
|----------------------------------|---------------|-------------------------------------------------|
| `ops-investigate`                | investigator  | what is happening now, and why                  |
| `ops-watch`                      | investigator  | a live tail of logs and alarms                  |
| `ops-root-cause`                 | supporter     | why one tenant saw what it saw                  |
| `ops-integration-silent`         | investigator  | optional: where an integration's deliveries stop, and why |
| `ops-infra-as-code`              | investigator  | a Terraform change, planned                     |
| `ops-cloud-deployment-create`    | administrator | an environment, to its first deploy             |
| `ops-cloud-deployment-nuke`      | administrator | an environment gone, with what remains named    |
| `ops-simulate-traffic`           | provisioner   | realistic traffic at the edge                   |
| `stress-test-create-or-update`   | none          | a stress scenario with its target               |
| `stress-test-run`                | provisioner, investigator | a run, pass or fail against the target |
| `audit-retention`                | investigator  | which stores grow without bound                 |
| `audit-query-indexes`            | none          | whether the indexes fit the queries             |
| `audit-database-calls`           | none          | how many database calls each flow makes         |
| `audit-deploy-time`              | investigator  | where a deploy's minutes go                     |
| `audit-credential-lifetimes`     | none          | optional: how long a credential outlives its revocation |
| `audit-provider-calls`           | none          | optional: which external calls each flow makes  |
| `docs-compact`                   | none          | optional: the documents, cut to what holds      |

The provisioner is the traffic generator's operator identity, with no
cloud role, and `none` holds no credential at all. Every skill but the
administrator's two and the deploy audit runs against `local`. An audit
reads, reports the answer first, and proposes tickets; it never fixes.
An audit of calls ranks its fixes: remove a call, fold it into another,
defer it, cache it, and only then run calls in parallel. The first
responder to an alarm is an agent, which reads whose traffic raised it
before it escalates, and never suppresses one in production.

`docs-compact` rewrites the tree's documents to what holds, and on a
flag folds each migration chain. It works on a branch it never pushes.

`ops-integration-silent` reads an inbound webhook's route, the queue
it feeds, and that queue's dead letters, so a tree with no inbound
webhook leaves it out.

An ops skill that reads signals names no namespace. What it meets of
one, its kinds, its events, its log lines, and its alarms, sits in
that namespace's signals file, and the skill reads one file per
namespace. A copy adds the file for each namespace of its own and
edits no skill.

<!-- agents-only
- An audit's report puts the answer first, then a table with a verdict
  per row, the findings by impact with a fix and an effort each, and
  what it could not verify. A database audit seeds its own database at
  a scale the run states.
- The two optional audits read the code and the settings only. The
  credential audit states, per credential kind and channel, where it is
  checked, how often, what a check costs, the longest a revoked one
  keeps working, how a role change reaches it, its rate limit, and
  whether its check fails open or closed. The provider audit states, per
  flow, the external calls, how often, whether they repeat, depend on
  each other, or sit in the request path, whether the client is reused,
  the timeout times the retries, and the request's own deadline.
- A skill's body carries its input, its procedure as an ordered list,
  its output, and every invariant inline. Long reference material sits
  in a file under the skill's folder, named by the step that reads it
  when that step runs.
- The signals files are `.agents/skills/_shared/signals/<ns>.md`, one
  per namespace or process, under the headings the folder's
  `README.md` names. `ops-investigate`, `ops-watch`, and
  `ops-root-cause` read every file there; their steps, their bounds,
  and their commands stay in their own text.
-->

### Dashboards and Alarms as Code

Every environment has one operator dashboard, declared as code, with
the same panels in the cloud and in the `devx` profile. A default alarm
set, the edge, the processes, the database, and the queue's age, goes
to one topic per environment. A tenant admin's view of their own org is
a product screen, never a telemetry query.

### Scale-Out as a Lever

Every service and worker declares its autoscaling with its deployment.
One variable per environment turns it on, off by default, because an
unattended scale-out is a bill nobody approved. The apply never sets the
count autoscaling owns, and the database's storage grows on its own up
to a declared maximum.

### Cost Boundaries

Every account has a budget and an anomaly monitor from its first apply,
a retention on every log group, and the environment tag on every
resource.

### Creating and Destroying an Environment

Creating and destroying are the administrator's two runs: scripts the
repository holds, narrated by their skills, one account at a time, and
dry-runnable ([`scripts/`](scaffold/acme_root/scripts/)). A create run
is safe to repeat, which is also how an account is reproduced, and its
one credential from outside the account is the domain host's token,
scoped to the domain's zone and held for the run. Production is
destroyed only behind its typed name and a released change that turned
its deletion protection off, and it leaves a final snapshot. Outside
production a destroy deletes secrets with no recovery window, so a
create that follows finds their names free. A destroy also removes what
the environment left outside the state, the secrets the application
wrote among them; a tenant's secrets stay only beside a final snapshot
that needs them.

### Traffic and Stress

One traffic generator drives the edge with realistic sessions, in
tenants it creates for the run through the operator plane and removes
after ([`ops/`](scaffold/acme_root/ops/)). The counts an agent reads
before it escalates leave those tenants out, and in production the
provisioner stays disabled until a run needs it. A stress test is the
generator with a scenario and a target stated before the run. The gate
runs it for thirty seconds, which proves the wiring and never the
capacity.

### The Telemetry Round Trip

A signal no test reads is a claim. One integration test drives a
session through the edge, one call failing on purpose, and reads every
signal back by its request id: the log line, the counter, the trace, the
error. The readers have a local and a cloud impl, so the same test is
the smoke test after every deploy.

## Monorepo Folder Structure

The monorepo groups code by role. A system that starts as one API
process has one entry under `services/` and grows the rest. The scaffold
is the whole tree ([`scaffold/acme_root/`](scaffold/acme_root/)):

```text
[root]/
├── libs/             # leaf distributions any other imports: timing/, the retry wait
├── om/               # acme-om: the object model, storage, migrations
├── infra/            # acme-infra: cache, buckets, topics, queues, secrets, flags
├── integrations/     # third-party providers: interface, client, twin
├── services/api/     # the API process: gateway, routers, services, types
├── workers/          # one folder per worker role
├── apps/             # portal, operator console, CLI
├── clients/          # openapi/, a document per namespace; a typed client per language
├── ops/              # acme-ops: traffic, stress, signal readers
├── deployment/       # terraform/, local/, docker/, cloud/
├── scripts/          # runnable entry points
├── specs/            # architecture.md: the pin and the deviations
├── docs/             # the system as built, adr/, runbooks/
├── .agents/skills/   # the operational skills
├── .claude/skills    # a link to .agents/skills
├── .github/workflows/
├── Makefile          # setup, check, test-*, migrate, seed, up, down, openapi, traffic
└── llms.txt          # the knowledge map
```

### Layout Conventions

Every Python distribution uses the `src/acme/...` layout, with tests in
a sibling `tests/`, so they run against the installed package. Workspace
tooling sits at the root: one uv and one pnpm workspace, `ruff.toml`,
and `ty.toml`. The OM is one distribution, and its namespaces are
folders. Workers and services share one project shape, and a service
binary is its own operations CLI: `serve`, `migrate`, `bootstrap`,
`openapi`. Dockerfiles live under `deployment/docker/`: two stages,
locked dependencies, a non-root user, a healthcheck.

> **Principle:** The OM is one distribution. Namespaces are folders
> inside it, not separate packages.

`make check` is the fast gate: lint, format, types, unit tests. CI adds
the integration, migration, image, and infrastructure jobs, and runs
them on a pull request's merge with the current `main`, so two changes
green alone cannot land broken together. The later takes the next free
ADR number and re-points its migration's parent.

## Documentation as Code

Documents are code, reviewed with the change they describe and read by
people and agents alike. An agent on its first day reads them first.

So a document says what holds at the head of the main branch, in the
present tense: a README, an ADR, a spec, a comment. An agent acts on
what it reads. With only what holds in front of it, it acts on the
first read; text that also carries what was makes it sort the adopted
from the rejected first. What was stays in git, the pull request, and
the release notes: a decision since replaced, a former value, a rejected
option, a note of what changed. A rejected option stays only as a
rule's near miss, "X, never Y", when Y is what a reader could reach
without knowing the past.

> **Principle:** A document says what holds, in the present tense. What
> was stays in git, the pull request, and the release notes.

### A README at Every Level

Every abstraction level carries a README in its own language: `om/` in
the product's nouns, `deployment/` in processes and environments, `ops/`
in roles and signals. `om/README.md` names the nouns and their relations
for a reader with no code, and carries no developer or operator
instruction.

> **Principle:** Every abstraction level carries a README in its own
> language. `om/README.md` names the nouns and their relations for a
> reader with no code.

### The Knowledge Map

One map at the root, `llms.txt`, names what each audience is served:
the system's developers, its operators, and the tenant's own users. A
document is served by being listed, never by its folder. Every document
speaks product, technology, or service, and nothing that would matter if
it leaked.

## Telemetry

What a process emits is part of its shape. Every process logs, traces,
counts, and reports errors the same way, and one id joins it all, so a
reader follows a request across every process it touched
([`observability.py`](scaffold/acme_root/infra/src/acme/infra/observability.py)).

### Logs

Logging is Python's standard `logging`, configured once at boot, JSON in
the cloud. A filter stamps every line with the service, the environment,
the request id, and the causing request, so no call site has to
remember.

> **Principle:** Python's `logging` is the system logger. Every
> module uses it. No module replaces it.

### Traces and Metrics

Traces use OpenTelemetry directly, with a no-op tracer until an endpoint
is set. Metrics are Prometheus counters and histograms on `/metrics`,
served by every process: every request by route and status, every
queue, cache, and limit by outcome. A label is bounded, never an id.

### Error Tracking

Every process reports errors through the Sentry SDK, browser apps
included, tagged with the service, the release, and the request id.
Reporting is off until a DSN is set, and an event carries no secret.
On the server, the breadcrumb of an outbound call keeps its method,
its status, and its URL's scheme and host, which name the provider. Its
path stays out, since a webhook's capability lives there, and so does
its query.

### Correlation Across a Handoff

A handoff carries the request that caused it. One id joins the request,
its outbox row, the item it queued, and the run that followed. The run
is a new request whose `caused_by_request_id` names the cause. The
handoff also carries the cause's trace context as a `traceparent`, never
a `trace_id`, and the run's span links to it rather than becoming its
child, since a queue can hold an item long after its request ended.
When the cause ran with no tracer, the `traceparent` is empty and the
run starts a trace of its own.

> **Principle:** A handoff carries the request that caused it and that
> request's trace context. The far side is a new request that names the
> cause, and its span links to the causing trace.

## Cross-Cutting Conventions

### Exceptions

Every exception inside the system is rooted at `OmException`,
which carries an `http_status` and a stable `code`. Infra imports
nothing from the OM, so it has its own root, `InfraException`, with the
same two fields
([`exceptions.py`](scaffold/acme_root/om/src/acme/om/exceptions.py)):

``` python
class OmException(Exception):
    http_status: int = 500
    code: str = "om_error"

class NotFound(OmException):
    http_status = 404
    code = "not_found"
```

The shapes cover almost every case: `NotFound` (404), `Conflict` (409),
`PreconditionFailed` (412), `ValidationFailed` (422), `NotAuthenticated`
(401), `NotAuthorized` (403), and `Unavailable` (503), for what cannot
be reached right now, each with its name in snake case as its code. A
namespace's exception inherits a shape. One that no shape fits sets a
status and a code of its own under the root, as a read of the change
event stream below its floor is `410 stream_truncated`. A boundary catches
both roots and translates them in one place; managers never format
HTTP.

### Configuration

Every process reads one settings object at boot, from environment
variables under one prefix, documented in `.env.example`. Backends are
chosen there and nowhere else, and a browser app reads its settings
from the `config.json` beside its bundle. Variation that belongs to the
product, what a tenant may do or what a plan allows, is a modelled
entity. A release toggle or a kill switch is a [feature
flag](#feature-flags), declared in code and evaluated through its
infra interface.

A tunable number has one home, and every other place reads it there. A
manager's tunable is the default of its frozen options object
([Injectability](#injectability)). A setting that lets an environment
change it takes its default from that options class, and keeps only its
bounds. A number no options class holds, like how long the database's
backups last, lives where the deployment sets it, and a process that
needs it reads it as a setting. A client never writes a server's or a
deployment's number: it reads it from the API or from its
`config.json`. `.env.example` is the one copy that cannot read, so a
test holds each number it shows to its setting's default.

> **Principle:** One settings object per process, read once at boot.
> Backends are chosen there; nothing below reads the environment. Each
> tunable number lives in one place.

### The App Container

Every process boots the same way: settings, then logging, error
reporting, and tracing, then storage, infra, and the managers
([`container.py`](scaffold/acme_root/services/api/src/acme/services/api/container.py)).
The container has `start()` and `close()`, and a test builds it over the
memory roots to run the whole application in-process. The roots,
`build_managers` among them, are built whole, once per process. A
constructor opens nothing, so that costs microseconds, and a root that
builds on first use is refused, since it moves a wiring error from boot
to a request. A boot benchmark measures it, and a test holds that the
managers build once for any number of requests.

A root is typed and written out, never discovered at run time, so a
copy adds its namespaces to the same files the scaffold's next release
edits. Each root, and each registry a copy adds to, holds the
scaffold's entries, then one marker line, then the copy's own, one to a
line with a trailing comma; the two then edit lines apart, and a merge
takes both. `build_managers` makes one builder call per manager, in
dependency order. A rule that names methods (the storage methods that
take no tenant, the manager methods that take no stage) is declared
beside each method, never kept as a list a copy extends.

### Records of Decisions

A decision that constrains future work is an ADR under `docs/adr/`:
context, decision, consequences, numbered and cited by number. A copy
numbers its own from the first thousand above the highest number its
scaffold holds, so a later scaffold ADR never takes a number the copy
uses. This scaffold's ADRs stay below 1000, and its copy starts at 1001.
A copy never
edits an ADR the scaffold gave: it records what it extends or changes
in an ADR of its own, which cites the scaffold's by number and title, so
a later release rewrites the scaffold's with no conflict. An ADR
[says what holds](#documentation-as-code): it is rewritten in place when
its decision changes and removed when it constrains nothing, its number
never changes, and its status is one date. A substitution is one row of
the one ADR that lists them, and a copy lists its own in one ADR of its
own. A changelog holds the latest release, and
the release notes hold the rest. `specs/architecture.md` pins this
document and links the ADRs that depart from it; this document describes
how we build, and names each decision it makes for every system where it
makes it, with what would end it. A rule a
program can check is checked: `arch-check` decides what reads the
source, and a test holds what needs the built system. A rule only
written down drifts; a rule that fails the build holds.

### Tests

Unit tests run over the memory roots and the pure rules. The storage
contract cases run over memory in the fast gate and over Postgres in the
integration job
([`contracts/`](scaffold/acme_root/om/tests/contracts/)). The named
atomic methods are raced, and exactly one caller wins. Tenant isolation
is proven by the case that tries the breach, on every storage method.

The isolation suite is itself proven. A tenant predicate is taken out of
one query, and the suite runs twice: green with the policy in place, red
with it off. The migration login turns the policy off, since only the
owner can, and the suite runs as the runtime login both times. Both runs
are recorded. A negative control nobody ran is a claim, not evidence.

## Technology Choices and How to Override Them

`default`

This document names technologies, not only shapes: Python on Pydantic
for the object model; FastAPI on uvicorn, httpx, and Typer; SQLAlchemy
and Alembic over Postgres; Valkey, an S3-like object store, and SQS;
React and TypeScript on Vite, with TanStack Query and Zustand; uv, pnpm,
and Docker Compose; AWS in Terraform, with ECS Fargate and CloudFront;
OpenTelemetry, Prometheus, and the Sentry SDK; OpenFeature, with
LaunchDarkly as its provider.

A guideline that says "a relational database" leaves a decision open at
every step. One that says "Postgres" closes it the same way for
everyone, and that makes the shapes concrete enough to check and the
scaffold concrete enough to run.

> **Principle:** Named technologies are defaults. The shapes are the
> guideline; the names make the shapes concrete.

### Versions

`default`

Every dependency runs on its latest stable release once a patch release
sits behind it: the active LTS line where one exists. The version is
stated where each tool reads it, and lock files hold the resolution. A
deployed database changes major version only by a planned upgrade,
rehearsed on a restored copy with a snapshot taken first, in a window of
its own, and never because a newer line appeared; its minor versions
follow the rule.

### Overriding a Choice

A project may substitute an equivalent: another engine, another cloud,
another view library. It keeps every rule that does not name the
technology, and records each substitution in one ADR, written when it
adopts this document, with the rules the substitute must still satisfy.
Reviews then treat the substitute as the named technology. A
substitution keeps a shape; a deviation changes one.

> **Principle:** A substitution is recorded once, in the project's own
> ADR, with the rules the substitute must still satisfy. A change of
> shape is a deviation, not a substitution.

## Scalability by Design

Horizontal scale is what the rules add up to. Stateless services,
tenant-scoped queries, roles that move by URL, workers that compete for
rows, and deliveries that repeat harmlessly make scaling out a matter
of adding processes, with no code change. That holds while tenants are
of comparable size and pools fit the engine. Each assumption names what
ends it. A tenant hot enough to serialize on its gapless `seq` gets an
engine of its own through a routing key under its role: the first
change that is not a deployment change, and one that does not lift the
tenant's single sequence, which would take more than one stream per
tenant. A tenant that would hold every worker of a shared lane meets
its cap at the claim: the lane's, or one of its own that an operator
sets. One whose bulk work starves its neighbours
anyway gets a lane of its own, and a role whose pool runs out gets a
pooler.

## Resilience by Design

Staying up while something downstream fails is what the bounds add up
to: a deadline on every call, a bound on every pool and on what a
process has in flight, a breaker, classified retries, bounded buffers,
parks instead of failures, and declared degradation. Every bound is a
shape: that it exists, that settings name it, and what happens when it
is reached. Its value belongs to the system.

## What This Document Does Not Cover

Some concerns are real and absent on purpose, because a team commits to
them per system once the shape holds: a threat model and a rotation
schedule; service objectives, alarm thresholds, and on-call; the
tuning of deadlines, retries, and admission bounds; disaster recovery
beyond each role's rehearsed restore, and multi-region; tenant export
and offboarding; stress targets; API deprecation; and supply-chain
rules. When one earns a rule that holds across systems, it
lands beside the rules it touches.

## Next: An End-to-End Reference Implementation

Tadas, a to-do app for teams, applies this document end to end and
records each gap as a deviation: <https://github.com/baristaze/tadas>.
