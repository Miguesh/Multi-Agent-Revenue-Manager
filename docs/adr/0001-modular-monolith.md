# ADR-0001: Begin as a modular monolith

- Status: Accepted for the foundation milestone
- Date: 2026-07-18

## Context

Six specialized agents have distinct responsibilities and should eventually support independent
deployment. Starting with six services would also introduce network contracts, service identity,
queues, deployment pipelines, state ownership, distributed tracing, and incident coverage before
traffic or scaling needs are known.

## Decision

Build one deployable FastAPI application with strict Clean Architecture modules and agent ports.
Agents communicate through versioned Pydantic envelopes and are invoked only by the application
orchestrator. Infrastructure adapters implement model, tool, persistence, and telemetry ports.

PostgreSQL is the initial durable store for run lifecycle, idempotency, and scoped agent memory.
Durable LangGraph node checkpoints and richer audit events are follow-on production controls. Agent
boundaries must pass contract suites that can later be reused against remote implementations.

## Consequences

Benefits:

- atomic local changes and simpler debugging, testing, deployment, and transactions;
- lower operational cost while contracts and workload are still changing; and
- measurements can justify extraction order and transport choice.

Costs and risks:

- agents share a process and deployment failure domain;
- module boundaries require enforcement because the language does not isolate them; and
- resource-heavy agents may contend until worker/concurrency isolation is introduced.

## Alternatives considered

- Six services immediately: rejected because it front-loads distributed-system cost without measured
  benefit.
- One unstructured application module: rejected because it makes future extraction and independent
  testing expensive.
- Serverless function per node: deferred until execution duration, checkpoint, cold-start, and
  provider networking requirements are measured.

## Validation

Add dependency-direction tests, per-agent contract suites, and per-agent latency/resource telemetry.
Revisit when an extraction criterion in `docs/microservices.md` is observed.
