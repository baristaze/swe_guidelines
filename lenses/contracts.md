# Contracts

Group id: `contracts`. Covers Interfaces, Separation of Layers, The
Business Layer, The Network Layer (Service Interfaces and Impls;
Direction of Calls), and Cross-Cutting Conventions (The App Container)
of `architecture.md`.

This group judges how the pieces of the system are declared, wired, and
allowed to call each other: interfaces and their impls, constructor
injection, the roots that assemble everything at boot, the shape of a
manager operation, and the direction calls may flow across layers. It
leaves the shape of entities and mixins to `om`, everything about
`TenantContext`, authorization, and tenancy to `context`, the internals of
tables, translation, and migrations to `storage`, the semantics of each
infra capability to `async`, the gateway, public types, and realtime
channel to `network`, and settings objects and environment reads to
`delivery`.

## CON-01 Every layer is defined by an interface

**Principle.** A manager, a storage, a service: each exposes a
`*Interface` that lists the operations its scope supports. An operation
is an async method whose signature is a contract. A manager interface
past twenty operations, or the project's number, is read for a split,
and no count decides it. The manager delegates a duty its callers use
apart to an interface of its own, which the manager's interface carries
as an attribute. It stays whole when its operations are one duty a
split would cut. A caller outside the namespace reaches a delegate
through its manager. Inside it, the root may hand a delegate a sibling,
typed by its interface (CON-06), or a narrow callable for one operation
of the manager.

**Source.** Interfaces; The Business Layer.

**Look for.** Every manager, storage, and service class; the module a
consumer imports from; the type of every dependency a constructor
accepts; how a manager interface exposes a delegate, and what each
delegate's constructor takes. For each manager interface past twenty
operations, or past the number the root `pyproject.toml` sets as
`review_threshold` or `max_operations` under
`[tool.arch-check.options.CON-01]`, found by counting its operations
where the checker did not run: which callers use which of them, and so
whether they are duties used apart or one duty. One left whole is
reported with its count and the duty that holds it together.

**Violation.** A manager, storage, or service exists only as a concrete
class with no `*Interface` declared; a caller imports a concrete class
where an interface should stand; an operation is declared as a
synchronous method on an interface that describes I/O; a delegate
exposed as a method or a property; a caller outside the namespace that
holds a delegate it did not reach through the manager. A manager
interface past that number that holds a duty its callers use apart from
the rest; its count alone is never a breach.

**Severity.** medium

**Shape.** `scaffold/acme_root/om/src/acme/om/tenancy/manager.py`

**Check.** `arch-check` decides the interface base of every impl and the
async manager and storage operations, and names each manager interface
past twenty operations, or the project's number, under the rule's
`to_judge`, as no finding; the rest is judged.

## CON-02 Interfaces are abstract classes with empty bodies, impls subclass them

**Principle.** An interface is an `ABC` whose methods are
`@abstractmethod` with `...` bodies, and an impl subclasses it, so an
impl that forgot a method will not instantiate. The interface lists
the operations its scope supports, and callers never know which impl
they are holding.

**Source.** Interfaces; Multiple impls per interface.

**Look for.** Interface declarations; the base list of every impl
class; method bodies inside interface classes.

**Violation.** An interface that is a plain class, so an incomplete
impl instantiates and returns `None`; an interface method carries
logic, a fallback body, or side effects (a keyword parameter's default
value is what CTX-10 requires, not a breach); an impl does not
subclass the interface it claims to implement; a caller that uses a
public method the interface does not declare, so it knows which impl
it holds.

**Severity.** medium

**Shape.** `scaffold/acme_root/om/src/acme/om/media/manager.py`

**Check.** `arch-check` decides the ABC base and the abstract, empty
interface methods; the rest is judged.

## CON-03 Satisfiable without its technology, which is named last

**Principle.** Every interface can be satisfied without the technology
behind it, usually as two impls interchangeable at wiring time. Names
put the technology last. A manager over its own storage meets it
through the memory roots. One fronting an external provider meets it
through the provider's twin. A service interface carries the
in-process impl alone until a split.

**Source.** Interfaces, Multiple impls per interface.

**Look for.** Impl class names under `impl/` folders; the set of impls
behind each storage, infra, and integration interface; whether the
provider client under a manager over an external dependency has a twin;
how a single-impl interface is satisfied without its technology; the
names that appear in interface signatures and in callers.

**Violation.** An interface with one impl and no way to run it without
its technology, a storage or infra or integration interface above all; a
provider client with no twin, so nothing above that namespace runs
without an account (the twin itself is DEL-05); an impl name leads with
the technology or omits `Impl`; a technology-specific name leaks into an
interface or a caller.

**Severity.** medium

**Check.** `arch-check` decides the Impl suffix and the second impl of
every storage and infra interface; the rest is judged.

## CON-04 The in-memory impl is a full implementation

**Principle.** The in-memory impl is a full second implementation, not a
stub: every read, write, filter, and tenancy rule the relational impl
has, the memory impl has too, and the test suite runs both. The named
atomic methods, the compare-and-set, visibility after a write, and
every unique key the schema declares each have a contract case.

**Source.** Interfaces, Multiple impls per interface.

**Look for.** The memory impl of every storage interface; the test
fixtures that select an impl; parametrized tests that run against both;
the named atomic methods, the compare-and-set, the reads after a
write, and the unique indexes the table classes declare, and the
contract case behind each one.

**Violation.** A memory impl raises `NotImplementedError` or returns
empty results for an operation the relational impl supports; a filter
or ordering rule exists only in one impl; the test suite runs storage
tests against one impl only; an atomic method, a compare-and-set, a
read after a write, or a unique key with no contract case, so the
memory impl is lenient where the engine is strict and the pair is two
impls of two contracts.

**Severity.** medium

**Check.** `arch-check` decides the stubs in a memory impl; the rest is
judged.

## CON-05 Decoration composes impls behind one interface

**Principle.** Because an impl depends on an interface, impls compose:
a wrapper holds an inner impl of the same interface and forwards
selectively. Decoration is an infrastructure pattern; a manager that
needs a cache takes one through its constructor rather than wrapping
its storage.

**Source.** Interfaces, Composition by decoration.

**Look for.** Wrapper classes for caching, retry, metrics, and tracing;
how a manager obtains caching.

**Violation.** A wrapper exposes a different interface than the impl it
wraps; a manager wraps its storage in a caching decorator instead of
taking a `CacheInterface`; a caller can tell which layer of a composite
answered.

**Severity.** low

## CON-06 Dependencies are injected through constructors, typed by interface

**Principle.** Dependencies are passed into impls through the
constructor and typed by interface, never by impl. A dependency on a
peer manager or a peer storage is an implementation detail of the impl
that holds it; the interface never gains a parameter for it.

**Source.** Interfaces, Injectability; The Business Layer, Cross-Manager
Dependencies.

**Look for.** Constructor signatures of every impl; type annotations of
stored dependencies; any construction of a dependency inside a method;
interface method signatures that mention another manager or storage.

**Violation.** A constructor parameter is annotated with a concrete impl
class or `Any`; an impl instantiates its own storage, cache, or peer
manager; a dependency is fetched from a module-level global, a
registry, or a service locator at call time; an interface method takes
a peer manager or storage as an argument.

**Severity.** medium

**Check.** `arch-check` decides the typed constructor, the impl built
outside a root, and the peer taken by an interface; the rest is judged.

## CON-07 Tunables arrive as a frozen options object

**Principle.** A manager that has tunables (a default page size, a lease
length, a threshold) takes a small frozen options object in its
constructor, built once at boot from settings. Each tunable number has
one home, and every other place reads it there. A manager's lives in
its options class's default, and the setting that overrides it takes
its default from that class and keeps only its bounds. A number no
options class holds lives where the deployment sets it, and a process
takes it as a setting. A client reads a server's or a deployment's
number from the API or its `config.json`.

**Source.** Interfaces, Injectability; Cross-Cutting Conventions,
Configuration.

**Look for.** Constructor parameters that carry numbers, durations, or
limits; module-level constants inside impls that differ between
deployments; whether the options object is frozen and built once; each
settings field the container passes into an options object, and where
its default comes from; a number a client, a deployment, or
`.env.example` writes again.

**Violation.** A tunable is a hard-coded constant that differs between
deployments; tunables arrive as loose positional numbers instead of one
options object; an options object is mutable or is rebuilt per call; a
setting's default repeats the default of the options field it fills; a
client writes a server's or a deployment's number (a retention, a
lifetime) instead of reading it; a deployment sets a value that only
restates a setting's default; `.env.example` shows a number no test
holds to its setting's default.

**Severity.** medium

**Check.** `arch-check` decides the loose number in a manager
constructor, and a setting's numeric default where a container passes
the setting into an options field that has a default of its own; the
rest is judged.

## CON-08 Cycles are broken above the managers

**Principle.** When two managers need each other, the cycle is broken
above them: extract the shared operation into the lower namespace, or
pass a narrow callable for the one operation the upper manager needs.
Reaching into another impl's private attributes after construction is
not wiring.

**Source.** Interfaces, Injectability; The Business Layer, Cross-Manager
Dependencies.

**Look for.** The business root's wiring code; assignments to another
object's underscore-prefixed attributes; constructor parameters with a
`None` default that are filled in later.

**Violation.** The root sets `manager._peer = other` after construction;
a dependency is typed optional only to dodge an import cycle; two
namespaces import each other's impls.

**Severity.** medium

**Check.** `arch-check` decides the private attribute a root or a
container sets from outside, and the impl import cycle; the rest is
judged.

## CON-09 Roots wire everything at boot

**Principle.** A root class constructs the concrete impls in the right
order and wires them together. The storage, infra, and services roots
expose one getter per member; the business root returns one frozen
object with a field per manager. A delegate has no field of its own:
the root builds it and hands it to its manager.

**Source.** The Business Layer; Interfaces, Injectability; The Storage
Layer, Storage Root.

**Look for.** The root modules of storage, infra, business, and
services; where impls are instantiated, a manager's delegates among
them; whether the returned object is frozen.

**Violation.** An impl is constructed outside a root; a manager impl
builds its own delegate (CON-06); a delegate has a field beside its
manager on the root's object; a root exposes a concrete impl type
instead of an interface; the business root returns a mutable container
or a dict; wiring is spread across request handlers.

**Severity.** medium

**Shape.** `scaffold/acme_root/om/src/acme/om/root.py`

**Check.** `arch-check` decides the frozen business root and the
interface types of the root getters; the rest is judged.

## CON-10 Upper layers depend on lower layers through interfaces only

**Principle.** Three layers: Network, Business, Storage. Upper layers
depend on interfaces exposed by lower layers, never on their internals.
The OM imports infra interfaces; infra imports nothing from the OM.

**Source.** Separation of Layers; Infrastructure, Infrastructure
Principles.

**Look for.** Import graph across the network, business, and storage
packages; what a router imports from a storage package; what a manager
imports from a storage impl; what the infra distribution imports from
the OM.

**Violation.** A router imports a table class or a storage impl; a
manager imports from `storage/impl/` or `storage/tables/`; a service
reads a session or connection object from a storage impl; an infra
module imports from the OM package, so the two distributions depend on
each other.

**Severity.** medium

**Check.** `arch-check` decides the import graph across infra, the OM,
and the network layer; the rest is judged.

## CON-11 Infrastructure never leaks a technology across a boundary

**Principle.** Infrastructure capabilities are injected into
any of the three layers and never leak a technology choice across a
boundary.

**Source.** Separation of Layers.

**Look for.** Interface signatures that mention a client library, a
driver, or a vendor type; return types of infra getters; exceptions
that escape an impl.

**Violation.** An interface method takes or returns a vendor client
object; a manager catches a driver-specific exception; a caller
branches on which backend is configured.

**Severity.** medium

**Check.** `arch-check` decides the vendor import in an interface module
or a manager impl; the rest is judged.

## CON-12 Calls flow downward, never up

**Principle.** Services call services and managers; managers call
managers and storage; storage calls storage. Nothing reaches up.
`services.*` exists only in the network layer.

**Source.** The Network Layer, Direction of Calls.

**Look for.** Imports of `services` from any OM or storage module;
imports of managers from any storage module; callbacks that let a lower
layer invoke an upper one.

**Violation.** A manager impl constructor or method holds or calls a
`*ServiceInterface`; a storage impl calls a manager; a lower layer is
handed a callback that invokes an upper layer.

**Severity.** medium

**Check.** `arch-check` decides the imports that reach up a layer; the
rest is judged.

## CON-13 App-specific services stay bounded to one app

**Principle.** An app-specific service impl can call domain services,
but not other app-specific services. If two apps need the same logic,
it belongs in a domain service or in the OM. A domain service cannot
call an app-specific service.

**Source.** The Network Layer, Direction of Calls.

**Look for.** Constructor dependencies of app-specific service impls;
any domain service that imports from an app-specific package.

**Violation.** One app-specific service holds another as a dependency;
shared logic is copied between two app-specific services; a domain
service depends on an app-specific interface.

**Severity.** medium

## CON-14 Cross-service orchestration lives in the service impl

**Principle.** Cross-service orchestration lives in the service impl,
not in the OM, and it composes; it never decides. A service interface
has two impls: the in-process one calls the manager and exists from the
start, since every router calls through it; the remote one is the typed
client, written when a process stops holding what the callee needs.

**Source.** The Network Layer, Direction of Calls.

**Look for.** Service impl methods that call more than one namespace;
the parameter list of the manager method such a service impl calls,
which takes the other service's result as a plain argument; manager
methods that sequence calls to another namespace's service-level
operation; what implements each `*ServiceInterface` and which impl the
container wires, since the swap at wiring time is the whole of that
change.

**Violation.** A service impl passes its own dependency into a manager
instead of the result it produced (a manager signature that accepts a
`*ServiceInterface` at all is CON-12); a sequence that needs a
service-level operation of another namespace is written inside a
manager; a service impl that holds a rule (availability, concurrency)
a manager owns; a service interface with only a remote impl, so the
single-process start goes over the wire, or with no in-process impl
from the start, so a split rewrites its callers.

**Severity.** medium

**Check.** `arch-check` decides the in-process impl of every service
interface; the rest is judged.

## CON-15 A router binds the route; its service impl translates

**Principle.** A router declares the route and its dependencies, calls
one operation of its service impl with the context and the request
type, and returns what the impl returns; it never translates and never
calls a manager. The impl builds the entity or the arguments from the
request, calls one manager, and projects the result onto a view.

**Source.** The Network Layer, Service Interfaces and Impls.

**Look for.** Router function bodies: anything beyond the route
declaration (path, verb, status, the dependencies that mint the
context and the idempotency key) and the one call to the service impl;
the impl behind each route and the one manager it calls; direct
manager or storage access from a router; domain exceptions raised
inside a router.

**Violation.** A router that builds the entity, computes a value, or
branches on entity state; a router that calls a manager directly, so a
split rewrites it; an impl that composes several operations to enforce
a rule the OM owns, since a decision moves into a manager; a router
that calls storage directly; a router that raises a domain exception
on its own.

**Severity.** medium

**Shape.**
`scaffold/acme_root/services/api/src/acme/services/api/routers/media.py`,
`scaffold/acme_root/services/api/src/acme/services/api/services/impl/media.py`

**Check.** `arch-check` decides the one-call route body and the manager
or storage parameter; the rest is judged.

## CON-16 Every process boots through the same container in the same order

**Principle.** Settings are read; logging, error reporting, the trust
store, and tracing are configured; storage is built, then infra, then
the managers, in that order. The container has `start()` and `close()`,
and `close()` unwinds in reverse. A test constructs the same container
over the in-memory storage root and the local infra root.

**Source.** Cross-Cutting Conventions, The App Container.

**Look for.** The container module of each service and worker; the order
of construction; the lifespan hooks; the test fixture that builds the
app.

**Violation.** Managers are built before storage or infra exists; a
worker assembles its dependencies by hand outside a container; `close()`
tears down in construction order or skips a member; the test suite
boots a different assembly than production.

**Severity.** medium

**Shape.** `scaffold/acme_root/services/api/src/acme/services/api/container.py`

**Check.** `arch-check` decides the container with start and close in
every process; the rest is judged.

## CON-17 Every write authorizes, verifies, copies, writes

**Principle.** Every write follows four steps: authorize, verify,
copy, write. The caller constructs the entity whole (`id=new_id()`)
and hands it to `create_*`; the id stays as constructed, and the
manager's copy stamps the times, the actor from the context, and its
own fields. Updates and deletes are stamped by the copy. The update
copy starts from the stored row and excludes `PROVENANCE_FIELDS` and
`MANAGER_OWNED_FIELDS` alike, so a caller never writes a field the
manager owns. A mutating method returns the entity it wrote.

**Source.** The Business Layer, Shape of an Operation.

**Look for.** Manager `create_*`, `update_*`, and `delete_*` bodies: the
read that confirms existence and tenancy before an update, the copy
that sets the actor, the initial status, or a position on create and
`updated_at` / `updated_by` or `deleted_at` / `deleted_by` after, the
fields the update copy excludes, the return statement; the call site
that constructs the entity handed to `create_*`; each entity's
`MANAGER_OWNED_FIELDS`.

**Violation.** An update writes without first reading the entity back
through the manager's own `get_*`; on a create, a manager fills in or
replaces the `id` the originating caller constructed, keeps the times
the caller sent instead of stamping its own, or writes the actor the
caller sent instead of the context's; on an update or a delete,
`updated_at`, `updated_by`, or `deleted_at` is set by the caller or by
storage instead of by the manager, or an update stamps the time and
leaves `updated_by` as the creator; an update copy that takes a
provenance field or a manager-owned field, such as a status its
transitions own, from the caller's entity; a mutating method returns
`None` or a different snapshot than the one written. The work item is
the one row the guideline exempts: every write after its enqueue signs
`updated_by` with `EMPTY_UUID`, and the relayed enqueue takes the
actor off the outbox row (OM-13, CTX-16, ASY-25).

**Severity.** medium

**Shape.** `scaffold/acme_root/om/src/acme/om/media/impl/manager.py`

## CON-18 Constructors take structure, contexts take operation state

**Principle.** A constructor takes what an impl needs for its lifetime:
storage, peer managers, infrastructure capabilities, options. A context
carries what one operation needs: state, authority, evidence. A manager
never arrives on a context, nor a request id, an actor, or a tenant
through a constructor. When an operation depends on what the request
established, its stage is in the signature.

**Source.** Interfaces, Injectability; TenantContext, Scopes.

**Look for.** Constructor parameters that name a request, a user, or a
tenant; context or scope members that name a manager, a storage, or
the container; any registry handed out per request (a bundle of
managers per stage is CTX-21).

**Violation.** An impl constructed per request to receive the actor or
the tenant; a context, a stage, or a scope with a manager, a storage,
or the container as a member; a service locator reached from an
operation.

**Severity.** medium

**Check.** `arch-check` decides the service on a context and the request
state in a constructor; the rest is judged.

## CON-19 The copy on update starts from the stored row

**Principle.** The manager's copy on update starts from the stored row.
The caller's entity supplies the fields a caller may change. The copy
excludes `set(PROVENANCE_FIELDS) | set(<Entity>.MANAGER_OWNED_FIELDS)`
from the caller's dump. `PROVENANCE_FIELDS` (`created_at`,
`created_by`, `deleted_at`, `deleted_by`) stay as stored, so no caller
rewrites who made a row or brings a deleted one back by sending an
entity. The entity's `MANAGER_OWNED_FIELDS` stay as stored too, so no
caller writes a field the manager owns. The copy is `model_validate`
over the two dumps, because it carries one.

**Source.** The Business Layer, Shape of an Operation.

**Look for.** The copy in every `update_*`: what it starts from, what
it excludes, and which call builds it.

**Violation.** An update copied from the caller's entity, so a sent
`created_by` or a cleared `deleted_at` is written; an update that
excludes fewer fields than `PROVENANCE_FIELDS` and the entity's
`MANAGER_OWNED_FIELDS` together; a `model_copy` fed the
caller's dump (the copy call itself is OM-10).

**Severity.** medium

## CON-20 Roots are built whole, once per process

**Principle.** The storage root constructs every namespace impl, the
infra root every capability impl, and `build_managers` every manager,
in dependency order, once per process; a constructor holds references
and opens nothing, and nothing is built per request. A root that
builds a member on first use is refused, and a test holds that the
managers build once across requests.

**Source.** Cross-Cutting Conventions, The App Container.

**Look for.** The three roots and `build_managers`: whether every
member is constructed in the root's constructor; properties or
getters that construct on first call; anything constructed inside a
request dependency; the build-once test.

**Violation.** A getter that constructs an impl the first time it is
called and caches it; a manager built inside a router dependency; a
constructor that opens a connection; no test counting constructions
across requests, or a root member it does not cover.

**Severity.** medium

**Check.** `arch-check` decides the getter that builds or caches on
first use; the rest is judged.

## CON-21 A create whose id is already written returns the row as stored

**Principle.** A create whose id is already written returns the row as
stored: the insert reports the existing id, and no check precedes the
write. (A create that issues a secret re-mints on its rerun, NET-25;
its replay carries no secret, NET-31.)

**Source.** The Business Layer, Shape of an Operation.

**Look for.** Manager `create_*` bodies: what happens when the insert
reports an existing id; any read that precedes the insert; the return
value of the storage create.

**Violation.** A create that raises `Conflict` on its own id, so a
retried request creates twice or fails; a create that checks for the
id and then writes, leaving a window; a create that returns the
caller's entity instead of the row as stored.

**Severity.** high

## CON-22 A partial update is the service impl's translation

**Principle.** A partial update is the service impl's translation: it
reads the current entity through the manager's `get_*`, copies the
request's set fields onto it, an absent field meaning unchanged and an
explicit null meaning cleared where the field is optional, and hands
the whole entity to the manager. That policy is the request type's
contract, and no manager decides it.

**Source.** The Business Layer, Shape of an Operation.

**Look for.** The service impl behind every partial update, the read
it starts from, and how it treats an absent field and a null; whether
the request type states the policy.

**Violation.** A manager or a storage impl that reads a null as
unchanged or an absent field as cleared, deciding what the request
type should state; an impl that hands the manager a partial entity, or
copies onto anything but the entity the manager's `get_*` returned; a
router that does the translation itself.

**Severity.** medium

## CON-23 A breaker cuts off a failing dependency for a cool-down

**Principle.** A breaker is one more decorating wrapper: it counts
consecutive failures, refuses at once for a cool-down once they pass a
bound from settings, and lets one call through to decide whether to
close. It is infrastructure, like every wrapper here, and a manager
never holds one.

**Source.** Interfaces, Composition by decoration.

**Look for.** The wrappers around remote clients and infra impls:
where a breaker is wired into a root, the settings fields behind its
failure bound and its cool-down, what it answers while open against
what its interface says a failure is, and whether any manager
constructs one.

**Violation.** A dependency whose failures are met only by more calls,
each paying a full timeout, until the pool behind them is gone; a
breaker built inside a manager rather than wired as an impl; a breaker
that never lets a call through, so it cannot close; one that raises
where its interface says a failure is an answer; a failure bound or a
cool-down hard-coded instead of read from settings.

**Severity.** medium

**Shape.** `scaffold/acme_root/infra/src/acme/infra/breaker.py`

**Check.** `arch-check` decides the breaker in the OM and the literal
bound; the rest is judged.

## CON-24 A provider's outage is one mark that every process reads

**Principle.** Processes that call one provider share what they learn
of it through the outage signal, an infra capability beside the
breaker. A mark names the provider and the credential, the org that
holds it and the secret's name, never its value, and carries a time to
retry. A caller marks the pair when its calls fail together, reads it
before it calls, and clears it when a call succeeds. Processes on a
shared cache share one signal there, failing open; one process takes the
null signal. A step that reads a mark parks on `provider_unavailable`
until the retry time.

**Source.** Interfaces, Composition by decoration.

**Look for.** The signal each root builds against its cache backend;
each call to a provider, what it reads before it goes out, and what
marks and clears the pair; the key a mark is stored under; what a step
does when it reads a mark.

**Violation.** Processes on a shared cache that each learn of an outage
from their own failed calls, paying the timeouts again; a mark keyed by
the provider alone, so one org's failing key stops every org's calls; a
signal that raises when the cache cannot answer; a mark with no retry
time, or one that no success clears; a step that reads a mark and calls
anyway, or fails its record instead of parking it.

**Severity.** medium

**Shape.** `scaffold/acme_root/infra/src/acme/infra/outages/`
