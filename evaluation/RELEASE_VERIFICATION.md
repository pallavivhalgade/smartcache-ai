# SmartCache AI — Release verification and benchmark
**29 December 2026** | [Live dashboard](https://smartcache-ai.vercel.app/) | [Release PR #1](https://github.com/pallavivhalgade/smartcache-ai/pull/1)

> Historical release snapshot. The Harbor behavior and browser-QA notes below describe that release, not the current system. For current routing, live configuration and newly rerun checks, see [Maintenance review, 30 December 2026](MAINTENANCE_2026-12-30.md). Original measurements are retained unchanged.

## Architecture

```mermaid
flowchart TD
 A[Browser or API client] --> B[FastAPI request validation and tenant context]
 B --> C[PostgreSQL exact cache]
 C -->|Compatible fresh hit| R[Answer and usage metrics]
 C -->|Miss| D[Reviewed semantic lookup: MiniLM + pgvector]
 D -->|Safe compatible hit| R
 D -->|No safe match| E[Public quota and Groq generation]
 E --> F[Validate and admit eligible response]
 F --> R
```

Vercel serves the dashboard and API. Neon PostgreSQL persists tenant-owned data; row-level security and restricted runtime roles enforce isolation. Exact lookup comes first; semantic reuse requires reviewed meaning, compatible settings, freshness and eligibility, not vector similarity alone. The deployed Northstar demo uses precomputed 384-dimensional MiniLM embeddings for reviewed requests. Groq provides actual fresh responses; Harbor uses a separate deterministic public policy sample with no model call. The dashboard reports observed request latency and provider tokens separately from estimated avoided usage. This is a bounded public portfolio system, not a private customer SaaS or unrestricted semantic cache. Public generation is limited to 2/minute and 10/day shared; do not disable limits.

## Hosted warm-cache sample
Sequential browser requests to the existing warmed Northstar cache, 5 exact canonical requests and 5 repetitions of one reviewed paraphrase; no cache reset or new model generations.

| Type | Observed server elapsed times (ms) | Median (ms) | AI calls | Provider tokens |
| --- | --- | ---: | ---: | ---: |
| Exact | 1198, 1179, 1215, 1142, 1178 | 1179 | 0 | 0 |
| Semantic | 1941, 1937, 1909, 2029, 1982 | 1941 | 0 | 0 |
| Combined | 10/10 successful cache hits | 1562 | 0 | 0 |

The dashboard reported ten avoided generation calls and approximately 4,640 estimated tokens avoided. This is **not** a representative production hit rate, billing saving or concurrent-load test. A previous smoke test recorded one fresh Groq response at 3,165 ms and 488 provider tokens; comparing a single fresh call to the warm sample is illustrative only. All ten measured requests deliberately targeted an already-warmed answer. No additional paid service enabled.

## Expanded offline retrieval benchmark
Pinned MiniLM ONNX CPU model, 45 unique question embeddings; 42 non-exact cases × 5 thresholds × 2 decision modes × 25 repetitions = **10,500 decisions** on fixed vectors. No DB, network, generation or embedding API requests. Initial embedding generation total: 1,053.37 ms (includes initialization). Median 420-decision sweep: 81.09 ms; nearest-rank P95: 132.62 ms. These timings are environment-specific, not API response times.

| Cosine threshold | Similarity-only hits / incorrect | Reviewed policy hits / incorrect |
| --: | --: | --: |
| 0.70 | 525 / 175 | 100 / 0 |
| 0.80 | 325 / 150 | 75 / 0 |
| 0.90 | 100 / 25 | 25 / 0 |
| 0.95 | 0 / 0 | 0 / 0 |
| 0.99 | 0 / 0 | 0 / 0 |

Each mode/threshold contains 1,050 decisions, repeating the same 42 cases. At 0.70, similarity-only selected 21 hits, including 7 incorrect, per 42-case sweep; the reviewed gate selected 4 hits with zero incorrect on this dataset. The gate trades recall for precision. This is regression evidence, not 10,500 independent prompts, not a statistical guarantee, and not a measurement of the deployed threshold. See [dataset](dataset.json), [diagnostic](minilm_diagnostic_summary.json) and [local model guide](LOCAL_EMBEDDINGS.md).

Reproduce with a locally available pinned model and the optional dependency set:
```python
from pathlib import Path
from evaluation.local_minilm import generate
from evaluation.embedding_benchmark import evaluate, load_cases
import time, statistics
vectors = generate(Path("path/to/local/model"))["vectors"]
elapsed = []
for _ in range(25):
    start = time.perf_counter()
    rows = evaluate(load_cases(), vectors)
    elapsed.append((time.perf_counter() - start) * 1000)
print(len(rows) * len(elapsed), statistics.median(elapsed), sorted(elapsed)[23])
```

## Release and UI verification
- PR #1 merged into main: `79cc3c5d8d8b849280b25fd5f9e46d8497d39a91`; [merge CI](https://github.com/pallavivhalgade/smartcache-ai/actions/runs/52575844222) successful.
- Hosted deployment was READY; health, demo configuration and isolation checks previously passed. Earlier smoke test confirmed fresh generation, exact and semantic reuse and two-company isolation.
- Actual desktop cloud browser: public dashboard connected to Groq, playground and request history navigated, ten requests rendered, zero-provider-call metrics and cache labels confirmed.
- Automated local browser launch failed because the Chromium executable was missing from its expected installation path. No new mobile, Firefox or Safari/WebKit results are claimed. Remaining acceptance: real mobile Chrome, narrow viewport 320/390px, tablet 768px, Firefox and Safari/WebKit.
- Resume claims must distinguish the measured warmed-cache demonstration and repeated offline diagnostic from general production traffic.