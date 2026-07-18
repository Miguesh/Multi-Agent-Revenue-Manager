# Agent contracts

Agents are specialized application components, not free-form personas. Each has a narrow objective,
an injected tool allowlist, explicit memory access, and a versioned Pydantic output. The orchestrator
owns collaboration and failure handling.

## Shared execution envelope

Every agent receives an immutable optimization request plus an execution context containing the run
and request IDs. Tenant, product, evidence, objectives, and constraints remain inside the validated
request rather than being duplicated in framework state. Deadlines and attempt/budget metadata are
carried by the bounded tool executor or remain future remote-agent envelope fields. Every result is
wrapped in an envelope equivalent to:

```json
{
  "schema_version": "1.0",
  "agent": "demand_analysis",
  "status": "partial",
  "confidence": 0.45,
  "summary": "Estimated price elasticity is -1.40 from 7 observations.",
  "evidence": [
    {
      "schema_version": "1.0",
      "evidence_id": "demand_analysis:1",
      "claim": "Observed price and unconstrained demand",
      "value": {"price": 24.99, "units_sold": 113.0},
      "provenance": {
        "schema_version": "1.0",
        "source_id": "request",
        "source_name": "optimization request",
        "source_type": "user_provided",
        "retrieved_at": "2026-07-18T12:00:00Z"
      }
    }
  ],
  "warnings": ["Price explains little of the observed demand variance."],
  "model_enhanced": false,
  "elasticity": -1.4,
  "r_squared": 0.15,
  "baseline_units": 113.0,
  "sample_size": 7,
  "reliable": false
}
```

Valid agent statuses are the closed enum `success`, `partial`, and `failed`. Outputs reject
unexpected fields. Evidence contains a claim, typed value, and `SourceReference` provenance rather
than arbitrary downloaded content. Confidence is calibrated metadata--not a guarantee--and must be
accompanied by limitations. Latency, attempts, and token usage are telemetry associated with the
execution, not fields that a model is trusted to report.

## Memory policy

- Agents may read the immutable request and only the upstream outputs granted by the graph.
- Agents write only their own state key; reducers merge parallel results.
- Validated envelopes are written to tenant/product-scoped SQL memory in the foundation. Durable
  LangGraph node checkpoints and provider-usage persistence are a later hardening milestone.
- Agent scratch computation is ephemeral. Hidden reasoning and chain-of-thought are never persisted.
- Cross-run memory is disabled initially. Future historical features require tenant isolation,
  provenance, retention, deletion, staleness, and outcome-feedback policies.
- A future node-resume implementation must require the same contract version and deterministic input
  fingerprint or fail safely. Current crash recovery re-executes the full graph.

## Tool policy

The foundation registers six typed, deterministic, no-network tools. The orchestrator creates a
filtered executor for each agent from one declaration registry. The executor rejects unknown or
undeclared names, validates Pydantic input/output in strict mode, enforces a deadline, and converts
adapter failures into safe typed errors. Model text cannot create a URL, SQL expression, shell
command, or new tool permission. Tests cover denial, timeout, malformed output, degradation, and
actual invocation of every capability.

Future network tools additionally require result-size/concurrency budgets, destination/redirect
allowlists, source provenance, and explicit live configuration. Default tests and CI never invoke an
external provider.

## Market Research Agent

Responsibilities:

- identify relevant market, category, regional, seasonality, and macro signals;
- distinguish observed facts from hypotheses;
- report source recency, relevance, and disagreement; and
- flag absent or stale market evidence.

Non-responsibilities: competitor offer matching, demand forecasting, final price selection, or
publishing external research verbatim.

Memory: normalized market scope plus its own persisted evidence envelope. No cross-run browsing
history in the initial design.

Implemented tool: `market_signal_aggregator`, which combines validated caller-supplied signals.
Approved search/provider adapters remain future capabilities and may never use model-selected
destinations.

Structured output: shared agent fields plus `trend`, `weighted_impact`, `demand_multiplier`, and
`signal_count`. Richer market factors remain evidence items until the contract is deliberately
versioned.

## Competitor Analysis Agent

Responsibilities:

- normalize like-for-like competitor offers by unit, currency, geography, channel, and timestamp;
- distinguish list price, promotion, availability, shipping, and bundle effects;
- compute the subject's relative position and an observed price band; and
- surface ambiguous product matches.

Non-responsibilities: scraping unapproved sites, bypassing access controls, deciding demand
elasticity, or choosing the recommended price.

Memory: request product identity, approved competitor evidence, match decisions, and a persisted
result. Raw pages are not durable memory.

Implemented tool: `competitor_price_aggregator`, which computes typed descriptive statistics over
validated observations. Provider lookup and product matching remain future adapters.

Structured output: shared agent fields plus `median_price`, `lowest_price`, `highest_price`,
`price_index`, `position`, and `active_promotions`.

## Demand Analysis Agent

Responsibilities:

- validate demand-series quality and identify anomalies or regime changes;
- estimate a baseline and scenario range over the requested horizon;
- estimate elasticity only when evidence supports it; and
- quantify uncertainty and name assumptions.

Non-responsibilities: inventing missing history, interpreting review sentiment, or overriding price
and margin constraints.

Memory: normalized aggregate sales/demand features, model/algorithm version, cutoff time, quality
assessment, and persisted scenarios. Raw customer-level events should remain in their source
system unless separately approved.

Implemented tool: `demand_elasticity_calculator`, which performs deterministic estimation and
quality checks over the supplied aggregate history. Tenant data queries remain future adapters.

Structured output: shared agent fields plus `elasticity`, `r_squared`, `baseline_units`,
`sample_size`, and `reliable`. Warnings carry data-quality limitations.

## Review Analysis Agent

Responsibilities:

- summarize recurring product/service themes and rating trends;
- identify value, quality, availability, and price-sensitivity signals;
- report sample size, recency, language coverage, and likely bias; and
- separate quoted evidence references from generated interpretation.

Non-responsibilities: inferring protected traits, deanonymizing reviewers, treating sentiment as
causal demand evidence, or selecting the price.

Memory: aggregate review metrics, redacted evidence references, topic taxonomy version, and its
validated memory record. Raw personal data and full review text are excluded by default.

Implemented tool: `review_signal_analyzer`, which computes bounded sentiment/themes without
persisting review text in evidence. Retrieval and language adapters remain future capabilities.

Structured output: shared agent fields plus `average_rating`, `sentiment_score`, `review_count`,
`positive_themes`, and `negative_themes`.

## Pricing Recommendation Agent

Responsibilities:

- reconcile validated upstream evidence and explicitly surface conflicts;
- generate bounded price candidates;
- apply deterministic currency, cost, margin, price-change, and business constraints;
- estimate scenario impacts without overstating causality; and
- recommend one advisory price or range with uncertainty and review conditions.

Non-responsibilities: querying new external sources, weakening constraints, publishing a price, or
concealing missing evidence.

Memory: the immutable brief, four evidence envelopes, deterministic calculation inputs/results,
constraint-policy version, and persisted output envelope.

Implemented tool: `pricing_guardrail_validator`; deterministic candidate/scenario domain functions
remain inside the agent. It has no commerce write tool.

Structured output: shared agent fields plus `action`, `current_price`, `recommended_price`, baseline
and forecast units/revenue/contribution, change rates, `guardrails_passed`, evaluated `candidates`,
`guardrails`, and `rationale`. Currency is inherited from the immutable product contract.

## Executive Summary Agent

Responsibilities:

- translate the validated recommendation into concise decision support;
- preserve the exact price, currency, scenarios, constraints, confidence, and dissent;
- prioritize decision drivers, risks, and next actions; and
- state that the output requires authorized human review.

Non-responsibilities: recalculating or changing the price, adding unsupported evidence, calling
external tools, or approving the decision.

Memory: read-only access to the pricing envelope and selected upstream warnings; its summary is the
persisted terminal agent envelope.

Implemented tool: `executive_result_validator`, a deterministic consistency check. No model-selected
or external tools are allowed.

Structured output: shared agent fields plus `headline`, `recommendation`, `key_findings`, `risks`,
`next_actions`, and `guardrails_passed`. Human approval remains mandatory and is also explicit in run
lifecycle state; the summary cannot approve the run.

## Collaboration and disagreement

Agents never resolve disagreement through chat. Each produces an independent typed envelope. The
pricing agent receives all validated evidence and records supporting and countervailing evidence.
The orchestrator enforces minimum evidence and degradation policy. A strong conflict lowers
confidence or blocks the run; it is never averaged away silently.

## Evaluation expectations

Each agent needs contract fixtures for valid, missing, stale, conflicting, malicious, schema-invalid,
timeout, and provider-error cases. End-to-end evaluations should measure constraint compliance,
evidence citation validity, recommendation stability, calibration, latency, token/cost budget, and
human usefulness. Do not use a single model grader as the sole release gate.
