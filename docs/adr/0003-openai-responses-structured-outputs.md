# ADR-0003: Isolate OpenAI Responses behind structured-output ports

- Status: Accepted for the foundation milestone
- Date: 2026-07-18

## Context

Free-form model prose is difficult to validate and unsafe as workflow state. Direct SDK use inside
agents couples business logic to one provider and makes deterministic tests, migrations, budgets, and
fallback behavior difficult.

## Decision

Define an application `StructuredModelPort` whose operation accepts a versioned prompt/template,
minimal typed context, a Pydantic output schema, deadline, and token budget. The OpenAI adapter uses
the Responses API and its schema-constrained structured-output capability, then validates the result
again with Pydantic before returning an application envelope.

Provider request/response classes do not cross the adapter. The adapter records model alias,
template/schema version, provider request ID, latency, token usage, status, and redacted errors. It
uses bounded retries only for transient failures and at most one measured repair attempt for invalid
structured output. Normal tests use a deterministic fake.

Live OpenAI calls and exact schema behavior have not been validated by this documentation milestone.
They require an explicitly marked live contract test before production enablement.

## Consequences

Typed outputs simplify graph state, API mapping, testing, and future provider replacement. Schema
conformance prevents malformed structure but does not prove truth, provenance, safety, or pricing
correctness; domain constraints and evidence validation remain mandatory. Some advanced provider
features may remain adapter-specific.

## Alternatives considered

- Parse JSON from free-form chat: rejected due to weaker guarantees and repair complexity.
- Expose the OpenAI client to every agent: rejected due to coupling and inconsistent controls.
- Build a provider-neutral feature superset up front: rejected because it would speculate about
  unneeded providers; the application port stays minimal and provider adapters map explicitly.

## Validation

Contract-test valid, extra-field, truncated, refused, timeout, rate-limit, transient failure, and
schema-invalid responses. Verify secrets/raw prompts do not enter logs and output-token limits are
enforced. Run live tests only with explicit approval and non-production synthetic data.
