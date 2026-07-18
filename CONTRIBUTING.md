# Contributing

Thank you for helping build the Multi-Agent Revenue Manager. Contributions should remain small,
typed, testable, and easy to extract later without prematurely operating six services.

## Development setup

```bash
cp .env.example .env
uv sync --locked
uv run alembic upgrade head
uv run uvicorn revenue_manager.main:app --reload --host 127.0.0.1 --port 8000
```

Use `Copy-Item .env.example .env` on PowerShell. Leave
`REVENUE_MANAGER_OPENAI_API_KEY` unset unless a live provider test is explicitly intended; the
deterministic analytical path does not require it.

## Change process

1. Open or reference a focused issue or milestone.
2. Explain the proposed engineering decision and its alternatives before implementation.
3. Add an ADR under `docs/adr/` when the change affects service boundaries, orchestration,
   persistence ownership, provider strategy, API compatibility, or safety posture.
4. Implement through application ports; do not bypass layer boundaries for convenience.
5. Add tests at the lowest useful level and update public contracts and docs.
6. Run the quality checks below and summarize any residual risk in the pull request.

## Quality checks

```bash
uv run ruff format .
uv run ruff check .
uv run mypy src tests
uv run pytest
```

The coverage floor is enforced by project configuration. A passing percentage does not replace
failure-mode tests for model parsing, tool timeouts, retries, idempotency, current full-run replay,
and any future checkpoint recovery.

Run integration tests against local PostgreSQL when persistence changes. Tests marked `live` are
never part of the default validation path and must not be enabled in CI with production secrets.

## API and agent compatibility

- Prefer additive contract changes.
- Version breaking REST contracts and agent envelopes deliberately.
- Preserve unknown provider details inside infrastructure adapters.
- Add contract tests before extracting a module into a service.
- Use idempotency keys for client retries and stable UUIDs for externally visible resources.

## Pull request checklist

- [ ] The engineering decision and trade-offs are explained.
- [ ] Clean Architecture dependency direction is preserved.
- [ ] Input, output, and error contracts are typed and documented.
- [ ] External calls have deadlines, bounded retries, and deterministic fakes.
- [ ] Tests cover the changed behavior and important failure paths.
- [ ] Logs and fixtures contain no credentials or sensitive payloads.
- [ ] The advisory-only pricing boundary remains intact.
- [ ] Documentation and ADRs are current.

## Commit guidance

Use imperative, scoped commit subjects such as `feat(orchestrator): add evidence join policy` or
`test(demand): cover malformed structured output`. Avoid combining formatting, refactors, and
behavior changes unless they are inseparable.
