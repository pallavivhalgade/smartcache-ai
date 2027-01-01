# SmartCache AI

[![Tests](https://github.com/pallavivhalgade/smartcache-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/pallavivhalgade/smartcache-ai/actions/workflows/ci.yml)

**Multi-tenant LLM caching and observability platform with a bounded public demo.**

[Live demo](https://smartcache-ai.vercel.app/) | [Source code](https://github.com/pallavivhalgade/smartcache-ai) | [GitHub Actions](https://github.com/pallavivhalgade/smartcache-ai/actions)

The observability workspace reports request outcomes, latency, model usage and the recorded semantic evaluation. The bounded fictional support workload demonstrates cache safety. SmartCache AI checks for a safe, reusable answer before asking an LLM to generate
another one. Its dashboard shows the answer source, response time, provider tokens
used, and estimated tokens saved. The public demo needs no signup or visitor API key.

The backend runs on **Vercel**, the database on **Neon PostgreSQL**, and both fictional companies
use **Groq**. The deployed website does not depend on a local laptop or server.
Free-tier limits, cold starts and external outages can still affect availability.

## Try the demo

1. Open the [live website](https://smartcache-ai.vercel.app/).
2. Open **Request playground**, select **Northstar Gear** and ask: **How do I return unworn shoes?**
3. Repeat the question. A compatible, unexpired saved answer can show **Exact match**.
4. Ask **Can I return shoes worn outside?** A changed condition needs a different answer.
5. Select **Harbor Outfitters** to try its separate 14-day policy and live support workflows.
6. Open **Tenant isolation > Run company comparison** to compare Northstar's 30-day
   policy with Harbor's 14-day policy and verify their database boundaries.

Existing answers may already be cached by other visitors. Public generation is
limited to **2 fresh attempts per minute and 10 per UTC day**, shared across visitors.
Cache hits do not use the fresh-generation allowance, but still use request allowance.
The labeled offline preview is available without AI requests.

## Grounded retail support

Both tenants have separate fictional policy catalogs for returns, exchanges, wrong-size or wrong-item deliveries, damage, refunds, shipping, cancellation, order tracking and password resets. See the [public policy reference](https://smartcache-ai.vercel.app/demo/policies). No real store, customer account, or representative phone number is connected.

- Stable policy questions answer directly, without an AI call or cache claim.
- Unseen supported workflows invoke Groq to plan the order of approved facts. The backend validates the complete JSON plan and renders only those facts. It does not accept unconstrained model prose or forward raw customer questions to Groq for these workflows.
- Exact hits reuse an unexpired, identical question. Meaning hits require a different wording with the same recognized intent, tenant, policy facts, provider/model and cache configuration. This is conservative intent matching, not arbitrary open-domain embedding similarity.
- Uncovered or sensitive questions explain what is unknown and provide a fictional storefront support route. Provider or quota failure returns policy guidance without inserting a cache entry. Actual attempted calls are reported separately.
- The isolated legacy comparison still uses approved static records to verify restricted database logins; those records are not counted as AI savings.

## Current capabilities

| Capability | Implementation |
| --- | --- |
| Exact caching | Company-scoped PostgreSQL lookup before generation |
| Cache validity | Expiry, reviewed answer admission and configuration compatibility checks |
| Semantic caching | Equivalent typed support intents with tenant/policy/model scope; reviewed Northstar MiniLM vectors |
| Northstar Gear | 30-day fictional policy and grounded Groq support workflows |
| Harbor Outfitters | 14-day fictional policy and grounded Groq support workflows |
| Tenant isolation | Separate restricted database logins, immutable company bindings and forced row-level security |
| Usage reporting | Provider-reported tokens separated from estimated cache savings |
| Public access | Keyless, bounded fictional support demo |
| Operator access | Separate bearer credential for protected API routes |
| Private customer onboarding | Not implemented; company buttons select public demo companies |

## Architecture

The public commerce route uses a policy gate before caching or generation. The protected/legacy FAQ route has its own reviewed embedding retrieval path.

```mermaid
flowchart TD
    UI["Browser dashboard or API client"] --> API["FastAPI on Vercel"]
    API --> ROUTE["Server-owned company binding and input validation"]
    ROUTE --> POLICY["Stable policy, private or unsupported question"]
    POLICY --> RESPONSE["Policy guidance / clarification; no model call"]
    ROUTE --> WORKFLOW["Supported retail workflow"]
    WORKFLOW --> QUOTA["Durable request allowance"]
    QUOTA --> EXACT["Indexed exact lookup"]
    EXACT -->|Miss| INTENT["Equivalent typed intent + compatible context"]
    EXACT -->|Hit| METRICS["Return answer and usage / latency metrics"]
    INTENT -->|Safe hit| METRICS
    INTENT -->|Miss| GEN["Reserve generation allowance"]
    GEN --> GROQ["Groq: structured JSON plan of approved facts"]
    GROQ --> VALID["Validate plan, render approved facts"]
    GROQ --> FALLBACK["Provider failure or invalid plan: policy fallback"]
    GEN --> FALLBACK
    FALLBACK --> METRICS
    VALID --> ADMIT["Eligible answer admitted to cache"]
    ADMIT --> METRICS
    API --> LEGACY["Separate reviewed FAQ path"]
    LEGACY --> VECTOR["Guarded pgvector/MiniLM lookup"]
    VECTOR --> METRICS
    EXACT --> DB[("Neon PostgreSQL: tenant RLS, roles, quotas, cache")]
    INTENT --> DB
    QUOTA --> DB
    ADMIT --> DB
    VECTOR --> DB
```

**Implementation:** [public API and quota](app/public_demo.py) · [commerce routing and admission](app/commerce_support.py) · [exact cache](app/exact_cache.py) · [guarded vector retrieval](app/semantic_cache.py) · [role checks and isolation](app/tenant_isolation.py) · [database sessions and pools](app/database.py) · [browser observability](app/web/app.js).

A **tenant** is a company. Every cache entry belongs to a tenant, and lookups include
its identity. PostgreSQL also enforces **row-level security**, a database rule that
blocks access to another company's records even if an application query forgets its
company filter. The server controls company bindings; visitors cannot supply a
private tenant identifier to switch access.

An **exact match** reuses an approved answer for the same effective question and
compatible company, FAQ, prompt, model, settings and expiry. Reviewed public question
aliases can be mapped to the same canonical question before lookup.

The optional **semantic path** represents text as an embedding, a list of numbers,
then retrieves the **top three** candidates using cosine similarity. It independently
checks tenant, meaning, conditions, answer eligibility, freshness and compatibility.
Similarity alone never authorizes reuse. The hosted demo enables reviewed, precomputed
MiniLM paraphrases and tenant-scoped equivalent support intents; it does not run
unrestricted embedding retrieval or call a paid embedding API for arbitrary questions.

## Maintenance verification

See [the 30 December 2026 maintenance review](evaluation/MAINTENANCE_2026-12-30.md)
for the current routing architecture, reproducible checks and explicit test limitations.
The [recorded rerun](evaluation/maintenance_2026-12-30.json) is separate from the
historical latency reports; offline times are not hosted API response times.

That maintenance session recorded 347 Python tests passed, 127 skipped (Docker unavailable), 24 frontend tests passed, 300/300 primary and 40/40 follow-up offline routing cases passed, and 120/120 warm in-memory requests completed. These checks are separate from the full CI run below.

## Technology

| Technology | Purpose |
| --- | --- |
| Python and FastAPI | API routes and request coordination |
| Pydantic | Request, response and environment validation |
| Uvicorn | Local or container application server |
| OpenAI Python SDK | Async Responses clients for OpenAI and Groq-compatible endpoints |
| PostgreSQL and pgvector | Persistent tenant-owned data and optional vector search |
| SQLAlchemy 2 and Psycopg 3 | Database models, queries and PostgreSQL connections |
| Alembic | Versioned database migrations |
| HTML, CSS and JavaScript | Chat interface, company switching and session analytics |
| pytest and HTTPX | API, provider, security and database tests |
| Node's built-in test runner | Frontend behavior tests |
| Docker Compose | Local PostgreSQL and disposable test databases |
| Vercel and Neon | Hosted backend and database |

## Run locally

Prerequisites: **Python 3.12**, **Docker Desktop with its Linux engine running**, and
**PowerShell**. Node.js 24 is used for frontend tests; the UI needs no Node build step.

```powershell
git clone https://github.com/pallavivhalgade/smartcache-ai.git
cd smartcache-ai
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\scripts\start-local.ps1
```

Open **http://127.0.0.1:8000** after the launcher finishes.

The launcher checks Docker, starts PostgreSQL/pgvector, applies migrations and
provisions a fictional company with a restricted runtime login. It privately prompts
for a database administrator password, a separate runtime password and a SmartCache
service key. Use random secrets; the runtime password and service key must each have
at least 32 characters. Retain the administrator password for the persistent database.

Local startup defaults to an explicitly labeled **offline demo provider**. It needs
no OpenAI or Groq key. The local connected lab uses your SmartCache service key;
provider keys belong only in backend environment variables.

## Configuration

[.env.example](.env.example) documents configuration names with blank secret fields.
The application does **not** automatically load .env files. Use your terminal, the
local launcher or private hosting environment variables.

| Variable | Purpose |
| --- | --- |
| APP_MODE | Explicit offline demo or live provider mode |
| LLM_PROVIDER | Select OpenAI or Groq generation |
| GROQ_API_KEY / GROQ_MODEL | Private Groq credential and configurable model |
| OPENAI_API_KEY / OPENAI_MODEL | Optional OpenAI generation configuration |
| DB_HOST / DB_PORT / DB_NAME | PostgreSQL address and database |
| DB_USER / DB_PASSWORD | Restricted runtime database login |
| CACHE_TENANT_ID | Server-owned primary company identity |
| SMARTCACHE_API_KEY | Separate private credential for protected operator endpoints |
| CACHE_TTL_SECONDS | Cached-answer lifetime |
| SEMANTIC_CACHE_ENABLED | Explicit semantic-lookup configuration |
| PUBLIC_DEMO_ENABLED | Enable bounded anonymous public access |
| ISOLATION_DEMO_ENABLED | Enable the separately configured public company samples |

For deliberate local Groq use, set LLM_PROVIDER, GROQ_MODEL and GROQ_API_KEY privately,
leave semantic lookup disabled, and start `scripts/start-local.ps1 -Live`. Live requests
follow your provider's limits and billing. Groq generation credentials do not configure
an embedding provider. Never commit real credentials or enter a provider key in the UI.

## Tests and CI

```powershell
.\.venv\Scripts\python.exe -m pytest --run-postgres -q
node --test tests/ui.test.mjs
.\.venv\Scripts\python.exe -m pip check
```

The full backend suite creates its own randomly named disposable PostgreSQL/pgvector
container and applies migrations. It does not use the development or hosted database,
and does not substitute SQLite. Real LLM and embedding clients are blocked or mocked.

### Latest recorded GitHub Actions verification

The [30 December 2026 push run](https://github.com/pallavivhalgade/smartcache-ai/actions/runs/52793339479) on source commit `7b5639e` completed with an overall **failure**. The isolated PostgreSQL backend suite passed **473 tests (1 skipped, 1 warning)**; dependency, JavaScript and browser responsiveness checks succeeded, and the separate native Safari WebDriver smoke job passed. WebKit's responsiveness check then failed on touch emulation, and the later Microsoft Edge steps were skipped. Hosted-policy smoke was not run. These results do not establish production browser/device coverage; the failed check needs investigation and rerun.

### Historical verification

Verified on **15 December 2026**:

| Check | Actual result |
| --- | --- |
| Published application backend suite | 323 passed against isolated PostgreSQL |
| Frontend behavior suite | 24 passed |
| Deployed browser interaction checks | 40 passed |
| Accessibility scans | No detected WCAG A/AA violations across nine automated scans |
| GitHub Actions | Completed successfully on the published repository |

[View the verified CI run](https://github.com/pallavivhalgade/smartcache-ai/actions/runs/49609008222).
CI runs backend tests, dependency consistency, JavaScript syntax and frontend behavior
checks. Browser interaction/accessibility checks were a separate review; they are not
part of that GitHub workflow. Browser checks used real public sample database routes
and mocked AI responses, so they did not consume new provider tokens.

The separate full local workspace also contains five publishing-tool safety tests;
those tools are not part of this public application package.

## Evaluation

```powershell
.\.venv\Scripts\python.exe -m evaluation.run --repeats 3
```

The evaluation uses the fictional [dataset](evaluation/dataset.json), real PostgreSQL,
and deterministic mocked LLM/embedding providers. Generated reports distinguish
measured database/request behavior from estimated token and cost scenarios. Synthetic
provider results do not establish real-world LLM quality or billing savings.

### Free local semantic embeddings

An optional CPU-based, pinned MiniLM ONNX encoder supports 384-dimensional
semantic caching without an OpenAI embedding key. The local demo can run with
no inference API calls. The local encoder is not unrestricted hosted inference; the public demo uses the separate reviewed vectors and typed-intent path described below. See [setup and benchmark results](evaluation/LOCAL_EMBEDDINGS.md).
In a small fictional 42-case non-exact query diagnostic, the reviewed-question
gate made four correct and zero incorrect semantic hits at 0.70; similarity-only
made fourteen correct and seven incorrect hits. This is not a production
accuracy, latency, or cost-savings claim.

## Repository structure

```text
app/                  Backend, providers, cache rules, database models and browser UI
alembic/              PostgreSQL schema migrations
tests/                API, cache, provider, security and tenant-isolation tests
scripts/              Local setup, smoke checks, operator helpers and browser QA
evaluation/          Fictional dataset and reproducible evaluation code
.github/workflows/    Automated regression tests
.env.example          Blank configuration reference
compose.yaml          Local and isolated test PostgreSQL services
Dockerfile            Backend container definition
vercel.json           Vercel FastAPI deployment configuration
```

## Scope and limitations

- The hosted demo serves a narrow fictional support policy, not arbitrary documents
  or private customer account data.
- The public company selector demonstrates isolation; it is not customer login,
  signup, administration or billing.
- Semantic matching needs a larger independent real-embedding evaluation before
  wider production use. The hosted public demo is restricted to equivalent typed intents and reviewed vectors; arbitrary open-domain semantic reuse is not enabled.
- Shared public limits, expiry, cold starts and provider outages affect the experience.
- Production physical-device, complete cross-browser, screen-reader and sustained-load acceptance remain open; the isolated native Safari smoke is not full production device acceptance.
- Automated tests and accessibility scans are evidence within their measured scope,
  not production certification or a service-level guarantee.

Provider tokens used are actual reported usage when available. Tokens saved are
counterfactual estimates. Missing usage remains unknown; a confirmed cache hit or
pre-generation quota block uses no new generation tokens.

### Hosted semantic and company demonstrations

The public cloud demo can use real PostgreSQL cosine retrieval with seven precomputed,
384-dimensional vectors generated by the pinned MiniLM ONNX model. The reviewed
whole-question policy remains mandatory; no live embedding inference or arbitrary
public prompt is enabled. Configure `PUBLIC_SEMANTIC_ENABLED=true`,
`SEMANTIC_CACHE_ENABLED=true`, `SEMANTIC_EMBEDDING_PROVIDER=local_minilm`, and
`SEMANTIC_SIMILARITY_THRESHOLD=0.70`. The threshold is used only with the
independent policy gate. Existing cache identities are versioned to avoid
reusing older entries without vector metadata.

Open Tenant isolation and run the company comparison to check separate restricted
logins and policies for the two fictional public companies. Real Groq generation
requires a separately configured free-tier API key; the deterministic provider
does not claim provider calls or token savings.

## Retail support regression and performance checks

The [primary dataset](evaluation/commerce_cases.tsv) contains 150 distinct fictional questions, each checked against both tenants (300 evaluations). A second set contains 20 distinct questions (40 evaluations). The tests execute the actual commerce routing/response coordinator with a deterministic provider stub and an in-memory persistence adapter. They validate expected intent, cache outcome, provider-call accounting and required answer evidence. Results are development/regression checks, not an unbiased estimate of live accuracy.

| Recorded check | Before fixes | After fixes |
|---|---:|---:|
| Primary suite passed | 272/300 | 300/300 |
| Primary false semantic hits | 8 | 0 |
| Primary semantic precision | 87.5% | 100% |
| Primary semantic recall | 93.3% | 100% |
| Follow-up suite passed | 30/40 | 40/40 |
| Follow-up false semantic hits | 6 | 0 |

The test-driven fixes prevent negated issues, unsupported products, unrelated tracking or subscription requests, missing receipt/fee conditions and additional instruction/private-data patterns from being reused as equivalent questions. Both datasets were used in development; **100% on these cases is not 100% production accuracy**.

Reproduce without a paid provider:
```bash
python -m evaluation.commerce_benchmark
python -m evaluation.commerce_benchmark --holdout
python -m evaluation.commerce_load
python -m pytest --run-postgres -q
```

[Full primary report](evaluation/commerce_report.json) · [Original failures](evaluation/commerce_baseline.json) · [Follow-up report](evaluation/commerce_holdout_report.json) · [Concurrent warm-cache report](evaluation/commerce_load_report.json).

The 120-request, 10-concurrency warm-cache workload uses an in-memory adapter and no external calls. It is not a hosted capacity benchmark. Isolated PostgreSQL CI also checks a 200-read burst (eight workers) across separate tenant roles, expiry, cache invalidation when model or policy changes, and actual role boundaries. Run browser QA with optional Playwright and Chromium/Firefox installed via `node scripts/commerce_ui_review.cjs` (`UI_BROWSER=firefox` for Firefox). The production dashboard's session metrics remain distinct from offline tests.


### Fallback relevance and extended browser QA

Twenty additional parameterized checks across both fictional tenants verify that
negated damage, unsupported products, missing packaging, unknown fees, and
international delivery questions do not receive unrelated or invented policy
details. These checks are separate from the 340-case development regression.
The browser workflow also runs Microsoft Edge and WebKit at desktop, tablet
and phone viewport widths. WebKit is a Safari-engine compatibility check,
not a test on Apple Safari or a physical iPhone. These checks serve local
static assets with mocked configuration and make no provider calls.
The expanded PostgreSQL burst is isolated from the hosted free-tier database;
it is not a production capacity guarantee.

### Hosted performance hardening

Public commerce requests use two bounded, credential-specific warm engine pools
(two retained connections and at most two overflow connections per role and
process). Runtime role/RLS verification and transaction-local tenant context
remain mandatory, and shared durable quotas are still checked before cache
reads and generation. The exact path uses the unique tenant/exact-key index
before scanning semantic candidates. Older protected/legacy FAQ paths retain
their original behavior. A credential change replaces the affected pool.

An additional 30 adversarial/positive-control checks cover cancellation negation,
negated damage, third-party order requests, missing parcels, unrelated retailers
and natural cancellation wording. These are development tests, not independent
live accuracy certification. A 100-request, eight-worker isolated PostgreSQL
commerce-coordinator burst includes durable quota writes and exact/semantic
lookups across separate roles. It makes zero external provider calls. CI also
runs touch/viewport emulation and a separate native Safari WebDriver smoke job
on a public-repository macOS runner. Physical-device QA requires actual hardware.

No public deployment is subjected to an unbounded stress test. Production
capacity depends on hosting and DB connection limits, cold starts, concurrent
visitor traffic, and provider quotas. Never claim that a cache hit is always
faster than a fresh generation; report observed p50/p95 under specified conditions.

Observed after deployment (single browser session, not a controlled throughput
benchmark): the first exact hit was 3,081 ms, three subsequent exact hits were
248/282/244 ms, and a semantic hit was 263 ms. All five hits used zero new
provider calls; the older record had a 4,302 ms exact hit. The two additional
policy/privacy checks also made zero provider calls. Cold starts remain possible.

For a deliberately bounded hosted check, run `python scripts/hosted_policy_probe.py`
only with approval to send 12 public policy requests (three concurrent, no
retries). This checks HTTP availability and the two distinct policy windows,
not production cache capacity. Firefox receives viewport testing rather than
a touch-device capability assertion; Chromium/WebKit/Edge use touch emulation.
