# SmartCache AI

[![Tests](https://github.com/pallavivhalgade/smartcache-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/pallavivhalgade/smartcache-ai/actions/workflows/ci.yml)

**Multi-tenant LLM caching and observability platform with a bounded public demo.**

[Live demo](https://smartcache-ai.vercel.app/) | [Source code](https://github.com/pallavivhalgade/smartcache-ai) | [GitHub Actions](https://github.com/pallavivhalgade/smartcache-ai/actions) | [API reference](https://smartcache-ai.vercel.app/docs) | [Release & benchmark report](evaluation/RELEASE_VERIFICATION.md)

The observability workspace reports request outcomes, latency, model usage and the recorded semantic evaluation. The bounded fictional support workload demonstrates cache safety. SmartCache AI checks for a safe, reusable answer before asking an LLM to generate
another one. Its dashboard shows the answer source, response time, provider tokens
used, and estimated tokens saved. The public demo needs no signup or visitor API key.

The backend runs on **Vercel**, the database on **Neon PostgreSQL**, and live Northstar
answers use **Groq**. The deployed website does not depend on a local laptop or server.
Free-tier limits, cold starts and external outages can still affect availability.

## Try the demo

1. Open the [live website](https://smartcache-ai.vercel.app/).
2. Open **Request playground**, select **Northstar Gear** and ask: **How do I return unworn shoes?**
3. Repeat the question. A compatible, unexpired saved answer can show **Exact match**.
4. Ask **What is the process for returning shoes I have not worn?** to test a reviewed semantic match. Then ask **Can I return shoes worn outside?** to verify a changed condition needs a different answer.
5. Select **Harbor Outfitters** to view its separate 14-day public return-policy sample.
6. Open **Tenant isolation > Run company comparison** to compare Northstar's 30-day
   policy with Harbor's 14-day policy and verify their database boundaries.

Existing answers may already be cached by other visitors. Public generation is
limited to **2 fresh attempts per minute and 10 per UTC day**, shared across visitors.
Cache hits do not use the fresh-generation allowance, but still use request allowance.
The labeled offline preview is available without AI requests.

## Current capabilities

| Capability | Implementation |
| --- | --- |
| Exact caching | Company-scoped PostgreSQL lookup before generation |
| Cache validity | Expiry, reviewed answer admission and configuration compatibility checks |
| Semantic caching | Live pgvector cosine retrieval over seven pinned, precomputed 384-dimensional MiniLM vectors for reviewed public questions |
| Northstar Gear | Groq-generated answers and exact/guarded semantic caching |
| Harbor Outfitters | Approved public policy sample and its own cache; no AI generation |
| Tenant isolation | Separate restricted database logins, immutable company bindings and forced row-level security |
| Usage reporting | Provider-reported tokens separated from estimated cache savings |
| Public access | Keyless, bounded fictional support demo |
| Operator access | Separate bearer credential for protected API routes |
| Private customer onboarding | Not implemented; company buttons select public demo companies |

### Natural-language return-policy questions

Both public companies answer supported return-window and eligibility variations from their own approved public policy. For example, “Can I return shoes after 14 days?” receives a negative answer for Harbor (14-day window) and a conditional answer for Northstar (30-day window). Questions with unrecognized conditions or private order information receive safe guidance instead. These deterministic policy replies use no generation, cache lookup or provider tokens and are labeled separately from exact and semantic cache hits. The original reviewed prompts still exercise the real cache and Groq path. This is bounded policy interpretation, not arbitrary open-ended question answering.

## Architecture

```mermaid
flowchart TD
    Browser[Browser dashboard and chatbot] --> API[FastAPI on Vercel]
    API --> Policy[Validate input and approved support topic]
    Policy --> Guidance[Local support guidance or clarification]
    Policy --> Exact[Find a fresh, compatible answer for the selected company]
    Exact --> Database[(Neon PostgreSQL and pgvector)]
    Exact --> Cached[Return cached answer without a new AI call]
    Exact --> Semantic[Exact miss: reviewed MiniLM vector lookup]
    Semantic --> Database
    Semantic --> Cached
    Semantic --> Quota[Semantic miss: reserve generation allowance]
    Quota --> Groq[Generate a Northstar answer through Groq]
    Groq --> Admission[Check whether the answer is eligible to store]
    Admission --> Database
    API --> Harbor[Harbor public sample with its own database login]
    Harbor --> Database
```

A **tenant** is a company. Every cache entry belongs to a tenant, and lookups include
its identity. PostgreSQL also enforces **row-level security**, a database rule that
blocks access to another company's records even if an application query forgets its
company filter. The server controls company bindings; visitors cannot supply a
private tenant identifier to switch access.

An **exact match** reuses an approved answer for the same effective question and
compatible company, FAQ, prompt, model, settings and expiry. Different reviewed phrasings retain distinct exact keys; canonical equivalence is checked independently before semantic reuse.

The optional **semantic path** represents text as an embedding, a list of numbers,
then retrieves the **top three** candidates using cosine similarity. It independently
checks tenant, meaning, conditions, answer eligibility, freshness and compatibility.
Similarity alone never authorizes reuse. The hosted demo runs real PostgreSQL vector retrieval for seven reviewed prompts using pinned precomputed MiniLM embeddings, avoiding separate embedding-provider calls.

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
| PUBLIC_SEMANTIC_ENABLED | Enable bounded hosted semantic retrieval |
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

Latest automated regression, verified **29 December 2026**:

| Check | Actual result |
| --- | --- |
| Published application backend suite | 338 passed, 1 skipped against isolated PostgreSQL |
| Frontend behavior suite | 24 passed |
| Earlier deployed browser interaction checks (15 Dec 2026) | 40 passed |
| Earlier accessibility scans (15 Dec 2026) | No detected WCAG A/AA violations across nine automated scans |
| GitHub Actions | Completed successfully on the published repository |

[View the verified CI run](https://github.com/pallavivhalgade/smartcache-ai/actions/runs/52574322351).
CI runs backend tests, dependency consistency, JavaScript syntax and frontend behavior
checks. Browser interaction/accessibility checks were a separate review; they are not
part of that GitHub workflow. Earlier browser checks used real public sample database routes and mocked AI responses. A subsequent 29 December live smoke test exercised real Groq generation and cache reuse.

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
no inference API calls. The hosted public demo uses a precomputed vector fixture from this pinned encoder; unrestricted live embedding inference remains local. See [setup and benchmark results](evaluation/LOCAL_EMBEDDINGS.md).
In a small fictional 42-case non-exact query diagnostic, the reviewed-question
gate made four correct and zero incorrect semantic hits at 0.70; similarity-only
made fourteen correct and seven incorrect hits. This is not a production
accuracy, latency, or cost-savings claim.

## Measured release results

| Test | Result |
| --- | --- |
| Hosted warm-cache sample | 10/10 successful requests: five exact, five semantic |
| Median exact / semantic latency | 1,179 ms / 1,941 ms |
| New LLM calls and provider tokens during warm-cache sample | 0 / 0 |
| Estimated tokens avoided in sample | Approximately 4,640 |
| Offline MiniLM evaluation | 10,500 repeated decisions: 42 non-exact cases × 5 thresholds × 2 modes × 25 repetitions |
| Reviewed-policy results at cosine threshold 0.70 | 4 correct hits, 0 incorrect per 42-case sweep |

See the [release verification report](evaluation/RELEASE_VERIFICATION.md) for architecture, raw timings, reproducibility steps and limitations. These controlled samples do not represent general production traffic, billing savings, or 10,500 independent prompts. The upgraded branch was merged through [PR #1](https://github.com/pallavivhalgade/smartcache-ai/pull/1); [merge CI passed](https://github.com/pallavivhalgade/smartcache-ai/actions/runs/52575844222).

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
  wider production use. The hosted public demo currently supports only seven reviewed questions with precomputed vectors.
- Shared public limits, expiry, cold starts and provider outages affect the experience.
- Physical-device, Safari/Firefox, screen-reader and sustained-load acceptance remain open.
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
logins and policies for the two fictional public companies. Real Groq generation is configured on the hosted deployment. Local operators can use the deterministic provider without claiming AI calls or token savings.

### Live end-to-end smoke test (29 December 2026)

Three controlled public requests with `openai/gpt-oss-20b`: fresh answer 3,165 ms (488 provider-reported tokens), exact cache hit 1,122 ms (zero new provider tokens), and semantic cache hit 1,840 ms (zero new provider tokens). The dashboard reported two avoided generation calls and approximately 928 estimated tokens saved. These are observations from one three-request test, not a sustained-load benchmark or billing guarantee. Two-company comparison also verified separate cached policies and blocked cross-company reads in both directions.
