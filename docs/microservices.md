# Microservice extraction path

The six agents are designed for independent ownership without requiring six services on day one.
The modular monolith establishes real contracts, traffic, latency, failure, and scaling evidence
before adding network boundaries.

## Extraction criteria

Extract an agent only when at least one measured condition justifies the operational cost:

- it needs an independent scaling profile or long-running worker pool;
- its data or network access requires a separate security boundary;
- its release cadence or ownership is independently constrained;
- its runtime/dependency needs conflict with the main service;
- failures need independent isolation; or
- a stable contract has multiple consumers.

Code size or the label "agent" alone is not a reason.

## Readiness checklist

Before extraction, the candidate must have:

- a versioned Pydantic input/output envelope with compatibility fixtures;
- an application port that contains no framework/provider types;
- deterministic fakes and consumer-driven contract tests;
- explicit timeout, retry, idempotency, cancellation, and partial-failure semantics;
- clear tenant identity propagation and service-to-service authorization;
- known data ownership, retention, deletion, and audit requirements;
- logs/metrics/traces with cross-boundary correlation;
- measured payload sizes, throughput, latency, and cost; and
- a rollback plan that permits routing back to the in-process implementation.

## Target topology

This future topology assumes a durable dispatcher and optional node checkpoint store. The foundation
has neither; it persists run rows and replays the full graph after interruption.

```mermaid
flowchart LR
    Client["Approved client"] --> API["Revenue API"]
    API --> Orchestrator["Workflow orchestrator"]
    Orchestrator --> Market["Market service"]
    Orchestrator --> Competitor["Competitor service"]
    Orchestrator --> Demand["Demand service"]
    Orchestrator --> Review["Review service"]
    Orchestrator --> Pricing["Pricing service"]
    Orchestrator --> Summary["Summary service"]
    Orchestrator --> RunStore["Run and checkpoint store"]
    Market --> MarketStore["Market-owned data"]
    Competitor --> CompetitorStore["Competitor-owned data"]
    Demand --> DemandStore["Demand-owned data"]
    Review --> ReviewStore["Review-owned data"]
```

This is a possible end state, not a mandate. The orchestrator remains the control plane; individual
services do not call each other in an implicit agent chat mesh.

## Contract boundary

Use the same logical agent envelope in-process and over the network. A transport adapter maps it to
HTTP/gRPC or a message. Include:

- `contract_name` and `schema_version`;
- `run_id`, `agent_execution_id`, tenant scope, and trace context;
- input fingerprint, evidence cutoff, deadline, and remaining budget;
- idempotency key and attempt number;
- typed payload and validated evidence references; and
- stable status/error codes, usage, and redacted diagnostics.

Do not pass LangGraph internal state, ORM entities, SDK responses, raw credentials, or hidden
reasoning across the boundary.

## Data and transaction boundaries

- Each extracted service owns its private persistence. Other services use its API or events, never
  its tables.
- The future orchestrator owns run lifecycle, any later graph checkpoints, and terminal
  recommendation assembly.
- Use a transactional outbox when a database state change must publish an event.
- Assume at-least-once message delivery; consumers deduplicate by execution/idempotency key.
- Use a lease or visibility timeout for work claims and define poison-message/dead-letter handling.
- Propagate tenant and authorization context explicitly and verify it at every service.

Avoid a shared database disguised as microservices. It prevents independent deployment and turns a
schema migration into a coordinated outage risk.

## Incremental extraction sequence

1. **Stabilize in-process ports.** Run all implementations through contract suites and collect per-
   agent latency, failure, dependency, and resource data.
2. **Add a remote adapter behind a feature flag.** Keep the in-process adapter as rollback. Shadow
   only with synthetic or properly approved data.
3. **Extract the strongest boundary first.** A research adapter with unique egress/security needs or
   a compute-heavy demand worker is usually a clearer candidate than the summary agent; decide from
   measurements.
4. **Introduce service identity and policy.** Add mTLS or signed workload identity, authorization,
   rate/concurrency limits, and network policy before production traffic.
5. **Canary by tenant or run.** Compare contract validity, evidence, latency, cost, and outcome
   consistency; never double-publish side effects.
6. **Transfer data ownership deliberately.** Backfill, dual-read only when necessary, verify, then
   remove the old path. Do not maintain indefinite dual writes.
7. **Retire the local implementation.** Remove it only after rollback windows, SLOs, runbooks, and
   ownership are proven.

Repeat one boundary at a time. Pricing should generally be extracted after evidence contracts and
deterministic policy calculation are stable because it concentrates safety-critical reconciliation.

## Orchestration choices

Start with direct typed calls inside the process. For remote agents:

- request/response transport is simpler when latency is bounded and callers need immediate failure;
- durable messaging is preferable for long-running/retryable work and backpressure; and
- the external REST API can remain asynchronous regardless of the internal transport.

Do not build a broker abstraction before the first extraction. Keep `WorkDispatcher` and agent ports
transport-neutral, then implement the smallest transport supported by measured requirements.

## Operational cost of extraction

Every new service adds deployment, identity, certificates, dashboards, alerts, runbooks, capacity,
schema compatibility, incident ownership, and distributed failure modes. An extraction proposal must
state who owns those obligations and which measured problem it solves.
