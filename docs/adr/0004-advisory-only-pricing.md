# ADR-0004: Keep recommendations advisory-only

- Status: Accepted for the foundation milestone
- Date: 2026-07-18

## Context

Pricing affects revenue, margin, customers, contracts, regulation, and brand trust. Model and source
errors can remain plausible even when structured. Connecting an early system directly to a commerce
price mutation would turn analytical uncertainty into immediate external harm.

## Decision

The service returns decision support only. Every terminal result includes the current and proposed
price/range, currency, deterministic constraint evaluation, evidence references, uncertainty,
material risks, and `human_approval_required=true`.

No agent receives a commerce write tool. The executive summary cannot alter numeric output. API and
event contracts must not represent a recommendation as approved or applied. Downstream consumers
must preserve the human gate.

The foundation's `approved` run status is a tenant-level acknowledgement only. The service derives
the audit subject as `tenant-api-key:<tenant>` and accepts only an optional caller note; a caller
cannot spoof an approver name. Static API-key authentication still does not prove an individual
human identity. OIDC-backed approval is required for person-level governance, and even
identity-backed approval does not publish a price from this service.

Adding price publication requires a new ADR covering authorization, separation of duties, approval
policy, audit trail, effective dates, rollout limits, customer/legal constraints, idempotency,
reconciliation, monitoring, kill switch, and rollback.

## Consequences

The initial system can be evaluated safely and operators retain accountability. It cannot deliver
fully autonomous pricing or measure autonomous execution benefits. Manual workflow latency is an
intentional safety cost.

## Alternatives considered

- Autonomous publication within constraints: rejected until model/source quality and operational
  controls are proven.
- Silent shadow writes: rejected because a mutation is still a side effect and can leak into
  downstream processes.
- Tenant-level acknowledgement endpoint without commerce mutation: selected for auditability;
  person-level approval identity and commerce integration remain separate bounded contexts.

## Validation

Architecture tests should assert no price-write adapter is registered. Contract tests require the
human-review flag and exact consistency between pricing output and summary. Security review should
inspect downstream integrations for accidental auto-action.
