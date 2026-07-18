# Repository instructions for AI contributors

## Mission

Build a production-oriented, advisory-only revenue optimization service through small, reviewable
milestones. Explain architectural decisions before implementation, validate each milestone, and
keep documentation synchronized with behavior.

## Architectural invariants

- Preserve Clean Architecture dependency direction: presentation and infrastructure may depend on
  application/domain abstractions; domain code must not import FastAPI, LangGraph, OpenAI,
  SQLAlchemy, or other adapters.
- Treat every agent as an application component behind a versioned, typed port. Agents must not
  call one another directly; the orchestrator owns ordering, fan-out, joins, retries, and failure
  policy.
- Keep control flow deterministic. Model output may supply analysis, never graph topology, tool
  permissions, authorization decisions, or side effects.
- Use Pydantic v2 models for all API, workflow, tool, persistence-boundary, and agent-output
  contracts. Reject unexpected input fields at externally writable boundaries.
- Keep pricing recommendations advisory-only. No code may write a live price, approve a promotion,
  or invoke a commerce mutation without a separately reviewed ADR and human authorization flow.
- Put external systems behind ports with deterministic fakes. Normal tests and CI must not call
  OpenAI or other live providers.
- Never log secrets, raw authorization headers, complete prompts, full reviews, or commercially
  sensitive payloads. Prefer identifiers, counts, hashes, and redacted summaries.
- Design identifiers, events, and contracts for eventual service extraction, but do not introduce
  distributed infrastructure before a measured need.

## Expected package boundaries

```text
src/revenue_manager/
  domain/          # Entities, value objects, policies, domain errors
  application/     # Use cases, contracts, and ports
  agents/          # Independently testable application-agent implementations
  orchestration/   # LangGraph state, reducers, and deterministic topology
  adapters/        # OpenAI, database, and future external-tool adapters
  interfaces/      # FastAPI schemas, routes, middleware, and error mapping
  bootstrap.py     # Composition root and dependency wiring
```

Names may evolve through an ADR, but dependency direction may not.

## Working agreement

1. Read the relevant ADRs and tests first.
2. State the engineering decision and trade-offs before changing implementation.
3. Make the smallest coherent milestone; do not scaffold unrelated future features.
4. Add or update contract, unit, integration, and documentation coverage in the same change.
5. Run the proportional quality checks and report anything not run.
6. Never claim live-provider validation unless a deliberately marked live test was actually run.

## Required checks

```bash
uv sync --locked
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
docker build --tag multi-agent-revenue-manager:local .
```

Run the Docker build when container or dependency behavior changes. Live tests require explicit
authorization, credentials supplied outside source control, and the `live` marker.

## Definition of done for an agent

- Responsibility and non-responsibilities are documented.
- Input and output schemas are versioned and reject invalid data.
- Allowed tools are injected ports with timeouts, budgets, and deterministic fakes.
- Memory reads/writes are explicit, tenant-scoped, and retention-aware.
- Evidence, confidence, warnings, and failure status are structured--not hidden in prose.
- Unit and contract tests cover success, malformed model output, timeout, retry, and partial failure.
- Logs, metrics, and traces identify the run and agent without exposing sensitive content.

## Security escalation

Stop and flag any change that weakens schema validation, tenant isolation, auth boundaries, secret
handling, tool allowlists, auditability, or the advisory-only constraint. Follow `SECURITY.md` for
private vulnerability reporting.
