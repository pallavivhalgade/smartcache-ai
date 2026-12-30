# Maintenance review — 30 December 2026

Reviewed source: `4cf8778c1d5efae47239bcbbda8a23c45b5d3431` and the six preceding maintenance commits. This update reconciles documentation and portfolio claims with the current implementation. No runtime credentials, quotas, database schema, provider settings or services were changed.

## Current architecture

```mermaid
flowchart TD
 Browser[Dashboard or API client] --> API[FastAPI: public tenant selection and input validation]
 API --> Local[Stable policy or relevant fallback: no model call]
 API --> Workflow[Supported retail workflow]
 Workflow --> Quota[Durable request allowance]
 Quota --> Exact[Indexed exact lookup: tenant and compatible scope]
 Exact -->|Miss| Intent[Equivalent typed support intent: tenant, policy and model scope]
 Exact -->|Hit| Response[Answer with actual source and usage]
 Intent -->|Safe hit| Response
 Intent -->|Miss| Generation[Reserve bounded generation allowance]
 Generation --> Groq[Groq JSON plan: validate approved facts before rendering]
 Groq --> Cache[Admit eligible answer to tenant-scoped PostgreSQL cache]
 Cache --> Response
 API --> Legacy[Separate reviewed FAQ path: pinned MiniLM vectors and guarded pgvector lookup]
```

Vercel hosts FastAPI and the dashboard. Neon PostgreSQL stores tenant-owned data and durable quotas. Runtime role verification, transaction-local tenant context and forced RLS protect tenant boundaries. Public commerce requests reuse bounded pools per credential-specific role; exact matches use the unique tenant/exact-key index. The protected and legacy FAQ paths retain their own behavior.

Northstar has a fictional 30-day return/exchange window; Harbor has 14 days. Both support grounded Groq workflows. Stable policy replies and unsupported/private questions avoid model generation. Semantic reuse means compatible typed intents or reviewed MiniLM paraphrases, not arbitrary open-domain similarity. Cache hits do not establish general accuracy, guaranteed speed or dollar savings.

## Verification in this session

- Python: **347 passed, 127 skipped**, one dependency deprecation warning. Used a workspace-local pytest temporary directory. Docker is unavailable, so isolated PostgreSQL integration checks were not rerun. Optional integration prerequisites remain required.
- Node frontend behavior: **24 passed**; JavaScript syntax checks passed.
- Reran actual offline routing: **300/300 primary** and **40/40 follow-up** evaluations; zero observed false semantic hits in these development cases.
- Reran warm in-memory cache workload: **120/120**, concurrency 10, zero real provider calls. These timings exclude network, database and provider latency.
- Before deployment, public `/health`, `/demo/config` and `/demo/policies` returned HTTP 200. Config reported live Groq, cloud hosting, semantic reuse enabled and shared generation limits of 2/minute and 10/day. The policy reference confirmed distinct 30-day/14-day windows. These observations are configuration/HTTP checks, not a fresh-generation or RLS test.

The [machine-readable rerun](maintenance_2026-12-30.json) records environment, source revision, category counts and offline timing observations. Original benchmark reports and baselines are preserved. Both datasets were used in development; they are not an independent human-reviewed accuracy estimate.

## Reproduce without paid provider calls

```bash
python -m pytest -q --basetemp=.pytest_cache/local-verification
node --test tests/ui.test.mjs
node --check app/web/app.js
python -m evaluation.commerce_benchmark
python -m evaluation.commerce_benchmark --holdout
python -m evaluation.commerce_load
```

The three evaluation module commands regenerate the standard benchmark JSON files; save or review their diffs before committing. This maintenance rerun imported their `run` functions and wrote a separate dated report instead. With Docker running, use `python -m pytest --run-postgres -q` for disposable PostgreSQL/RLS verification. Never substitute the production Neon database for that fixture.

## Limits

No new live Groq generation, hosted cache throughput, physical-device, cross-browser or production RLS result is claimed here. Free-tier cold starts, provider limits, network outages and per-instance connection pools still apply. No paid service was enabled. Production verification after redeployment is reported separately from this pre-deployment record.
