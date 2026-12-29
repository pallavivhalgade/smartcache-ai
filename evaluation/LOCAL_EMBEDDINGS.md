# Local MiniLM embedding diagnostic

Free local CPU inference using the Apache-2.0 model
[sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2),
quantized ONNX AVX2 variant. No OpenAI or other inference API key is needed.
The offline diagnostic and optional local runtime share the same pinned encoder.
The hosted production configuration is unchanged.

## Reproduce

Python 3.12, x86-64 CPU with AVX2 support. In an isolated environment:
```powershell
python -m venv .embedding-venv
.\.embedding-venv\Scripts\python.exe -m pip install -r requirements-local-embeddings.txt
mkdir model-minilm
$rev = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
$base = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/$rev"
curl.exe -fL "$base/tokenizer.json" -o model-minilm/tokenizer.json
curl.exe -fL "$base/onnx/model_quint8_avx2.onnx" -o model-minilm/model.onnx
.\.embedding-venv\Scripts\python.exe -m evaluation.local_minilm --model-dir model-minilm --output minilm_vectors.json
.\.embedding-venv\Scripts\python.exe -m evaluation.embedding_benchmark --vectors minilm_vectors.json --output minilm_diagnostic.json
```
Run from the repository root. The runner verifies SHA-256 of both downloaded
assets. Inference is local after setup. Keep generated vectors and model
weights out of Git. The summary is committed separately.

## Recorded result

45 unique fictional questions (42 non-exact test cases), 384-dimensional vectors,
five thresholds, two modes. The warm cache contains three seed answers.
At threshold 0.70, similarity-only returned 21 hits, of which 14 were correct
and seven incorrect; the reviewed-question gate returned four correct hits
and zero incorrect hits. At 0.95, neither mode returned any semantic hits.
These are small diagnostic results, not a production accuracy guarantee.

[Recorded summary](minilm_diagnostic_summary.json)

The four reviewed paraphrases are deliberately eligible for semantic reuse;
unreviewed queries are not. The additional 12 challenge cases are all
unreviewed, so a guarded miss is expected even for a valid unseen paraphrase.
No threshold is selected for deployment. The deployed configuration currently
uses a different embedding model and has semantic lookup disabled. This test
does not assess PostgreSQL isolation, actual cache latency, billing savings,
or the correctness of generated answers. Do not enable production caching
based solely on these results.

## Run the optional local application integration

Install the optional dependencies into the existing application virtual environment
(after the normal README setup). Download the pinned model as above, then in
PowerShell from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-local-embeddings.txt
$env:SEMANTIC_EMBEDDING_PROVIDER = "local_minilm"
$env:LOCAL_MINILM_MODEL_DIR = (Resolve-Path .\model-minilm).Path
$env:SEMANTIC_CACHE_ENABLED = "true"
$env:SEMANTIC_SIMILARITY_THRESHOLD = "0.70"
.\scripts\start-local.ps1
```

This starts offline generation with real local embeddings; no paid API key is
needed. The 0.70 threshold is for this fictional, reviewed diagnostic only, not
a production setting. Ask "How do I return unworn shoes?" then repeat it, then
ask "How can I send back shoes that are still unworn?" to observe miss, exact
hit, and semantic hit with a fresh local cache. Existing exact entries without
vectors are not automatically backfilled; use a fresh local test tenant or
wait for expiry. No hosted settings or database migration are needed.
The local encoder is explicitly unavailable in cloud mode. Missing assets,
corrupt files, busy inference or timeouts fail closed to the existing
generation/exact-cache path; no paid embedding fallback is attempted.

Run the real-model test (add `--run-postgres` with Docker running to include
the isolated database round-trip):
```powershell
$env:SMARTCACHE_TEST_MINILM_DIR = (Resolve-Path .\model-minilm).Path
.\.venv\Scripts\python.exe -m pytest -q tests/test_local_embeddings.py
```

Without that environment variable the real-model test skips, and the
database regression uses a deterministic 384-dimensional vector.
