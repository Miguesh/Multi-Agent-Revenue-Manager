# ADR-0002: Keep orchestration deterministic

- Status: Accepted for the foundation milestone
- Date: 2026-07-18

## Context

An LLM-directed "agent chat" can choose unexpected routes, loop, grant itself tools, hide partial
failure, and make replay/evaluation difficult. Revenue recommendations require predictable evidence
collection, hard constraint enforcement, and an auditable terminal result.

## Decision

Use a compiled LangGraph topology controlled by application code:

1. validate and normalize the brief;
2. fan out market, competitor, demand, and review analysis into separate typed state keys;
3. join through explicit reducers and evidence-completeness policy;
4. run deterministic constraint calculations and the pricing recommendation node;
5. generate a consistency-checked executive summary; and
6. persist the terminal advisory result.

Models may produce typed analysis within a node. They may not name graph destinations, create tool
permissions, decide authorization, or perform side effects. Conditional edges depend only on closed,
machine-validated status values.

## Consequences

The workflow is replayable, observable, and testable with fakes; concurrency and degradation policy
are visible. Novel dynamic collaboration is constrained, and new routes require code, tests, and
review. That trade-off is appropriate for integrity-critical pricing support.

## Alternatives considered

- Free-form supervisor agent: rejected because control flow and tool grants become non-deterministic.
- Sequential pipeline: rejected because independent evidence collection benefits from bounded
  parallelism.
- External workflow engine immediately: deferred until operational requirements exceed the current
  durable run rows/full-run replay and the planned checkpointer/dispatcher abstractions.

## Validation

Test graph topology, reducers, restart-driven full-run replay, retry budgets, partial evidence paths,
malicious route-like model text, and deterministic fake replays. Add node-resume tests only when a
checkpointer is implemented. Trace every node transition and reason code.
