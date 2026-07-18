# Initial threat considerations

Status: draft threat model grounded in the implemented foundation. It is not final because deployment
exposure, data classification, provider policy, and identity-provider context still need owner
validation. Existing controls are distinguished from future hardening.

## Assumption-validation check-in

Material assumptions:

- The API uses tenant-scoped `X-Tenant-ID`/`X-API-Key` authentication and will be reachable only
  through a controlled gateway, not anonymously from the public internet.
- Commercial product, cost, demand, competitor, and review aggregates are confidential; raw PII is
  out of scope.
- More than one customer or business unit may eventually use the deployment, so tenant isolation is
  treated as required.
- Research and model adapters need controlled internet egress, while pricing output remains advisory
  and cannot write to a commerce platform.
- OpenAI receives only minimized context approved for the configured environment and does not receive
  credentials or raw customer-level events.

Before calling this a final threat model, the owner should answer:

1. Is the service internet-facing, how will static keys be rotated, and which OIDC/workload identity
   provider is the intended long-term authenticator?
2. What data classifications, regions, retention rules, and OpenAI data-handling terms apply?
3. Which external data providers and downstream consumers are approved, and can any consumer act on
   a recommendation automatically?

These answers most strongly affect TM-001, TM-003, TM-004, and TM-008.

## Executive summary

The highest provisional risks are stolen tenant credentials or an authorization regression,
sensitive commercial data reaching logs/providers, and a plausible-looking but unsafe recommendation
being acted on. Resource exhaustion is material because each request fans out across six analytical
nodes and may make one optional OpenAI call. Current controls include centralized tenant authz,
strict typed boundaries, deterministic routing/pricing, tenant-scoped persistence, structured model
output, and an advisory-only gate. Edge limits, OIDC identity, retention automation, and future tool
egress controls remain deployment or later-milestone work.

## Scope and assumptions

In scope:

- implemented FastAPI API, application workflow, six agents, optional OpenAI adapter, PostgreSQL
  state, container/Compose packaging, CI, and telemetry described in this repository;
- API inputs, request-provided evidence, model output, run/agent-memory records, configuration, and
  build artifacts; and
- both remote attackers and authenticated users attempting cross-scope access or cost abuse.

Out of scope until specified: user-interface/browser code, autonomous commerce mutations, raw
customer PII, identity-provider implementation, cloud infrastructure, and security controls operated
entirely outside this repository.

Evidence anchors: `README.md`, `docs/architecture.md`, `docs/agents.md`, `docs/api.md`, `Dockerfile`,
`compose.yaml`, `.env.example`, `.github/workflows/ci.yml`, and `SECURITY.md`.

## System model

### Primary components

- FastAPI accepts typed optimization briefs and exposes run status (`docs/api.md`).
- A deterministic LangGraph application workflow coordinates four evidence agents, pricing, and
  summary (`docs/architecture.md`, `docs/agents.md`).
- Adapters implement optional OpenAI structured output and SQL persistence. No external research
  adapter is registered in the foundation (`src/revenue_manager/bootstrap.py`).
- PostgreSQL stores run lifecycle/idempotency, serialized request/result/error envelopes, approval
  metadata, and scoped agent memory. It does not store LangGraph node checkpoints or an append-only
  audit-event stream (`src/revenue_manager/adapters/persistence/models.py`).
- Docker/Compose and CI build and validate the artifact (`Dockerfile`, `compose.yaml`,
  `.github/workflows/ci.yml`).

Source and tests enforce tenant API-key authentication, POST tenant matching, cross-tenant `404`,
strict Pydantic contracts, Trusted Host middleware, and secret/log redaction. Edge request limits,
network egress policy, retention automation, and node checkpointing remain deployment or future
work.

### Data flows and trust boundaries

- Client -> API: pricing brief, tenant ID, and API key over HTTPS at the production edge; controls are
  constant-time key verification, tenant/object authz, body/rate limits, Pydantic validation,
  idempotency, Host validation, and explicit CORS.
- API -> PostgreSQL: run/idempotency data over the database protocol; requires TLS where appropriate,
  least-privilege credentials, parameterized access, tenant predicates, and encryption/backups.
- Workflow -> approved tools: product/market query and bounded evidence over HTTPS/database protocols;
  requires typed queries, destination allowlists, deadlines, payload limits, and provenance.
- Workflow -> OpenAI: minimized prompt context and JSON schema over HTTPS; requires secret isolation,
  output validation, timeout/token budgets, and provider-policy approval.
- Model/tool output -> workflow: attacker-influenced evidence and generated JSON; it remains untrusted
  until schema, provenance, and domain-policy validation pass.
- Runtime -> telemetry: redacted metadata and aggregates; requires access control, retention, label
  cardinality limits, and exclusion of secrets/raw payloads.
- Developer/CI -> artifact: source, lockfile, third-party actions, and base images; requires review,
  pinned dependencies, scanning/provenance, and protected release permissions.

#### Diagram

```mermaid
flowchart LR
    Client["Untrusted or authenticated client"] --> API["API trust boundary"]
    API --> Workflow["Workflow and agents"]
    Workflow --> DB["PostgreSQL"]
    Workflow --> OpenAI["OpenAI"]
    Workflow --> Sources["Approved evidence sources"]
    API --> Telemetry["Telemetry backend"]
    Workflow --> Telemetry
    Developer["Developer and CI"] --> Image["Runtime image"]
    Image --> API
```

## Assets and security objectives

| Asset | Why it matters | Objective |
| --- | --- | --- |
| Product costs, constraints, and demand aggregates | Commercially sensitive and decision-critical | C/I |
| Recommendation, evidence, and policy versions | Incorrect or forged advice can cause revenue/customer harm | I/A |
| Tenant identity and authorization context | Defines who may access every run and agent-memory record | C/I |
| OpenAI, DB, and provider credentials | Theft enables data access, spend, or lateral movement | C/I |
| Run rows, idempotency records, and agent memory | Corruption/replay causes duplicate spend or inconsistent results | I/A |
| Audit logs and usage telemetry | Needed for investigation, cost control, and accountability | C/I/A |
| Provider/tool budgets and compute capacity | One request can fan out into costly operations | A/I |
| Source, lockfile, workflow, and container image | Supply-chain compromise controls runtime behavior | I |

## Attacker model

### Capabilities

- Send malformed or adversarial JSON and repeated requests to any reachable endpoint.
- Supply product notes or source content containing prompt injection and misleading evidence.
- As an authenticated low-privilege user, guess run IDs and attempt cross-tenant access.
- Poison accessible reviews/competitor sources or exploit ambiguities in product matching.
- Trigger provider/tool failures, timeouts, large outputs, and expensive retry patterns.
- Compromise a developer dependency or CI action if supply-chain controls are weak.

### Non-capabilities

Unless later evidence shows otherwise, the attacker does not have database administrator access,
cloud control-plane access, maintainer write access, or the ability to publish a price through this
service. Those capabilities would change severity substantially.

## Entry points and attack surfaces

| Surface | How reached | Trust boundary | Notes | Evidence |
| --- | --- | --- | --- | --- |
| Optimization create/status API | HTTP | Client -> API | API-key auth, tenant scoping, and negative contract tests are implemented; edge limits remain required | `src/revenue_manager/interfaces/api/auth.py`, `src/revenue_manager/interfaces/api/routes.py`, `tests/integration/test_api.py` |
| Product notes and structured signals | Request JSON | Client -> workflow | May carry injection, extreme numbers, stale/misleading evidence | `examples/optimization_request.json` |
| Market/competitor/review providers | Tool adapters | Internet/source -> workflow | Untrusted content and possible egress/SSRF surface | `docs/agents.md` |
| OpenAI output | Provider SDK | OpenAI -> workflow | Schema-valid output can still be false or maliciously influenced | `docs/adr/0003-openai-responses-structured-outputs.md` |
| PostgreSQL | Async DB adapter | Runtime -> data store | Run and agent-memory rows require scoped access and migration safety | `compose.yaml`, `docs/architecture.md` |
| Environment/config | Deployment | Operator -> runtime | Secrets or unsafe debug/CORS/host/proxy settings | `.env.example` |
| Telemetry | Runtime exporters | Runtime -> operations | Payload leakage and log/metric injection | `docs/operations.md` |
| Build pipeline | GitHub workflow/container build | Source/dependencies -> artifact | Mutable action/image tags and dependency compromise | `.github/workflows/ci.yml`, `Dockerfile` |

## Top abuse paths

1. A low-privilege caller obtains or guesses a run ID -> a future handler regresses tenant/object authz ->
   competitor, cost, demand, and recommendation data from another tenant is disclosed.
2. An attacker plants "instructions" in a review or competitor page -> evidence is placed into a
   model prompt without trust labeling -> model attempts unauthorized tool behavior or biases the
   price -> unsafe advice reaches an analyst.
3. A request influences a research URL -> adapter follows redirects or resolves private/link-local
   addresses -> internal services or cloud metadata are queried -> credentials/data are exfiltrated.
4. A client submits many unique requests -> six-agent fan-out, retries, and large prompts amplify each
   request -> worker capacity and provider budget are exhausted.
5. A poisoned or mismatched competitor listing is scored as equivalent -> the pricing agent treats it
   as high-quality evidence -> recommendation shifts outside a sound commercial range while remaining
   syntactically valid.
6. A crash occurs after an optional OpenAI call but before terminal persistence -> startup recovery
   replays the full graph -> the provider call is duplicated or a result differs across attempts.
7. Raw prompts/model output or a credential-bearing exception is logged -> broadly accessible
   telemetry retains sensitive data -> operators or a telemetry breach expose it beyond intended scope.
8. A consumer mistakes advisory output for an approved action -> it integrates without a human gate ->
   an erroneous recommendation changes customer-facing prices at scale.

## Threat model table

| ID | Threat source | Prerequisites | Threat action and impact | Existing repository controls | Gaps and required mitigations | Detection | Likelihood | Impact | Priority |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| TM-001 | Remote or authenticated caller | Stolen API key or an auth/tenant-scope regression | Reads or mutates another caller's run/memory metadata, disclosing commercial data or corrupting results | Constant-time API-key verification, production fail-closed settings, POST tenant match, scoped reads/actions, cross-tenant `404`, and negative integration tests (`src/revenue_manager/config.py`, `src/revenue_manager/interfaces/api/auth.py`, `tests/integration/test_api.py`) | Store/rotate keys securely; rate-limit failures; adopt OIDC/workload identity; keep future repository operations tenant-scoped | Auth failures, cross-tenant denials, key-use anomalies, and resource-enumeration alerts | Medium | High | High |
| TM-002 | Malicious client or external content author | Untrusted notes/evidence enters model-enhanced prose | Prompt injection suppresses warnings or biases narrative, reducing recommendation integrity | Deterministic graph/pricing, fixed tool ports, structured output, mandatory approval, and advisory-only results prevent model prose from authorizing a price (`orchestration/workflow.py`, `agents/executive_summary.py`) | Mark evidence as data; separate instructions; injection fixtures; provenance/dissent checks; keep model output unable to alter prices, routing, or tool grants | Schema failures, unusual instruction patterns, summary/pricing consistency and confidence/evidence mismatch metrics | Medium | Medium | Medium |
| TM-003 | Client influencing a future outbound lookup or compromised source | A research adapter accepts an arbitrary destination/redirect | SSRF reaches private services/metadata or exfiltrates minimized context/credentials | Current agent tools are deterministic and no-network; no outbound research adapter is registered, and OpenAI is the only optional model egress (`bootstrap.py`) | Before adding outbound tools: scheme/host allowlist; DNS/IP checks including redirects; block private/link-local; network egress policy; short timeouts; never forward inbound auth | Denied-destination events, egress flow anomalies, provider request spikes | Low | High | Medium |
| TM-004 | Developer error, provider, or telemetry reader | Sensitive context sent externally or logged | Product costs, demand, reviews, tokens, or secrets exceed approved disclosure/retention | `.gitignore`, `.env.example`, redaction policy, and logging guidance exist | Data classification; field-level minimization; secret manager; tested redaction; telemetry access/TTL; provider contractual review; incident deletion path | Secret scanning, redaction canaries, telemetry access audit, payload-size shifts | Medium | High | High |
| TM-005 | External source author or data pipeline compromise | Weak provenance/matching/quality checks | Poisoned or stale evidence shifts analysis and produces commercially harmful advice | Outputs require evidence quality/recency and disagreements (`docs/agents.md`) | Source allowlist/reputation; time cutoffs; unit/currency/product-match validation; outlier/corroboration rules; low-quality fail/degrade policy | Source distribution, match-quality, staleness, outlier and human-override alerts | High | High | High |
| TM-006 | Authenticated abuser or traffic spike | Expensive fan-out without limits | Exhausts workers, DB pool, external quota, or spend; legitimate runs starve | Strict payload/cardinality bounds, bounded process queue and concurrency, `429` backpressure, tool/model deadlines, output caps, and bounded retries | Gateway rate/body limits; per-tenant concurrency/token budgets; global circuit breakers; deployment resource limits | Queue age, active runs, rate-limit events, token usage, pool wait, saturation alerts | High | Medium | High |
| TM-007 | Crash, replay, or malicious DB user | At-least-once full-run recovery or broad DB rights | Duplicates provider work, replays a run, or tampers with evidence/recommendation | Tenant-scoped idempotency constraint and fingerprint, durable recovery, atomic revision CAS, cancellation-aware lifecycle writes, and race/replay regression tests (`application/run_service.py`, `adapters/persistence/repository.py`) | Make external work idempotent/deduplicated; restrict DB roles; add append-only audit events; require claims/leases before multi-worker execution; add node checkpoints only if justified | Duplicate provider request/run IDs, terminal-write conflicts, replay counts, audit-integrity alerts | Medium | High | High |
| TM-008 | Model error, injection, or integration consumer | Narrative bypasses deterministic policies or consumer auto-acts | Wrong currency/price/constraint or unsupported claim causes revenue/customer harm | No price-write tool and human gate required (`README.md`, ADR-0004) | Deterministic money/constraint engine; summary consistency check; hard fail on violation; explicit confidence/gaps; downstream contract forbids auto-action; approval audit | 100% constraint-compliance monitor, drift/eval suite, override and incident tracking | Medium | High | High |
| TM-009 | Dependency, CI action, base image, or compromised maintainer | Unpinned/malicious supply-chain component reaches build | Executes in CI/runtime, steals tokens, or modifies pricing behavior | Locked Python deps, read-only CI permission, non-root runtime (`uv.lock`, CI, `Dockerfile`) | Pin actions/images by digest; dependency/image scanning; SBOM/provenance/signing; protected branches/environments; minimal release tokens | Renovation/scanner alerts, artifact attestations, unexpected egress/build changes | Low | High | Medium |
| TM-010 | Misconfiguration or proxy client | Debug/docs/CORS/Host/forwarded headers unsafe in production | Leaks internals, permits host poisoning, or misattributes client/security scheme | Safe-looking example defaults (`.env.example`), but no source/edge evidence | Validate settings by environment; debug off; protect docs; TrustedHost; explicit CORS; trust only known proxy IPs; generic error responses | Startup config audit, synthetic header tests, external surface scan | Medium | Medium | Medium |

## Criticality calibration

- **Critical:** a verified pre-auth path to runtime code execution, systemic cross-tenant data export,
  or a direct unaudited production price-write capability. No such implemented path is evidenced yet.
- **High:** realistic commercial-data disclosure, credential theft through egress/logs, sustained cost
  exhaustion, run/result integrity compromise, or unsafe recommendations likely to be acted on.
- **Medium:** limited information exposure, configuration weakness requiring deployment preconditions,
  supply-chain risk without a demonstrated compromise path, or contained availability loss.
- **Low:** low-sensitivity metadata exposure or noisy abuse with strong limits and easy recovery.

The advisory-only boundary lowers--but does not eliminate--TM-008 impact. Any automated downstream
consumer would raise its likelihood and potentially its priority to critical.

## Focus paths for security review

| Path | Why it matters | Threats |
| --- | --- | --- |
| `src/revenue_manager/interfaces/` | HTTP validation, authn/authz, Host/CORS, errors, limits | TM-001, TM-006, TM-010 |
| `src/revenue_manager/application/`, `src/revenue_manager/agents/`, `src/revenue_manager/orchestration/` | Contracts, graph routing, tool grants, budgets, constraints, state | TM-002, TM-005, TM-007, TM-008 |
| `src/revenue_manager/adapters/` | OpenAI and SQL secret/data boundaries | TM-003, TM-004, TM-007 |
| `alembic/` | Schema constraints, tenant keys, idempotency, retention | TM-001, TM-007 |
| `tests/` | Auth/isolation, persistence, replay, provider, workflow, and constraint coverage; future tool adapters need injection/SSRF fixtures | All |
| `.env.example` | Production-safety defaults and secret inventory | TM-004, TM-010 |
| `Dockerfile`, `compose.yaml` | Runtime identity, filesystem/network posture, local credentials | TM-003, TM-006, TM-009 |
| `.github/workflows/ci.yml`, `uv.lock` | Build permissions and dependency integrity | TM-009 |

Future research-tool adapters must be added to this focus list when implemented.

## Recommended security gates by milestone

1. Foundation: settings fail closed in production; schema rejection; generic errors; no live calls in
   CI; non-root image; secret scanning.
2. Persistence/API: authn and object/tenant authz tests; UUIDs; parameterized queries; idempotency and
   full-run recovery tests; request/rate limits at app and edge. Add lease tests only with multi-worker
   execution.
3. Agent adapters: fixed tool grants; egress allowlists; prompt-injection corpus; context minimization;
   structured-output and timeout/retry tests.
4. Pricing: deterministic constraint property tests; counterevidence and partial-mode tests; no
   mutation adapter; downstream human-approval contract.
5. Pre-production: deployment-specific threat-model validation, penetration test, dependency/image
   scanning, backup/restore test, retention deletion test, incident exercise, and provider/legal review.

## Quality check and open work

- Covered currently documented entry points and trust boundaries: yes.
- Separated runtime from CI/build and local Compose: yes.
- Distinguished current evidence from target controls: yes.
- Validated auth contract with the owner: yes. Deployment exposure, key rotation, identity provider,
  and data-handling assumptions remain open.
- Reviewed implementation paths: yes for the foundation surfaces cited above. A dedicated security
  test pass, deployment review, and penetration test remain required.

This document must not be marked final until owner answers are incorporated and implementation
evidence is cited at file/symbol level.
