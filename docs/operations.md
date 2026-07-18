# Operations and runbook

Status: runbook for the implemented foundation plus clearly marked production-hardening steps.
Thresholds are initial proposals to validate with load tests and business owners, not established
production SLOs.

The foundation uses a process-local supervisor backed by durable run rows. On restart it requeues
interrupted work and reruns the full graph; it does not yet resume from LangGraph node checkpoints or
use distributed work leases. Checkpoint/lease procedures below are target requirements for the
multi-worker production milestone, not current operator commands.

## Runtime topology

Local Compose runs one application container and PostgreSQL. A production environment should add:

- an authenticated TLS gateway with Host validation, body/rate limits, and trusted proxy settings;
- exactly one workflow-owning application process until distributed claims/leases exist; do not
  horizontally scale the current process-local supervisor;
- after the dispatcher milestone, separate API replicas from durable workers across failure domains;
- managed PostgreSQL with encrypted backups and point-in-time recovery;
- restricted outbound networking for OpenAI and approved data providers only;
- a managed secret store; and
- centralized logs, Prometheus-compatible metrics, and OpenTelemetry collection.

The public production API must set `REVENUE_MANAGER_METRICS_ENABLED=false`. Expose metrics only on a
separate internal/authenticated listener or through a trusted sidecar when that deployment adapter
is added; the local Compose endpoint is a development convenience.

The API readiness check must not become ready until configuration and database migration
compatibility are verified. OpenAI should not be a readiness dependency: provider degradation must
not make health probes generate external traffic or restart healthy application processes.

## Local operation

```bash
cp .env.example .env
docker compose up --build
docker compose ps
docker compose logs --follow app
```

For a host-run process:

```bash
uv sync --locked
uv run alembic upgrade head
uv run uvicorn revenue_manager.main:app --host 127.0.0.1 --port 8000
```

Leave `REVENUE_MANAGER_OPENAI_API_KEY` unset for deterministic local smoke tests unless a live model
enhancement is deliberate. Compose commands are provisional until the application entrypoint and
initial migration are verified together.

## Health semantics

| Probe | Success means | Must not do |
| --- | --- | --- |
| `/health/live` | Process and event loop respond | Query DB, call OpenAI, or perform expensive work |
| `/health/ready` | Config is valid, DB is reachable, schema is compatible, instance accepts work | Call model/tools or mutate data |
| `/metrics` | Internal scraper can read metrics | Expose tenant/product/prompt labels |

A liveness failure permits restart. A readiness failure removes the instance from traffic while
preserving it for diagnosis. Do not restart-loop a process solely because an external model provider
is degraded.

## Structured logging

Emit JSON in deployed environments. Every event should include, when applicable:

- `timestamp`, `level`, `event`, `service`, `version`, `environment`;
- `request_id`, `trace_id`, `run_id`, and a one-way tenant reference;
- `agent`, `workflow_phase`, `attempt`, `outcome`, and `duration_ms`;
- provider/model alias, prompt-template version, schema version, and token counts; and
- stable error code and retryability.

Never log authorization headers, API keys, database URLs, complete prompts, raw model responses,
full reviews, customer-level demand data, or stack traces to clients. Redaction must be tested;
`LOG_REDACT_PAYLOADS=true` is a policy switch, not proof that logging code is safe.

Suggested lifecycle events include `request.accepted`, `run.claimed`, `agent.started`,
`agent.completed`, `agent.failed`, `agent.memory_saved`, `run.partial`, `run.completed`, and
`run.failed`. Add `checkpoint.saved` only with the future checkpointer.

## Metrics

Recommended low-cardinality metrics:

- `http_server_requests_total{route,method,status_class}` and request-duration histogram;
- `optimization_runs_total{status}` and active-run gauge;
- `optimization_run_duration_seconds{status}`;
- `agent_executions_total{agent,status}` and duration histogram;
- `agent_schema_validation_failures_total{agent}`;
- `tool_requests_total{tool,operation,status}` and duration histogram;
- `model_requests_total{model_alias,status}` and duration histogram;
- `model_tokens_total{model_alias,direction}`;
- `workflow_retries_total{component,reason}`;
- `workflow_queue_age_seconds` and claimed-work gauge; and
- future `checkpoint_operations_total{operation,status}` after node checkpointing exists.

Do not label metrics with run ID, tenant ID, product ID, URL, exception message, or prompt. Cost is
derived from versioned pricing metadata outside request handling; if that metadata is unavailable,
report token usage without inventing monetary cost.

## Tracing

Create one trace for an accepted run and child spans for process-local scheduling, graph nodes,
model/tool calls, agent-memory writes, and terminal persistence. A future checkpointer adds its own
span. Link asynchronous work to the accepting HTTP trace rather than assuming continuous parent
context. Span attributes follow the same redaction and cardinality rules as metrics. Do not attach
raw prompts or outputs.

## Initial service indicators

Validate these proposed indicators before committing to objectives:

- API acceptance availability and p95 latency;
- time from acceptance to workflow start;
- p50/p95 terminal workflow latency by execution mode;
- successful or explicitly partial completion rate;
- schema-valid output rate per agent;
- constraint-compliance rate (target must be 100% for returned recommendations);
- full-run replay success after forced termination; add node-resume success only after checkpointing;
- token usage per completed run; and
- evidence freshness/coverage and human override rate.

Correctness and safety indicators take priority over raw completion rate. A recommendation that
violates a hard constraint is an incident, not a success.

## Deployment procedure

The container image is the production deployable because it includes `alembic.ini` and the migration
directory. The Python wheel is useful for testing and library inspection but is not a standalone
deployment bundle.

1. Confirm CI passed against the exact commit and locked dependencies.
2. Build, scan, and identify the image by immutable digest; generate/store an SBOM when release
   tooling is available.
3. Validate environment settings, secret references, outbound allowlists, database capacity, backup
   freshness, and auth configuration.
4. Review backward/forward migration compatibility. Take a recoverable backup before destructive or
   long-running migrations.
5. Apply migrations as a distinct, observable deployment step--not concurrently from every replica.
   The automatic Compose migration is local convenience only.
6. Use a stop-before-start or recreate rollout so exactly one workflow-owning process exists, then
   verify live/ready probes and a synthetic deterministic contract flow. Do not expand replicas
   until atomic claims/leases are implemented.
7. Verify logs, metrics, traces, queue age, schema failures, and error budget.
8. Keep the previous image available and know whether the schema permits application rollback.

Never smoke-test production with an arbitrary live pricing recommendation. Use a synthetic tenant and
fixture whose outputs cannot be acted on.

## Shutdown and workflow recovery

On termination, the current supervisor stops accepting work, waits for a bounded grace period, then
cancels remaining process tasks. Their durable `running` rows are reset to `pending` and the full
graph is replayed on the next process start. There are no distributed claims, leases, or node
checkpoints yet. Terminal writes and external calls must therefore tolerate repeated execution.

Do not manually edit run or agent-memory rows to unstick work. Preserve evidence and use a reviewed
recovery procedure. Add lease-release/node-resume instructions when those controls exist.

## Incident runbooks

### Elevated API errors or readiness failures

1. Separate liveness, readiness, HTTP status class, and route.
2. Check deployment/migration events, DB connectivity/pool saturation, and configuration validation.
3. Remove unhealthy instances from traffic without deleting their logs or state.
4. Roll back the application only if the migration is compatible; otherwise roll forward.
5. Confirm cross-tenant authorization behavior before restoring traffic if auth caused the failure.

### PostgreSQL unavailable or saturated

1. Stop new workflow acceptance or return retryable `503`; do not queue work only in memory.
2. Check connection count, pool wait, locks, storage, replication, and recent queries/migrations.
3. Reduce worker concurrency before increasing pool size; preserve headroom for probes and operators.
4. Restore service, then inspect recovered `pending`/`running` rows, full-run replay, duplicate
   attempts, and terminal result integrity.

### OpenAI or external tool degradation

1. Check provider error codes, latency, timeout, and retry metrics without logging payloads.
2. Enforce the global retry/cost budget; avoid synchronized retry storms.
3. Pause claims or apply the documented degradation policy. Do not fabricate missing evidence.
4. Open the circuit for the failing dependency when thresholds are met and periodically probe safely.
5. Resume gradually and inspect schema-validation and recommendation-quality indicators.

### Stuck or duplicate workflows

1. Compare run `updated_at`/status, process task count, restart recovery logs, and active instances.
2. Confirm only one process owns the local supervisor; multi-replica workers require leases first.
3. Use a controlled restart to replay recoverable rows. Do not edit rows or start concurrent workers.
4. Verify one terminal result remains authoritative and record any duplicate provider spend.

### Schema-validation spike

1. Segment by agent, model alias, prompt-template version, and deployed application version.
2. Stop rollout or revert the prompt/model configuration when correlated.
3. Retain redacted schema error codes and provider request IDs; do not paste raw payloads into tickets.
4. Run offline contract fixtures before resuming. One bounded repair attempt is the maximum default.

### Unsafe or implausible recommendation

1. Treat hard-constraint violation, wrong currency, or unsupported evidence as a high-severity safety
   incident even though the service is advisory.
2. Suspend result delivery for the affected policy/model/template version.
3. Preserve validated inputs, evidence references, versions, calculations, and audit events.
4. Confirm no downstream system acted automatically; notify business owners if decisions may be
   affected.
5. Add a deterministic regression fixture and review constraint evaluation separately from model
   narrative before re-enabling.

### Unexpected token or cost growth

1. Check run volume, retries, prompt size, output caps, evidence payload size, and model configuration.
2. Enforce tenant and global budgets; reject or queue excess work instead of silently overspending.
3. Disable the offending configuration through controlled deployment, not an untracked console edit.
4. Reconcile provider usage with internal token telemetry; state uncertainty in monetary estimates.

### Suspected secret or data exposure

1. Stop further exposure while preserving forensic records; restrict access to affected telemetry.
2. Rotate affected credentials and revoke tokens through the owning provider.
3. Follow `SECURITY.md`; do not copy sensitive evidence into public issues or chat.
4. Determine affected tenants/runs, retention locations, and downstream exports.
5. Fix the source, validate redaction/deletion, and document notification obligations with the owner.

## Backup, restore, and retention

- Back up run metadata, validated results, approval fields, and agent memory according to business
  RPO/RTO. Include audit events/future checkpoints only after those stores exist.
- Test point-in-time restore into an isolated environment; a successful backup job is not a restore test.
- Encrypt backups and restrict restore permissions.
- Add and measure an agent-memory retention/deletion job; the foundation does not yet enforce a TTL.
  Define separate retention before introducing node checkpoints.
- Keep provider request IDs and aggregate usage only as long as operational/legal needs require.
- Validate tenant deletion across run rows, agent memory, logs, traces, and backups; extend it to
  future checkpoint/audit stores.

## Operational ownership gaps

Before production, name the service owner, on-call rotation, identity provider, tenant model, data
classification, SLOs, regions, RPO/RTO, model/provider budgets, retention periods, and approved
research sources. These decisions materially change capacity and threat priorities.
