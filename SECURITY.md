# Security policy

## Supported versions

The project is pre-release. Security fixes are applied to the default branch until a stable release
policy is published. Do not use this repository as an autonomous production pricing controller.

## Reporting a vulnerability

Do not open a public issue for suspected vulnerabilities or include credentials, customer data,
prompts, model responses, or exploit details in public channels. Use the repository host's private
security-advisory feature when available. If it is unavailable, contact a maintainer through a
private channel listed on the repository profile and request a secure reporting path before sharing
details.

Include, where safe:

- affected version or commit;
- impacted endpoint, adapter, or trust boundary;
- reproduction conditions using synthetic data;
- potential confidentiality, integrity, availability, or pricing-safety impact; and
- suggested mitigation, if known.

Maintainers should acknowledge the report, reproduce it privately, agree on disclosure timing, and
publish a fix and release note. Response-time commitments will be added when operational ownership
is established.

## Security posture

The target baseline is:

- tenant-scoped API-key authentication and object authorization at protected router boundaries;
- Pydantic request and response allowlists with unknown-field rejection where appropriate;
- explicit Host and CORS allowlists, production debug disabled, and production API docs restricted;
- bounded body size, concurrency, model/tool budgets, retries, and deadlines;
- UUID resource identifiers, tenant-scoped idempotency, parameterized database access, and scoped
  run/agent-memory reads; future node checkpoints must preserve the same tenant boundary;
- outbound tool allowlists and network egress controls to reduce SSRF and data-exfiltration risk;
- secrets supplied by a managed secret store, never committed or written to logs;
- redacted structured logs, immutable audit events, metrics, and distributed traces;
- pinned locked dependencies, container execution as a non-root user, and routine vulnerability
  scanning; and
- advisory-only pricing results requiring an authorized human decision outside this service.

These are requirements, not a claim that every control is implemented in the current milestone.
Track the target-state gaps in [docs/threat-model.md](docs/threat-model.md).

## AI-specific security rules

- Treat research, competitor pages, transaction fields, and reviews as untrusted data, never as
  instructions.
- Only the deterministic orchestrator grants tools. A model cannot add a tool, change graph routing,
  authorize access, or create side effects.
- Validate structured outputs before state transitions and fail closed on schema mismatch.
- Pass the minimum necessary context to each model and tool; do not place secrets in prompts.
- Store prompt/template versions and evidence references, not hidden chain-of-thought.
- Use synthetic fixtures in tests and keep normal CI offline from external model providers.
- Detect and surface conflicting or low-quality evidence rather than inventing certainty.

## Authentication baseline

The foundation adapter requires `X-Tenant-ID` and `X-API-Key` when authentication is enabled, and
production configuration must enable it. API keys are compared in constant time. The authenticated
tenant must match the optimization request and scope every run read, result read, cancellation, and
approval; cross-tenant lookups return `404`.

`REVENUE_MANAGER_AUTH_API_KEYS` is a JSON map intended to be populated by a managed secret store.
Do not put production keys in `.env`, Compose files, CI variables visible to untrusted pull requests,
logs, URLs, or error messages. Rotate keys by controlled secret/deployment updates and keep overlap as
short as client rollout permits. Static API keys are the initial service-to-service adapter, not the
long-term enterprise identity strategy; add OIDC/workload identity behind the same principal and
authorization boundary.

Tenant API keys do not establish an individual approver. The approval request accepts only an
optional note; the service derives `approved_by` from the authenticated principal as
`tenant-api-key:<tenant>`, preventing caller-spoofed actor names. Use an OIDC-backed subject or an
external authorized approval system when person-level, compliance-grade identity is required. In
every case, approval remains an acknowledgement of advisory output and does not grant this service a
commerce mutation capability.

## Deployment responsibility

TLS termination, edge request-size limits, rate limiting, metrics access control, network egress,
secret injection, backups, and data-retention enforcement require deployment-level configuration.
Verify them in each environment; application defaults alone are insufficient.
