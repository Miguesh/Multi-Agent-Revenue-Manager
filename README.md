# Multi-Agent Revenue Manager

[![CI](https://github.com/Miguesh/Multi-Agent-Revenue-Manager/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Miguesh/Multi-Agent-Revenue-Manager/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A production-oriented reference service for generating explainable pricing recommendations with
specialized AI agents. FastAPI exposes the workflow, LangGraph coordinates it, Pydantic defines
every boundary, and PostgreSQL provides durable workflow memory. Recommendations are advisory:
the service never changes a live price or writes to a commerce system.

> Project status: implemented foundation. The repository includes the six-agent deterministic graph,
> typed REST API, tenant API-key isolation, SQL run/agent memory, optional OpenAI Responses adapter,
> migrations, tests, and container/CI assets. Production hardening still requires node checkpointing
> or distributed work claims, edge TLS/rate/body limits, OIDC actor identity, approved research-tool
> adapters, retention automation, and deployment validation. Live OpenAI behavior has not been
> validated.

## Agent workflow

```mermaid
flowchart LR
    Client["API client"] --> API["FastAPI"]
    API --> Graph["LangGraph orchestrator"]
    Graph --> Market["Market research"]
    Graph --> Competitor["Competitor analysis"]
    Graph --> Demand["Demand analysis"]
    Graph --> Review["Review analysis"]
    Market --> Pricing["Pricing recommendation"]
    Competitor --> Pricing
    Demand --> Pricing
    Review --> Pricing
    Pricing --> Executive["Executive summary"]
    Graph --> Store["PostgreSQL runs and agent memory"]
    Executive --> API
```

The four evidence agents run from the same immutable request context. The orchestrator then joins
their typed results, validates completeness, invokes the pricing agent, and finally produces an
executive summary. The graph topology--not an LLM--decides which agents run and in what order.

## Technology

- Python 3.12+, FastAPI, Pydantic v2
- LangGraph with deterministic graph topology; durable node checkpointing is a production-hardening
  milestone
- OpenAI Responses API with schema-constrained outputs
- PostgreSQL for workflow state and audit metadata
- `uv` for locked dependencies and task execution
- Docker/Compose, pytest, Ruff, mypy, structured logging, and Prometheus metrics

## Quick start with `uv`

Prerequisites: Python 3.12 or 3.13, [`uv`](https://docs.astral.sh/uv/), and a PostgreSQL instance.

```bash
cp .env.example .env
uv sync --locked
uv run alembic upgrade head
uv run uvicorn revenue_manager.main:app --reload --host 127.0.0.1 --port 8000
```

On PowerShell, use `Copy-Item .env.example .env` instead of `cp`.

Set `REVENUE_MANAGER_OPENAI_API_KEY` in `.env` only when intentionally running model enhancement.
The deterministic analytical path does not require network access or an OpenAI credential.
Interactive API docs are expected at `http://127.0.0.1:8000/docs` in local development only.

## Quick start with Docker

```bash
cp .env.example .env
docker compose up --build
```

Compose starts the API at `http://localhost:8000` and PostgreSQL on the internal Compose network.
The sample credentials in `compose.yaml` are for local development only.

## API workflow

The intended asynchronous REST contract is:

1. `POST /v1/optimizations` validates an optimization brief and returns `202 Accepted` with a
   generated `run_id`.
2. `GET /v1/optimizations/{run_id}` returns the durable run record and lifecycle status.
3. `GET /v1/optimizations/{run_id}/result` returns the typed result after it is available.
4. `POST /v1/optimizations/{run_id}/cancel` requests cancellation; the human-review lifecycle may
   expose `POST /v1/optimizations/{run_id}/approve`. Approval records acknowledgement only; it does
   not publish a price.
5. `GET /v1/agents` describes the registered capabilities and their contracts.
6. `GET /health/live` reports process liveness; `GET /health/ready` verifies required dependencies.
7. `GET /metrics` exposes service metrics for an internal scraper and should not be public.

Example request:

```bash
curl --request POST http://localhost:8000/v1/optimizations \
  --header "Content-Type: application/json" \
  --header "X-Tenant-ID: demo-retail-tenant" \
  --header "X-API-Key: local-development-key-change-me" \
  --header "Idempotency-Key: demo-2026-07-18" \
  --data @examples/optimization_request.json
```

The canonical sample is [examples/optimization_request.json](examples/optimization_request.json).
API semantics and example responses are documented in [docs/api.md](docs/api.md).

## Configuration

Configuration is loaded from environment variables and validated once at startup. Never commit a
real secret. Important variables include:

| Variable | Purpose | Local default |
| --- | --- | --- |
| `REVENUE_MANAGER_ENVIRONMENT` | `development`, `test`, `staging`, or `production` | `development` |
| `REVENUE_MANAGER_DOCS_ENABLED` | Enables local OpenAPI/docs; production requires `false` | `true` |
| `REVENUE_MANAGER_HOST` / `REVENUE_MANAGER_PORT` | ASGI bind address and port | `0.0.0.0` / `8000` |
| `REVENUE_MANAGER_LOG_LEVEL` / `REVENUE_MANAGER_LOG_FORMAT` | Logging threshold and renderer | `INFO` / `json` |
| `REVENUE_MANAGER_DATABASE_URL` | Async SQLAlchemy database URL | local PostgreSQL in `.env.example` |
| `REVENUE_MANAGER_AUTO_CREATE_SCHEMA` | Development-only schema convenience; false with migrations | `false` in the template |
| `REVENUE_MANAGER_OPENAI_API_KEY` | Credential for optional model enhancement | unset |
| `REVENUE_MANAGER_OPENAI_MODEL` | Model alias selected by configuration | `gpt-5.6-sol` |
| `REVENUE_MANAGER_OPENAI_TIMEOUT_SECONDS` | Per-call timeout | `90` |
| `REVENUE_MANAGER_OPENAI_MAX_RETRIES` | SDK retry cap | `2` |
| `REVENUE_MANAGER_OPENAI_MAX_OUTPUT_TOKENS` | Per-call generated-token ceiling | `2000` |
| `REVENUE_MANAGER_MAX_CONCURRENT_RUNS` | Process-local run concurrency bound | `4` |
| `REVENUE_MANAGER_MAX_QUEUED_RUNS` | Bounded process-local backlog | `100` |
| `REVENUE_MANAGER_CORS_ORIGINS` | JSON browser-origin allowlist; empty disables CORS | `[]` |
| `REVENUE_MANAGER_TRUSTED_HOSTS` | JSON Host-header allowlist | local hostnames |
| `REVENUE_MANAGER_AUTH_ENABLED` | Enables tenant-scoped API-key authentication; required in staging/production | `true` in the template |
| `REVENUE_MANAGER_AUTH_API_KEYS` | JSON map of unpadded tenant IDs to nonblank secrets; deployed secrets require at least 16 characters | development placeholder |
| `REVENUE_MANAGER_AGENT_EXECUTION_MODE` | `deterministic` or explicitly enabled `openai` enhancement | `deterministic` |
| `REVENUE_MANAGER_METRICS_ENABLED` | Exposes internal metrics; public production API requires `false` | `true` |

See [.env.example](.env.example) for the full development template. Production secrets belong in a
managed secret store, not an environment file checked into source control.

The initial authentication adapter uses `X-Tenant-ID` and `X-API-Key`. The request body's
`tenant_id` must match the authenticated header, and cross-tenant resource lookups return `404`.
This is suitable for service-to-service foundation work when keys are injected and rotated securely;
enterprise OIDC/workload identity is the intended future adapter.

The approval body accepts only an optional note. The service derives the audit subject from the
authenticated principal (`tenant-api-key:<tenant>` for this adapter), so callers cannot claim an
arbitrary approver. A tenant key still proves tenant membership rather than an individual human;
OIDC-backed actor identity is the production extension for person-level approval.

## Architecture and engineering rules

The first deployment is a modular monolith with Clean Architecture boundaries:

- `domain` contains pricing concepts and policies with no framework imports.
- `application` contains use cases, ports, and agent contracts.
- `agents` and `orchestration` contain typed capabilities and the deterministic graph.
- `adapters` implements OpenAI, SQL persistence, and six typed deterministic read-only tools.
  Approved external research adapters are a future extension; metrics and HTTP telemetry currently
  live at the interface boundary.
- `interfaces` owns FastAPI request/response mapping; `bootstrap.py` wires dependencies.

Agents communicate only through versioned Pydantic contracts. They do not import one another or
invoke infrastructure directly; the application orchestrator injects ports. These boundaries make
each agent extractable into a service without redesigning its domain contract.

Read next:

- [Architecture and boundaries](docs/architecture.md)
- [Agent contracts, memory, tools, and outputs](docs/agents.md)
- [Operations and incident runbook](docs/operations.md)
- [Microservice extraction path](docs/microservices.md)
- [Security policy](SECURITY.md) and [initial threat considerations](docs/threat-model.md)
- [Architecture decision records](docs/adr/)

## Quality checks

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
docker build --tag multi-agent-revenue-manager:local .
```

Tests that call external systems must be explicitly marked `live` and are excluded from the normal
CI path unless credentials and approval are provided. Unit and contract tests use deterministic
fakes for model and tool ports.

After supplying a development-only key, run the opt-in provider smoke test with:

```bash
uv run pytest -m live tests/live/test_openai_live.py -s
```

The test makes one schema-constrained Responses API call with storage disabled. It is skipped when
`REVENUE_MANAGER_OPENAI_API_KEY` is absent.

## Contributing

Work milestone by milestone, explain architecture decisions before implementing them, and preserve
dependency direction. See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md).

## Safety

Pricing output is decision support. It must include evidence, uncertainty, constraints, and a human
review requirement. Do not connect the service directly to a production price-write endpoint
without a new, explicitly reviewed ADR, authorization design, audit trail, rollback mechanism, and
business approval workflow.

## License and example data

The original code, documentation, and [synthetic optimization request](examples/optimization_request.json)
are available under the [MIT License](LICENSE). Dependencies and provider services retain their
own terms.
