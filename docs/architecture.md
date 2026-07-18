# Architecture

Status: implemented foundation architecture with explicit production-hardening gaps. Statements
about future checkpointers, distributed workers, external research tools, or deployment controls are
requirements, not claims about the current runtime.

## Goals and constraints

The system produces evidence-backed, advisory pricing recommendations while demonstrating modern
AI engineering: deterministic orchestration, typed model boundaries, durable state, provider
isolation, failure handling, evaluation, and observability.

The design optimizes for:

- safe iteration in one deployable before operationally expensive service extraction;
- independent agent contracts and infrastructure adapters;
- deterministic replay and testability without external model calls;
- explicit evidence, uncertainty, constraints, and human review; and
- auditability without storing secrets or hidden chain-of-thought.

It does not initially optimize for autonomous price publication, arbitrary model-selected tools,
real-time bidding, or six separately operated services.

### Foundation implementation note

The current foundation persists run lifecycle/idempotency plus tenant-and-product-scoped agent
output memory in SQL. The process-local supervisor requeues interrupted runs and executes the graph
again from its immutable request. LangGraph node-level checkpointing, work leases, and a
transactional outbox are target production-hardening controls described below; they are not yet
implemented and callers must assume at-least-once full-run execution after a crash.

## C4 level 1: system context

```mermaid
flowchart LR
    Analyst["Pricing analyst or approved client"] -->|HTTPS JSON| System["Multi-Agent Revenue Manager"]
    System -->|Structured model requests| OpenAI["OpenAI API"]
    System -->|Read-only queries| Sources["Approved market and business sources"]
    System -->|Advisory result| Analyst
    Operator["Service operator"] -->|Deploy and observe| System
```

Trust boundaries exist at every external edge. Authentication, schema validation, rate limiting,
redaction, and egress allowlists are deployment requirements; the diagram does not assert they are
already implemented.

## C4 level 2: containers

```mermaid
flowchart LR
    Client["API client"] --> API["FastAPI application"]
    API --> Worker["In-process workflow runner"]
    Worker --> DB["PostgreSQL"]
    Worker --> Model["OpenAI adapter"]
    Worker --> Tools["Typed deterministic tools"]
    API --> DB
    API --> Telemetry["Logs metrics traces"]
    Worker --> Telemetry
```

The first deployable is a modular monolith. The workflow runner is an application component in the
same image; it may run in a separate process when execution isolation is required. A production
deployment must not rely on ephemeral FastAPI background tasks for durable work. The accepted run,
request, idempotency record, and terminal status live in PostgreSQL. On process restart, persisted
`pending`/`running` records are requeued and the immutable request is replayed through the full graph.
Node-level resume requires the future checkpointer/lease milestone; it is not a current guarantee.

## C4 level 3: application components

```mermaid
flowchart TD
    Routes["Interfaces: routes and schemas"] --> UseCase["Application: optimization use case"]
    UseCase --> Orchestrator["Application: LangGraph orchestrator"]
    Orchestrator --> Contracts["Application: agent contracts"]
    Orchestrator --> Ports["Application: model tool memory ports"]
    Contracts --> Domain["Domain: pricing policies and value objects"]
    Adapters["Adapters: OpenAI and database"] --> Ports
    Wiring["Composition root"] --> Routes
    Wiring --> UseCase
    Wiring --> Adapters
```

Arrows represent allowed source-code dependencies. Domain code has no dependency on FastAPI,
LangGraph, OpenAI, SQLAlchemy, or Pydantic settings. Pydantic may be used for application boundary
contracts, while domain objects remain framework-neutral where practical.

## Clean Architecture boundaries

| Layer | Owns | Must not own |
| --- | --- | --- |
| Domain | Money/price value objects, constraints, policies, domain errors | HTTP, model prompts, SQL, logging configuration |
| Application | Use cases, graph state, agent interfaces, ports, failure policy | Vendor SDK details, route parsing, ORM models |
| Adapters | OpenAI Responses adapter, SQLAlchemy run/memory stores, deterministic tool implementations, future checkpoints/external tools, telemetry exporters | Business policy or graph routing decisions |
| Interfaces | FastAPI routes, API schemas, authentication dependencies, error mapping | SQL queries, provider calls, pricing calculations |
| Composition | Settings validation and dependency wiring | Business logic |

Cross-layer data is mapped explicitly. Database rows and provider response objects never leak into
REST responses or domain policy methods.

## Deterministic workflow

```mermaid
flowchart TD
    Validate["Validate and normalize request"] --> FanOut["Fan out evidence work"]
    FanOut --> Market["Market research"]
    FanOut --> Competitor["Competitor analysis"]
    FanOut --> Demand["Demand analysis"]
    FanOut --> Review["Review analysis"]
    Market --> Join["Validate evidence join"]
    Competitor --> Join
    Demand --> Join
    Review --> Join
    Join --> Price["Constraint-aware pricing recommendation"]
    Price --> Summary["Executive summary"]
    Summary --> Persist["Persist terminal advisory result"]
```

The graph definition controls routing. Parallel evidence nodes receive the same immutable normalized
brief and write to separate typed state keys. A reducer joins their results without last-write-wins
ambiguity. The pricing node runs only after the join policy establishes which required evidence is
present. The summary node cannot change the numeric recommendation or constraint evaluation.

Conditional edges may respond to closed, machine-validated states such as agent `success`,
`partial`, or `failed`, plus application-classified retryability; they must not execute an arbitrary
route name emitted by a model.

## State and memory

Three scopes are intentionally distinct:

1. Request context is immutable normalized input and identity metadata.
2. Workflow state contains typed agent envelopes and the current graph phase in process. Each agent
   writes a validated output snapshot through `MemoryPort`, but the LangGraph state itself is not
   checkpointed; crash recovery replays the full run.
3. Historical memory contains approved aggregates or prior recommendation outcomes. It is not part
   of the first milestone and requires retention, access-control, and data-quality design before use.

Do not persist chain-of-thought. The foundation persists validated output envelopes plus run/request
and status metadata. Before adding prompt/provider metadata or future checkpoints, define redaction,
retention, tenant deletion, and a measured deletion job; a configured TTL is not enforcement.

## Ports and adapters

Application ports should cover at least:

- `StructuredModelPort`: schema-constrained response generation with timeout and usage metadata;
- `MarketDataTool`, `CompetitorDataTool`, `DemandDataTool`, and `ReviewDataTool`: read-only,
  allowlisted evidence acquisition;
- `PricingPolicy`: deterministic constraint and scenario calculations;
- `RunRepository`, `MemoryPort`, `WorkflowPort`, and `RunServicePort`: current persistence and use-case
  boundaries;
- future `CheckpointStore` and `WorkDispatcher` ports: node resume and distributed run claim/lease
  semantics; and
- `Telemetry`: structured events, metrics, and trace spans.

Every network adapter has a deadline, bounded retry policy, concurrency limit, and deterministic
fake. Provider-specific objects end at the adapter.

## Data ownership and consistency

The current persistence model separates:

- optimization run metadata and lifecycle status;
- idempotency records tied to caller scope and request fingerprint;
- serialized request/result/error envelopes; and
- tenant/product/agent-scoped memory records.

Creating the run row is the durable process-local dispatch intent. Current recovery provides
at-least-once full-run replay, not node resume or distributed claiming. Before multiple workers are
enabled, add leases/claims, a transactional outbox where needed, append-only audit events, and
optional LangGraph checkpoints. Handlers and tools must remain safe under repeated execution.

## Failure policy

- Retry only transient failures, with exponential backoff, jitter, and an overall workflow budget.
- Do not retry schema-invalid model output indefinitely; one constrained repair attempt may be
  allowed and measured.
- Mark the optimization result `partial` when policy permits a recommendation from incomplete
  non-critical evidence; name every missing source in the output.
- Fail closed when constraints, currency, cost, tenant context, or required demand evidence is
  invalid or absent.
- Until a checkpointer exists, treat the full workflow as replayable and make every external call
  idempotent or deduplicated. A future implementation should persist resumable state around
  externally expensive nodes.
- Never silently substitute fabricated evidence.

## Deployment view

The supplied Docker image is multi-stage and runs as a numeric non-root user. Compose is a local
topology with the API and PostgreSQL. Production requires a reverse proxy or gateway, TLS, identity
integration, managed PostgreSQL, secret injection, network policies, backup/restore, and telemetry
collectors. See [operations.md](operations.md).

## Architecture fitness checks

The following should become automated tests:

- domain/application imports do not depend on infrastructure or presentation;
- each graph state key has a deterministic reducer;
- every agent implementation satisfies the same versioned contract suite as its fake;
- API and persisted outputs exclude internal provider objects and sensitive fields;
- provider clients always receive timeouts and tool allowlists;
- all externally visible IDs are UUIDs and tenant-scoped access is tested; and
- no price publication adapter is registered.
