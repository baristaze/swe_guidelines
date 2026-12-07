# Network

Group id: `network`. Covers The Network Layer, Push-First Apps (in
Apps), and Realtime: One Channel per App (in Client App Architecture)
of `architecture.md`.

This group judges how the system faces its callers: how services are
cut, what the gateway does once at the edge, what crosses the wire, and
how pushes reach an open socket. It leaves service interfaces, roots,
call direction, and router bodies that decide to `contracts`;
credentials, tickets, who builds a context, and the operator gate to
`context`; consumer-side idempotency and long-running orchestration to
`async`; and the "Apps Are Dumb" rule and the client's own code to
`delivery`.

## NET-01 One process first, namespace boundaries from day one

**Principle.** A system starts as one API process with one router
module and one wire-types module per OM namespace behind one gateway;
growth into separate services is mechanical because the namespace
boundary is a module boundary from day one.

**Source.** The Network Layer, How It Starts and Where It Goes; Domain
Services vs App-Specific Services.

**Look for.** The layout of `routers/` and `types/` in the API process:
whether each namespace has exactly one router module and one types
module, and whether an app-specific service in the single-process
start is its own router module and service impl, the impl composing
managers for one app.

**Violation.** A namespace's routes spread across several modules, or
one router module serving several namespaces; wire types for one
namespace scattered across modules; routers grouped by screen rather
than by namespace or by app-specific service.

**Severity.** medium

## NET-02 Services split along namespace lines

**Principle.** A web service is the scalability unit. When a namespace
earns a service of its own, the split follows namespace lines, and its
first form is the API image with a `namespaces` setting; a service
earns an image of its own only when its code diverges. A call into
another namespace stays in-process
wherever the process holds the callee's code and roles, which a split
leaves true; the remote impl is for the process that does not.

**Source.** The Network Layer, Web Services as Scalability Units.

**Look for.** Which `acme.om.<ns>` packages each domain service's impls
import; whether a service composes namespaces locally through their
service interfaces; the number and purpose of over-the-wire calls
between services.

**Violation.** Two domain services that both wrap the same namespace;
a service that calls a sibling over the wire for what its own process
holds the code and the roles to do, with no decision recorded; a
domain service cut along team or client lines instead of namespace
lines. (A custodian is cut along a credential, not a namespace, and is
no breach here: NET-38 holds it.)

**Severity.** medium

## NET-03 Domain services and app-specific services stay distinct

**Principle.** Domain services expose one namespace to any caller; an
app-specific service composes domain services for exactly one client
app and stays thin, with the app type explicit on the context (where
an app's logic lands is DEL-01). External API users call domain
services directly; an app talks to its own backing service.

**Source.** The Network Layer, Domain Services vs App-Specific Services.

**Look for.** Which callers each service accepts; where per-app
aggregation and session shaping live; whether app-aware branches read
the app type from the context or guess from headers or paths; which
service the app's client is pointed at.

**Violation.** An app-specific service method that writes an entity
itself rather than calling a domain service or manager; a domain service
with branches keyed on which app is calling; an app-specific service
used by a second app; an app whose client calls a domain service
directly; app-specific behavior decided from anything other than the
context's app type. (A custodian is neither kind and breaks neither:
NET-38 holds it.)

**Severity.** medium

## NET-04 Domain services are stateless

**Principle.** A domain service holds nothing that exists nowhere else;
anything in its memory must be rebuildable from storage, cache, or
queues, so a replica can be killed and replaced at any time.

**Source.** The Network Layer, Stateless vs Stateful Services.

**Look for.** A module-level or instance-level `dict`, `list`, or `set`
in a domain service that one request mutates and a later request
reads; in-memory maps of auth sessions, users, or in-flight work; anything
written to memory that is not also written to a durable source.

**Violation.** A service that remembers a user's progress, a pending
operation, or an auth session only in RAM; a process whose restart loses
information; a warm cache or rollup that is the only copy of a
computed result and is not rebuilt at boot. (The progress of a
long-running record is ASY-20, and a chain across services ASY-27.)

**Severity.** medium

## NET-05 A stateful edge holds only the socket and its subscriptions

**Principle.** A service that holds long-lived connections keeps in
memory the open socket, the `TenantContext` its ticket produced with the
expiry that bounds it, the subscriptions the client registered, and a
bounded buffer of frames waiting to be written, and nothing else.

**Source.** The Network Layer, Stateless vs Stateful Services; Realtime
at the Edge.

**Look for.** The per-connection state kept by the socket handler;
whether what it holds beside the context is only subscriptions and
buffered frames; whether session data, preferences, or accumulated
business state live next to the socket.

**Violation.** Per-socket objects that accumulate business state or
partial results; a socket that rebuilds its context per frame instead
of holding the one its ticket produced; state recovered from the
socket handler instead of from storage after a reconnect.

**Severity.** medium

## NET-06 The gateway is the only public surface

**Principle.** The gateway is the only public surface: every endpoint
passes its dependencies, which mint the request stage and run the
tenancy manager's transitions once at the edge (who builds a context
is CTX-05), and services never parse raw headers or tokens. It accepts
cross-origin requests only from the browser apps' origins, read from
settings.

**Source.** The Network Layer, The Gateway.

**Look for.** Where bearer tokens and headers are parsed; whether any
router, service impl, or manager reads `Authorization` or an app
header itself; whether a second path to the internet bypasses the
gateway; the allowed-origins setting.

**Violation.** A router that inspects headers to decide who is calling;
a wildcard or hard-coded allowed origin; an endpoint reachable without
passing the gateway's dependencies.

**Severity.** high

**Check.** `arch-check` decides the headers, tokens, and literal origins
below the gateway; the rest is judged.

## NET-07 One error handler, one envelope

**Principle.** One handler translates `OmException` and
`InfraException` into `{"error": {"code", "message", "request_id"}}`
with the status the exception carries, one catch-all turns anything
else into a 500 in the same shape, and routers never set error status
codes. Infra's own exception root is DEL-29.

**Source.** The Network Layer, The Gateway (Error envelope).

**Look for.** The registered exception handlers; `try`/`except` blocks
in routers that map exceptions to responses; ad hoc error bodies;
whether the request id is present in every error response.

**Violation.** A router raising an HTTP exception with a hand-picked
status; error bodies with different shapes on different routes; an
error response that lacks the request id; more than one mapping from
domain exceptions to statuses.

**Severity.** medium

**Shape.**
`scaffold/acme_root/services/api/src/acme/services/api/gateway/errors.py`

**Check.** `arch-check` decides HTTP exceptions and error statuses in
routers and service code, and the one module per service that
registers handlers; the rest is judged.

## NET-08 Rate limits are a per-route dependency on the shared counter

**Principle.** A rate limit is a per-route dependency counting in the
shared cache so replicas share one budget; the subject is the
credential id, the client address for unauthenticated routes, or a
digest of the path token for inbound webhooks; a rejection is 429 with
`Retry-After` and the error envelope; limits fail open.

**Source.** The Network Layer, The Gateway (Rate limits).

**Look for.** How limits are declared per route; which key identifies
the subject; what happens when the cache is unreachable; the response
shape on rejection.

**Violation.** Per-process counters in a multi-replica deployment; a
limit keyed on a raw secret; a rejection without `Retry-After` or
outside the envelope; a limit that rejects every request when the
cache is down; a rate limit relied on as a security boundary. (A cache
that fails closed anywhere else is ASY-06; a holder's call that spends
the write budget is NET-37.)

**Severity.** medium

**Shape.**
`scaffold/acme_root/services/api/src/acme/services/api/gateway/ratelimit.py`

## NET-09 Creating requests accept an idempotency key

**Principle.** A `POST` that writes a durable row, answering `201` or
`202`, accepts an `Idempotency-Key` header; the first response is
stored per tenant and principal under the key and replayed on a
retry, on the queue handlers' storage primitive. Only
an outcome a retry cannot change is stored: a refusal is replayed, a
failure and a `429` release the marker.

**Source.** The Network Layer, The Gateway (Edge idempotency).

**Look for.** Every `POST` that leaves a row behind, the `202`
submissions of a long-running operation included, and whether it
reads the header; where the stored response is keyed; whether the key
is scoped to the tenant and the principal.

**Violation.** A creating endpoint that produces a second record on a
retried request; a `202` submission that starts the work twice
because the header was read only on the routes answering `201`; a key
stored without the tenant and the principal in its scope; a
`5xx` or a `429` stored and replayed, so a transient answer is the
answer for good and the client's only exit is a new key and a second
row; a
bespoke replay mechanism for one route that differs from the shared
primitive. (What a create that issued a secret stores is NET-31. A
first sign-in has no tenant or principal to hold a marker, and is
NET-35.)

**Severity.** high

**Shape.**
`scaffold/acme_root/services/api/src/acme/services/api/gateway/idempotency.py`

**Check.** `arch-check` decides the idempotency dependency on every POST
answering 201 or 202; the rest is judged.

## NET-10 Health, readiness, and metrics live outside the versioned API

**Principle.** `/healthz` answers liveness with the version and no I/O,
`/readyz` awaits the storage healthcheck under a deadline shorter than
its prober's timeout and counts a timeout as a negative answer,
`/metrics` exposes counters and histograms and is answered with a 404
at the load balancer, and the API prefix is applied once where routers
are mounted.

**Source.** The Network Layer, The Gateway (Health, Versioning).

**Look for.** The three operational endpoints and what each does; the
load balancer's listener rules; whether liveness touches a dependency;
the deadline readiness applies to its healthcheck and the timeout of
each prober configured against it; where the version prefix is declared.

**Violation.** A liveness check that queries the database; a load
balancer rule that forwards `/metrics`; readiness
that returns ok without checking storage; a readiness probe that waits
on storage with no bound, so it stops answering exactly when the
answer matters; operational endpoints under the versioned prefix;
routers that repeat the version prefix in their own paths.

**Severity.** medium

**Check.** `arch-check` decides the version prefix and the operational
paths in router modules; the rest is judged.

## NET-11 The gateway verifies; the tenancy domain owns identity

**Principle.** The gateway verifies credentials and asks the tenancy
manager for the principal; tenancy is an ordinary namespace. Nothing
it stores can be presented as a credential, and it keeps no password:
a key, token, or ticket is a SHA-256 digest shown once and looked up
by digest, its entropy the defense. Every path that adds a member to an
org lands through one create, `add_member_to`. Where a system bounds
who may join, the create asks the org's gate once the person is known
to be new to the org; the gate refuses before anything is written, and
its outbox rows ride the add's commit.

**Source.** The Network Layer, Auth: the Gateway Verifies, the Tenancy
Domain Owns.

**Look for.** Where sign-up, invitation, role management, key rotation,
and auth session refresh are implemented (organizations, identities, users,
memberships, teams, credentials, auth sessions, invitations); whether the
gateway holds its own user or token tables; the digests in the tenancy
rules, what the credential tables hold, and the `Issued...View` that
shows a secret once. Every path that adds a member, whether it goes
through the one create, and where a gate on who may join is asked.

**Violation.** Identity logic inside gateway middleware; credential
tables owned by the gateway rather than the tenancy namespace; a
manager that cannot be tested without the HTTP layer; a password
stored in any form; a key, token, or ticket stored in the clear, or
looked up by anything but its digest. A path that adds
a member around the one create, so the gate is never asked; a gate
asked before the person is known to be new to the org, so a repeated
add is refused or counted again; a refusal that comes after a row is
written; a gate's rows written in a commit of their own.

**Severity.** high

## NET-12 Intra-service traffic needs no TLS, outbound trusts the OS

**Principle.** Service-to-service calls need no TLS on the private
network, and that rests on the network being private: services and
workers in private subnets, security groups that admit only the
system's own processes, only the gateway with a public address, all
in Terraform. Managed backends that require TLS get a connection
string; outbound TLS verification uses the operating system's trust
store.

**Source.** The Network Layer, Intra-Service Communication.

**Look for.** The subnet and security-group declarations for services,
workers, and the database, and which of them carries a public
address; whether a runtime that offers mutual TLS at no cost has it
on; certificate handling in service impls; how HTTP clients are
constructed and whether a bundled certificate store stands in for the
system's.

**Violation.** A service, a worker, or a database with a public
address, which is an exposure and not a convention slip, or a security
group open past the system's own processes; an HTTP client pinned
to a bundled CA set so a corporate proxy or private CA fails; TLS
configured per component instead of once at boot.

**Severity.** medium

## NET-13 Wire types are curated, immutable, and hand-written

**Principle.** Wire types are hand-written on two bases, a frozen
`View` and a `RequestBody` that forbids unknown fields; names end in
`View`, `Request`, or `Issued...View`. Lists return a bare list with a
clamped limit; a list that outgrows the clamp pages by an opaque
cursor, a stream by `after_seq`, nothing by an offset.

**Source.** The Network Layer, Public Types.

**Look for.** The `types/` modules and their base classes (`View`
built from attributes); whether entities are returned directly from
routers; naming of request and response classes; list endpoints,
their paging parameters, and the page envelope (`items`,
`next_cursor`) over the list's own order; what changes within a
version is NET-23.

**Violation.** An OM entity serialized straight onto the wire; a
mutable view; a request body that silently ignores unknown keys; a
list endpoint without a clamped limit; a list that can outgrow its
clamp with no cursor; a cursor that is not opaque to the client; offset
paging anywhere.

**Severity.** medium

**Check.** `arch-check` decides the two bases, a bare model in `types/`,
an OM entity as a response, and an offset parameter; the rest is judged.

## NET-14 The OpenAPI documents are emitted, committed, and diffed

**Principle.** The running app emits each namespace's OpenAPI document;
the documents are committed, and CI regenerates them and fails on a
change or a new file, so a change to the API surface shows in the
documents in the same pull request.

**Source.** The Network Layer, From OM to Wire.

**Look for.** The committed documents and the make target that
regenerates them; the CI job that compares, and whether it sees a file
git does not track yet; whether a document is authored by hand
anywhere.

**Violation.** A view changed without the committed documents changing;
a hand-maintained schema file next to the code; no CI check on the
documents, or one `git diff` alone makes, which a namespace's first
document slips past.

**Severity.** medium

**Check.** `arch-check` decides the make target and the CI's test of
`git status --porcelain`; the rest is judged.

## NET-15 One client per language per service

**Principle.** A service is accessed in exactly one way, so each
language has one client for it, in one place under `clients/`, built
from the committed OpenAPI documents: one TypeScript client package every
browser app imports, and one typed client package for Python consumers.

**Source.** The Network Layer, Clients Live in One Place.

**Look for.** How many places in a language construct calls to a
service; whether a consumer built its own client instead of importing
the shared one; whether the client is derived from the committed
documents.

**Violation.** Two clients for the same service in one language; a
consumer hand-rolling HTTP calls to a service that has a client; a
client built from anything other than the committed document.

**Severity.** medium

**Shape.** `scaffold/acme_root/clients/typescript` and
`scaffold/acme_root/clients/python`

## NET-16 Pushes travel on the bus and are filtered at the socket

**Principle.** Every process holding sockets subscribes to the topics
its clients care about; a producer publishes once; each socket handler
filters by tenant and by the streams its client subscribed, never by
kind within a stream (NET-30). A routing store
mapping user to instance replaces the broadcast only when the replica
count grows past what broadcast affords.

**Source.** The Network Layer, Realtime at the Edge.

**Look for.** How a push reaches the process with the right socket;
whether producers look anything up before publishing; the filtering in
socket handlers.

**Violation.** A producer that must know which replica holds a user; a
routing store kept in sync by hand with a handful of replicas; a
socket handler that forwards events from other tenants, ignores the
streams its client subscribed, or filters by kind within one.

**Severity.** high

## NET-17 The socket is a hint; storage is the truth

**Principle.** Each socket has one bounded send buffer with two lanes.
Control frames are sent first, and a burst drops the oldest stream
frame, never a control frame. Every push is also a record, and a
reconnecting client asks for everything after the last contiguous
sequence it saw. The first frame and every pong carry the head `seq`.

**Source.** The Network Layer, Realtime at the Edge.

**Look for.** The two lanes of the send buffer, its drainer task, and
which lane a burst evicts from; the control lane's own bound in
settings, and whether the revocation close and the transport keepalive
stay outside the buffer; the reconnect path, its `after_seq`, and the
sequence the client keeps as its cursor.

**Violation.** A control frame evicted by a burst of hints, so the
pong that reports the gap is the frame that was dropped; one lane for
everything, or a control lane with no bound of its own; a push that
exists only as a frame; a client that tracks the last frame seen
instead of the last contiguous one, so a dropped frame is skipped for
good.

**Severity.** medium

## NET-18 Inbound socket traffic is subscribe, unsubscribe, and ping

**Principle.** Commands travel over REST, where they get the error
envelope, the rate limit, and the idempotency key; the socket carries
only subscription management and keepalives inbound.

**Source.** The Network Layer, Realtime at the Edge.

**Look for.** The set of inbound message types the socket handler
accepts; whether any mutation is performed from a socket frame.

**Violation.** A create or update issued over the socket; a socket
message type that bypasses authorization or rate limiting a REST route
would apply.

**Severity.** medium

## NET-19 Waiting is the client's choice; the server answers the same way

**Principle.** The choice between waiting and not waiting is made per
operation at the client; a long operation returns an acknowledgement
with an id and completes with a push, and the server produces
responses and notifications the same way in both cases.

**Source.** The Network Layer, Wait-for-Response vs Fire-and-Forget.

**Look for.** Endpoints that start long work and what they return;
whether a request blocks for minutes; how a CLI follows an operation
to completion.

**Violation.** A request that holds the connection for the duration of
a long task; two server code paths for the same operation depending on
the caller's patience; a long operation that returns no id to follow.

**Severity.** medium

## NET-20 One realtime channel per app, typed envelopes routed by type

**Principle.** The moment any corner of an app wants a push, the app
earns one persistent bidirectional channel; one provider component
owns it for the whole app; every push rides it as a typed envelope
parsed by a discriminated union on `type`, and a new kind of push is a
new envelope type, not a new connection. A notice, a record the person
is told about, is handed over once, as the cursor passes it: a push at
once, a replay's notices together when it ends however it ends, and
nothing once the channel stops.

**Source.** Apps, Push-First Apps; Client App Architecture, Realtime:
One Channel per App.

**Look for.** The number of sockets or streams an app opens and which
component owns them; how envelopes are discriminated; whether a
feature added its own transport for updates; polling that runs while
the channel is up; where a notice is told, live, after a replay's
pages, after a failed read, and after a stop.

**Violation.** A second WebSocket or stream for one feature; a second
component that opens its own socket; a polling endpoint or a poll on a
timer used while the channel is up; envelopes without a type field or
routed by ad hoc inspection. A poll of what no push names, since its
change is no change event the system records, is not one: the flags snapshot
(DEL-52) is such a poll. A notice hidden by a replay's collapse to the
last record of each entity, dropped when a later page fails, or told
twice, by the route and by its hand-over (one handed over after a
switch is DEL-40).

**Severity.** medium

**Shape.** `scaffold/acme_root/apps/portal/src/realtime`

## NET-21 The channel degrades and its timeouts are pinned

**Principle.** The client reconnects with exponential backoff, and
after more than one failed cycle shows a banner and polls slowly until
the socket returns; the ping interval and the load balancer idle
timeout live in one shared file that both a server test and a client
test assert against.

**Source.** Apps, Push-First Apps.

**Look for.** The reconnect logic and its backoff; the fallback
behavior when the socket stays down; where keepalive and idle timeout
values are defined and which tests read them.

**Violation.** Immediate tight reconnect loops; a client that shows
stale data silently when the socket is gone; a ping interval and an
idle timeout defined in two places that can drift in separate changes.

**Severity.** medium

## NET-22 The change event row and its per-tenant seq

**Principle.** The record behind every push is a `ChangeEvent` in the
`activity` role, appended by one named atomic method that assigns
`seq`, per tenant and gapless above the tenant's floor, from a cursor
row updated and returned inside the append's transaction, never from
`MAX(seq) + 1` with a retry. A manager records one change event per write
through the outbox. The trim deletes the oldest run past the retention
and moves the floor in the same transaction; a read below the floor is
`410 stream_truncated`, naming the floor and the head.

**Source.** The Network Layer, Realtime at the Edge.

**Look for.** The `ChangeEvent` type (`Identifiable` plus `org_id`, `seq`,
`kind`, `target_id`, `actor_id`, the request id, the app, a typed
payload) and its table's role; the audit kinds, which ride the same
type; the append method, the cursor row it locks, and where the head
`seq` the pong carries is read from; the trim, the floor on the cursor
row, and the `after_seq` read that compares with it. (Whether the
change event row rides an outbox row of the core write is STO-20.)

**Violation.** `seq` minted in Python, global across tenants, or with
gaps above the floor; `MAX(seq) + 1` computed in the append and retried
on the collision; a change event table in the `core` role; a change
event with no `actor_id`, request id, or app; an audit entry of a type
or a table of its own while audit has no reader of its own and no
retention longer than the stream's (OM-16); a trim that deletes
without moving the floor, or moves it in another transaction; a read
below the floor answered with a page, or a client that asks the same
read again instead of reading afresh and going on from the head; code
that reads `seq` as the order of core writes.

**Severity.** medium

## NET-23 Wire and payload changes are additive within a version

**Principle.** Inside `/v1` a view only gains fields and a request only
gains optional ones; a removal or a rename is a new prefix. A reader
ignores unknown fields. A wire-only payload or an envelope gains only
optional, defaulted fields, so both ends roll out in either order; a
stored payload is STO-25. Every process ships from one commit, so a new
request field is accepted one release before an app sends it.

**Source.** The Network Layer, Public Types.

**Look for.** The diff of every `types/` module, topic payload class,
and envelope against the committed OpenAPI documents; the model config
of payload and envelope bases; whether a consumer fails
on an unknown field; whether a field added to a payload has a default,
since a new reader in front of an old writer holds only then; the
release in which an app first sends a request field, since a request
forbids what it does not know.

**Violation.** A field removed or renamed on a view, or a required
field added to a request, under the same prefix; an envelope consumer
that rejects an unknown field, so producer and consumer must deploy
together (the topic payload base's own config is ASY-09); a required
field added to a topic payload or an envelope, so an old producer's
message fails to parse; an app that sends
a new request field in the release that first accepts it.

**Severity.** medium

## NET-24 The pending marker's attempt id fences finish and release

**Principle.** The pending marker carries the request digest, the
create's id, and an `attempt_id`. The lease runs from the attempt id,
a `uuid_v7`, never from the marker's age; an attempt past it is taken
over by a conditional write stamping a new attempt id, and rerun on the
marker's id. `finish`, the release, and a rerun's re-mint are
conditional on the attempt id.

**Source.** The Network Layer, The Gateway (Edge idempotency).

**Look for.** The marker row and what `begin` writes on it; the
take-over statement, what it compares, which markers it takes
(abandoned by a crash, or held by an attempt still running past its
lease), and what it measures the lease against; the `WHERE` of
`finish`, of the release, and of a rerun's re-mint, and what the
release clears (the attempt) and keeps (the digest and the id); what
the losing attempt's `finish` returns, since it can neither finish the
marker with its own outcome nor release the one the retry holds.

**Violation.** A marker with no attempt id, so two attempts can
finish it; a lease measured from the marker's age, so a marker handed
on once is takeable again at once and two attempts run side by side;
a take-over that overwrites the marker without a condition;
a `finish` or a release that matches on the key alone; a release that
deletes the marker or clears its digest or id, so the retry after a
failure creates a second row; a rerun that mints a new id instead of
using the marker's; a losing attempt that is not refused like a worker
whose lease has passed; a key presented with another digest that is
replayed or rerun instead of refused; a retry's `begin` under a live
lease that reruns the request instead of answering `Conflict`.

**Severity.** high

## NET-25 A create that issues a secret re-mints it on the rerun

**Principle.** A create that issues a secret stores it as a digest and
shows it once, so the row as stored is not enough on a rerun: the
rerun finds the row, re-mints the secret in the same named atomic
write, guarded by the attempt the marker holds (NET-24), and returns a
fresh `Issued...View` with the same id.

**Source.** The Business Layer, Shape of an Operation; The Network
Layer, The Gateway (Edge idempotency).

**Look for.** The create of every entity that issues a secret (an API
key, an auth session token, a socket ticket) and what it does when the
insert reports an existing id; the atomic method that re-mints and
what its statement is conditional on. A
rerun is a retry whose marker holds no outcome; a replay, whose
marker holds one, is NET-31.

**Violation.** A rerun that returns the stored row with no secret, so
the client holds an id and nothing to present; a rerun that inserts a
second row under a new id; a re-mint written in a second statement
after the read; a re-mint with no guard on the attempt, so an attempt
whose lease a retry took over overwrites the digest of the secret that
retry returned and the client holds a credential that no longer
verifies; an `Issued...View` whose id differs between the first
run and the rerun.

**Severity.** high

## NET-26 Every outbound call carries a timeout from settings

**Principle.** Every outbound call carries a timeout from settings,
one per client, and no call goes out without one. The gateway bounds a
request with a deadline, a storage impl's serving statement carries
one too, and the lease that bounds a work handler is ASY-17, so nothing
a process waits on is unbounded. A migration's connection carries a
lock bound instead of a statement deadline (STO-35).

**Source.** The Network Layer, Clients Live in One Place; The Storage
Layer, A Storage Impl.

**Look for.** The construction of every transport client, in Python
and in TypeScript; the settings field it reads; any call site that
builds a request outside the client; the request deadline setting and
the middleware or dependency that applies it to every route; the
statement deadline the storage impls set and the settings field behind
it.

**Violation.** A client constructed with no timeout, or with a library
default nothing in settings names; a timeout hard-coded in the client
instead of read from settings; a per-call override that disables it; a
`fetch` or an `httpx` call outside the client with no deadline; a
request path with no deadline, so a slow handler holds a server slot
for good; a serving statement issued with no deadline, so a query
that hangs holds its connection until the engine gives up.

**Severity.** medium

## NET-27 A service-to-service call carries a short-lived internal credential

**Principle.** A service-to-service call carries a short-lived token
the caller mints with the internal signing key. It names the
principal, the tenant, the request id, the callee as its audience, the
key's id, and an expiry minutes out. The signing key is a process
credential: the runtime injects it at start, like the database URL,
and it is never read through the tenant capability. The callee refuses
a token meant for another service and rebuilds the context from it; no
service trusts a bare header.

**Source.** The Network Layer, Intra-Service Communication.

**Look for.** The `internal` credential kind, who mints it, what the
token names, where the signing key comes from, and how the callee
rebuilds a context from it; the audience check and the key lookup by
id on the callee; the remote impl of every service interface.

**Violation.** A callee that trusts a tenant or user id in a header
from a peer service; an internal token with no expiry; a signing key
read through the tenant capability, or written into a settings file
instead of injected at start; a token with
no audience, or a callee that accepts one meant for another service; a
token with no key id, so a key cannot rotate without an outage; a peer
call that reaches a router without the gateway's dependencies.

**Severity.** high

## NET-28 The request id is accepted as a UUID or minted at the edge

**Principle.** The gateway accepts an inbound `x-request-id` only when
it parses as a UUID, and otherwise mints one. It stamps the id on the
context, echoes it in the response header, and attaches it to the log
context and the trace span.

**Source.** The Network Layer, The Gateway.

**Look for.** The request-id middleware, how it parses an inbound
header, and what it writes to the context, the response, the log
context, and the span; whether the socket route gets the same
treatment.

**Violation.** An inbound header taken as any string, so a caller
writes free text into every log line and span; a response without the
`x-request-id` header, or a span without the request id; a request id
minted below the gateway or read from the header by a router, or a
socket whose context carries none.

**Severity.** medium

**Shape.**
`scaffold/acme_root/services/api/src/acme/services/api/gateway/observability.py`

## NET-29 The data tier splits by role, never by service

**Principle.** The independence of services is of the process, not of
the data: every service runs the same OM against the same database
roles, and the schema timeline stays with the OM, so the data tier
splits by role, never by service.

**Source.** The Network Layer, Web Services as Scalability Units; The
Storage Layer, Database Roles.

**Look for.** Which database URLs and schemas each service's settings
name; whether a table's role comes from the OM's role map or is implied
by the service that writes it. (The shape of a migration is STO-18.)

**Violation.** A database or a schema per service; a table class or a
migration under a service or a worker; a table owned by a service rather
than a role; two services that read one role from two databases.

**Severity.** medium

**Check.** `arch-check` decides a table class or a migration under a
service or a worker; the rest is judged.

## NET-30 The stream is a stream of hints, whole per tenant

**Principle.** Contiguity is per tenant, so the stream travels whole
and a client filters by kind after ordering, never before. A frame and
a replayed record carry the identity of the change and no field of the
entity but its compare-and-set `version`, which lets a client that
holds it skip the read; the client reads the entity through the
authorized read, so the hint is metadata every member of the tenant
may see.

**Source.** The Network Layer, Realtime at the Edge.

**Look for.** Whether the stream topic filters by kind before the
client; what a frame and a replayed record carry (`seq`, `kind`,
`target_id`, `actor_id`, and `version` where the entity has one); how
a client obtains the entity after a hint;
whether a product where existence itself is restricted keeps one
stream per visibility scope, with a cursor per stream.

**Violation.** A server-side filter by kind on the sequenced stream,
so a legitimate gap reads as a loss; an entity field other than its
`version` on a frame or in the replay, so the stream leaks what the
read would have refused; a
consumer that rebuilds a record's state from events.

**Severity.** high

## NET-31 A replay of a create that issued a secret carries no secret

**Principle.** The outcome the marker stores for a create that issued
a secret is the view with the secret absent, so a replay answers with
the row and no secret and says so in its header. The secret exists in
one place, as a digest; a client that lost the first response revokes
the key and issues another.

**Source.** The Business Layer, Shape of an Operation; The Network
Layer, The Gateway (Edge idempotency).

**Look for.** What `finish` stores for a create that issued a secret;
what the replay returns and which header marks the absent secret;
every place a secret in the clear could land (the marker, a cache, a
log line).

**Violation.** A stored outcome that carries the secret in the clear,
so the marker is a second copy; a replay that re-mints the secret, so
a retry of a delivered response mints a credential nobody asked for; a
replay with no header saying the secret is absent.

**Severity.** high

## NET-32 A process bounds what it has in flight and refuses past it

**Principle.** A process bounds what it has in flight in a budget per
lane, reads apart from writes, each named in settings, and refuses past
any at once, in the unavailable shape. Health, readiness, and metrics
stay outside every lane. It is not the rate limit beside it: that is
per-subject fairness and fails open.

**Source.** The Network Layer, The Gateway (Rate limits, Admission).

**Look for.** The middleware or dependency that counts what is in
flight, which requests it counts against which budget, and the settings
fields behind them; what a refusal answers with, and which routes are
exempt; the rate-limit dependency beside it and how the two are told
apart.

**Violation.** One budget for reads and writes together, so a storm of
replayed reads takes every slot from the commands; a process that
accepts whatever arrives, so load turns into a queue of requests whose
callers have gone; a probe refused by admission; a bound hard-coded
instead of read from settings, or a refusal presented as a 500. (A
holder's call counted in the write lane is NET-37.)

**Severity.** medium

## NET-33 A retry is classified, bounded, and never stacked

**Principle.** Only a failure that can differ on a second attempt is
retried, bounded in count and spaced by a delay that grows and carries
jitter, from settings. Retries do not stack: one layer of the chain
owns them, because a retry under a retry multiplies the load on a
dependency already failing.

**Source.** The Network Layer, Direction of Calls.

**Look for.** The retry wrapper on each remote client and infra impl:
which failures it retries, its count, its backoff, and where all three
come from; every other layer of the same call chain, a worker's
handler included; the client's retry at the edge is outside the count,
since the marker turns it into a replay (NET-09).

**Violation.** A retry on a failure that cannot differ, so a
validation failure or a refusal is sent again; a fixed delay with no
jitter, so every caller returns together; a retry wrapper under
another retry, or a caller that retries what its transport already
retried; a count or a delay hard-coded instead of read from settings.

**Severity.** medium

## NET-34 An issuer key attributes; a declaration of assertions contains

**Principle.** A key per issuer answers who signed, and that is
attribution. Where a system contains an issuer, containment is a
declaration per issuer, configured at the callee, of the tenants and
principals it may assert; the token names no role. The callee verifies
the signature, then refuses a credential that reaches past the
declaration.

**Source.** The Network Layer, Intra-Service Communication.

**Look for.** Where a callee verifies an internal credential (NET-27):
whether it reads a declaration for the issuer that signed before the
gateway rebuilds the context, and where that declaration is
configured.

**Violation.** A key per issuer presented as containment with no
declaration behind it; a declaration the issuer supplies in its own
token, so it widens its own reach; a declaration checked after the
context is rebuilt. (One key shared by processes that are all the
system's own is a decision the guideline makes, not a breach.)

**Severity.** high

## NET-35 A first sign-in opens a deployed environment

**Principle.** A first sign-in is the sign-up, and takes no principal.
It creates the identity, its personal org, and the owner membership in
one commit, and answers as any sign-in does. It is rate-limited and
takes no idempotency key. An address the provider has not verified is
refused, and an address an identity already holds is that person's,
linked to the provider's subject.

**Source.** The Network Layer, Auth: the Gateway Verifies, the Tenancy
Domain Owns; The Business Layer, Operations Without a Principal.

**Look for.** The route that takes the provider's code and the tenancy
transition behind it: its commit, its answer beside a returning
person's, its rate limit, and where it refuses an unverified address.
How a person enters a deployed environment, which carries no seed.

**Violation.** A first sign-in whose writes spread over several
commits, so a failure leaves an identity with no org or an org with no
owner; two first sign-ins of one address that make two identities; an
answer without the memberships, so the client needs a second path into
the exchange; no rate limit; an unverified address admitted; a sign-up
route of its own beside the provider's; a deployed environment no
person can enter.

**Severity.** medium

## NET-36 Each namespace owns its OpenAPI document

**Principle.** Each namespace owns its OpenAPI document, and `common`
holds what every namespace shares. A route is in the document of the
namespace its tag names, and a type in the document of the namespace
whose module defines it; another document names it by a file `$ref`,
so each type is defined once. A namespace's operator routes live in its
own router. Each client's generated types and facade follow, one module
per namespace.

**Source.** The Network Layer, Public Types; The Network Layer, Clients
Live in One Place.

**Look for.** The committed documents and the emitter; each router's
tags and the routes its module holds; where each wire type is defined;
the generated types and the facades of each client, and how an app names
a type.

**Violation.** One document for every namespace; a type defined in two
documents; a router that gathers several namespaces' routes, such as one
`admin` router for the operator plane; a wire type defined outside its
namespace's module; one generated file or one flat facade for every
namespace's types.

**Severity.** medium

**Shape.** `scaffold/acme_root/services/api/src/acme/services/api/openapi.py`
and `scaffold/acme_root/clients/openapi`

## NET-37 A holder's calls are counted apart from its writes

**Principle.** A route whose refusal costs its caller what it holds is
a holder's call: a lease's renewal and its release, a heartbeat, a work
item's result, a report on the work. The system marks it on the route,
and it is counted apart from every other write, in a lane of its own at
admission and in a budget of its own per credential, the budget sized
to the cadence a lease asks for. Both are named in settings and keep a
bound, so a client that renews too often is still refused. Beside each
database pool, a reserve sized in settings serves a holder's call when
the pool has no connection free, and serves nothing else.

**Source.** The Network Layer, The Gateway (A holder's calls).

**Look for.** Each route a holder calls to keep or settle what it holds,
and the mark it carries (`HOLDER_CALL`); the lane admission counts it
in, matched before routing from that mark, and the budget its credential
spends; the reserve its statements may take, chosen by the same mark in
the storage funnel; the settings behind the lane, the budget, and the
reserve.

**Violation.** A renewal or a heartbeat counted in the write lane or
spending the write budget, so a burst of the holder's own output, or a
slowdown that fills the write lane, loses it the lease and its work
mid-run; a holder's call that waits on a pool the writes have filled
with no reserve to take; a reserve any other call can take, so the bulk
work that filled the pool drains it too; a holder's lane or budget with
no bound; the routes listed again beside the middleware, apart from the
mark on the route; a bulk write marked a holder's call.

**Severity.** high

**Shape.**
`scaffold/acme_root/services/api/src/acme/services/api/gateway/admission.py`
and `scaffold/acme_root/services/api/src/acme/services/api/routers/leases.py`

## NET-38 A custodian holds a credential and exposes only what callers use

**Principle.** A custodian is a service split off for authority, not
load. It holds one outside credential whose reach is far wider than its
callers' use, and exposes only the operations they use, through the
typed client they already call. It has no gateway route, takes calls
only under the internal credential (NET-27), acts for the tenant that
credential names, owns no namespace, signs no one in, and forwards no
request as it came. It holds no other outside credential beyond what
every process boots with. It is earned only when the credential can be
neither narrowed at its issuer nor placed (ASY-40) away from a process
that answers the internet or reads untrusted content. It is a recorded
decision.

**Source.** The Network Layer, Custodian Services.

**Look for.** A service whose work is to hold a credential: its routes
at the gateway, the credentials it accepts and is injected with, and
the entities it owns; how each operation picks its tenant, reads the
tenant's account at the provider, and builds its call to the provider;
the decision that records it, and whether the credential could be
narrowed at its issuer or placed instead.

**Violation.** A custodian with a gateway route, or one that accepts a
call under any credential but the internal one, such as a user's token;
one that holds a second outside credential, owns entities, or signs
people in; an operation that passes the caller's path, body, or headers
to the provider with the key attached, so a caller reaches whatever the
key reaches; a tenant taken from an argument rather than the internal
credential, or its account at the provider taken from one rather than
read under that tenant; a custodian with no recorded decision, or one
where a narrowed or a placed credential would do. (What every process
boots with, such as the database login, the internal credential's
verifier, the error tracker's DSN, or the flags provider's key, is no
breach.)

**Severity.** high
