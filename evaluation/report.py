"""Render recorded results without generating any benchmark numbers."""

import argparse
import json
from pathlib import Path
import re


def pct(value):
    return "N/A" if value is None else f"{value:.2%}"


def render(results, baseline=None, test_output=None):
    meta = results["metadata"]
    warm = results["workloads"]["warm_semantic"]
    lines = [
        "# SmartCache AI — Step 7 evaluation report",
        "", f"Run date: {meta.get('run_at', 'Historical run: 8 December 2026')} (Asia/Calcutta).",
        "", "**Real PostgreSQL; mocked LLM and embedding providers; zero paid API calls.**",
        "Measurements below describe this local diagnostic workload, not real OpenAI quality, latency, or billing.",
        "", "## What was inspected",
        ("Steps 1–7 plus local end-to-end completion are present. " + meta["security_controls"]
         if meta.get("security_controls") else "Historical results predate Step 6 security implementation."),
        "The diagnostic workload uses an administrator-owned fixture for seeding and controlled compatibility mutations. It is not an RLS benchmark. Separate restricted-login integration tests verify raw SQL isolation and the authenticated end-to-end demo flow.",
        "No security work is silently assumed complete, and no safety threshold or eligibility rule was relaxed.",
        "", "## Reproduction and measurement conditions",
        "Run `.venv\\Scripts\\python.exe -m evaluation.run --repeats 3` from the project root with Docker running.",
        f"Dataset: {meta['dataset_version']}; {meta['cases']} cases; {meta['repeats']} independently reset repeats per mode/state.",
        f"Categories: `{json.dumps(meta['categories'], sort_keys=True)}`.",
        f"Python {meta['python']}; {meta['platform']}; packages: `{json.dumps(meta['packages'], sort_keys=True)}`.",
        f"Dataset SHA-256: `{meta['dataset_sha256']}`. Application source SHA-256: `{meta['source_sha256']}`.",
        "Labels are manually authored expectations, separate from the application allowlist; they need independent human review.",
        "The six unseen paraphrases intentionally measure coverage outside the existing reviewed equivalence map.",
        "Cold means empty at the beginning of each sequential workload, not an empty cache for every request.",
        "Warm means three canonical FAQ answers seeded before measurement. Seed calls/cost are excluded.",
        "Ordering is fixed and recorded in dataset.json. Weights are diagnostic, not a claim about customer traffic.",
        "Only three synthetic vector dimensions are used, not production's 1,536. Synthetic vectors include difficult high-similarity condition conflicts.",
        "Mocks answer instantly from reference fixtures; they have zero simulated network delay. Answer correctness of generation is therefore not independently established.",
        f"Timing: {meta['timing']}. Concurrency is one. Counts, median and nearest-rank p95 are reported; small samples are not SLO evidence.",
        "", "## Cache use and generation calls",
        "Rates use all requests in that workload as denominator; counts are not paid provider calls.",
        "", "| Workload | Requests | Exact hits | Semantic hits | Exact rate | Semantic rate | Mock LLM calls | Mock embedding calls | DB connections |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, summary in results["workloads"].items():
        lines.append(f"| {name} | {summary['requests']} | {summary['outcomes'].get('exact_hit', 0)} | {summary['outcomes'].get('semantic_hit', 0)} | {pct(summary['exact_hit_rate'])} | {pct(summary['semantic_hit_rate'])} | {summary['generation_calls']} | {summary['embedding_calls']} | {summary['db_connections']} |")
    lines += ["", "## Reuse correctness and misses", "",
        f"Warm semantic precision: **{pct(warm['semantic_precision'])}** ({warm['semantic_true_positives']} suitable semantic hits; {warm['semantic_false_positives']} false-positive semantic hits).",
        f"Warm cached-answer correctness: **{pct(warm['cached_answer_correctness'])}**; unsuitable reuse across exact/semantic paths: {warm['false_positive_reuse_all_paths']}.",
        f"Warm semantic recall: **{pct(warm['semantic_recall'])}**; {warm['semantic_false_negatives']} misses among {warm['semantic_opportunities']} labeled safe semantic opportunities.",
        f"These repeat the same cases: {len({r['id'] for r in warm['rows'] if r['cache_status'] == 'semantic_hit'})} distinct successful semantic questions and {len({r['id'] for r in warm['rows'] if r['semantic_opportunity'] and r['cache_status'] != 'semantic_hit'})} distinct missed questions. Repeats are not independent quality observations.",
        f"Semantic decision accuracy excluding exact hits: {pct(warm['semantic_decision_accuracy'])} over {warm['semantic_decision_count']} decisions. This is sensitive to class balance.",
        f"Sensitive/unsafe queries embedded in this workload: {warm['sensitive_embedding_calls']} calls.",
        "Precision asks whether returned semantic answers were reusable. Recall asks how many safe non-exact reuse opportunities were actually reused.",
        "The recall denominator includes unsupported-but-labeled-safe paraphrases with an available canonical answer; bypassing them is counted as a missed opportunity, not hidden.",
        "Matching the literal reference answer checks cached output against the current fictional source. High mock-answer agreement is expected by construction, not an LLM quality finding.",
        "Zero observed false positives in this small, implementation-aware fixture is not proof of production safety or achievement of the planned 99% real-world precision gate.",
        "", "## Measured local latency", "",
        "| Workload | Outcome | Samples | Median ms | p95 ms |", "| --- | --- | ---: | ---: | ---: |"]
    for name, summary in results["workloads"].items():
        for outcome, timing in summary["latency"].items():
            lines.append(f"| {name} | {outcome} | {timing['count']} | {timing['median_ms']:.3f} | {timing['p95_ms']:.3f} |")
    lines += ["", "An instant fake LLM can be faster than a database lookup. These timings cannot establish real provider latency savings.",
        "", "## Threshold diagnostics (not calibration)", "",
        "| Threshold | Semantic hits | Semantic precision | Broad semantic recall | False positives |", "| ---: | ---: | ---: | ---: | ---: |"]
    for threshold, summary in results["threshold_sweep"].items():
        lines.append(f"| {threshold} | {summary['outcomes'].get('semantic_hit', 0)} | {pct(summary['semantic_precision'])} | {pct(summary['semantic_recall'])} | {summary['semantic_false_positives']} |")
    lines += ["", "The deployed default remains 0.95. Handcrafted vectors and reused diagnostic examples cannot justify choosing a production threshold.",
              "A future approved real-model study needs separate tuning and held-out question families.",
              "", "## Tenant/configuration/freshness probes", "",
              "| Probe | HTTP | Cache outcome | Safeguard held |", "| --- | ---: | --- | --- |"]
    for row in results["compatibility"]:
        lines.append(f"| {row['scenario']} | {row['http_status']} | {row['cache_status']} | {row['passed']} |")
    lines += ["", "These probes judge refusal to reuse incompatible cached content; the fake generator is not an oracle for changed-source answer quality.",
              "", "## Dependency failures", "",
              "| Scenario | Injection | HTTP | Wall ms | Expected outcome held |", "| --- | --- | ---: | ---: | --- |"]
    for row in results["failures"]:
        lines.append(f"| {row['scenario']} | {row['injection']} | {row['http_status']} | {row['wall_ms']:.3f} | {row['passed']} |")
    lines += ["", "The CLI pauses only its own isolated PostgreSQL container to measure an actual unresponsive server, then unpauses it.",
              "Embedding and LLM failures are immediate application-boundary injections, not measurements of actual OpenAI outage durations.",
              "Timeout enforcement and SDK error translation are independently covered by the automated test suite.",
              "", "## Usage and cost — estimates only"]
    estimate = results["cost_estimate"]
    baseline_usage = results["workloads"]["warm_uncached"]
    lines += ["", "Actual OpenAI API calls: **0**. Actual API token usage: **unavailable**.",
        "Token estimates use ceil(characters / 4), not a model tokenizer. Prompt and answer lengths are included; message framing/reasoning tokens are not.",
        "Illustrative rates are **$1 per million tokens for each of input, output and embeddings**. These are deliberately hypothetical, not published model prices.",
        f"Warm uncached estimated input/output tokens: {baseline_usage['estimated_input_tokens']} / {baseline_usage['estimated_output_tokens']}.",
        f"Warm semantic estimated input/output/embedding tokens: {warm['estimated_input_tokens']} / {warm['estimated_output_tokens']} / {warm['estimated_embedding_tokens']}.",
        f"Illustrative baseline cost: ${estimate['baseline_usd']:.6f}; cache scenario: ${estimate['cached_usd']:.6f}; difference: ${estimate['estimated_savings_usd']:.6f} ({pct(estimate['estimated_savings_fraction'])}).",
        "Formula: generation input × input rate + generation output × output rate + embedding input × embedding rate; divide by one million.",
        "Excludes hosting/database costs, seed warmup, provider prompt caching, retries, and unknown failure billing. This is not a measured bill or net operational savings.",
        "", "## Performance change and recommendations"]
    if baseline:
        old = baseline["metadata"]["semantic_selected_columns"]
        new = meta["semantic_selected_columns"]
        lines += ["", f"Recorded SQL projection before optimization: {len(old)} columns, raw embedding returned: {'embedding' in old}.",
                  f"After optimization: {len(new)} columns, raw embedding returned: {'embedding' in new}.",
                  "The implementation now returns only validation fields and the computed similarity. PostgreSQL still uses the vector for ranking; every safety filter and final recheck remains.",
                  "This removes unnecessary vector/timestamp result materialization. No numeric latency improvement is claimed from the sequential, small, three-dimensional experiment."]
    lines += ["", "1. Keep the conservative eligibility rules; expand only with reviewed conditions and independent evaluation labels.",
              "2. After approval, evaluate the real embedding model and generation quality on a held-out workload. Do not tune on this diagnostic set and call it held out.",
              "3. Measure realistic traffic, production dimensions, concurrency, and provider latency before adding approximate indexes or promising savings.",
              "4. Investigate connection pooling: observed per-request DB connection counts are recorded, but its benefit and lifecycle/security tradeoffs have not been tested here.",
              "5. Before external deployment, independently review authentication, database grants, transport encryption, secret rotation, backups, distributed limits, and operational ownership. This local build serves one credential-bound company per application process.",
              "6. Tenant-scoped cleanup, an admission-time entry cap, and a 45-second handler deadline now exist. Measure them under realistic concurrent traffic; blocking database work can finish after HTTP cancellation.",
              "", "## Complete test suite"]
    match = re.findall(r"\d+ passed[^\r\n]*", test_output or "")
    lines += ["", f"Recorded result: **{match[-1].strip(' =')}**." if match else "Test results not attached to this report; do not assume a pass.",
              "The suite uses --run-postgres; its opt-in database tests run against isolated real PostgreSQL, with live SDK client guards enabled.",
              "No SQLite substitute, paid calls, or external deployment was used."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="evaluation/results.json")
    parser.add_argument("--baseline", default="evaluation/baseline.json")
    parser.add_argument("--tests", default="evaluation/test_results.txt")
    parser.add_argument("--output", default="EVALUATION_REPORT.md")
    args = parser.parse_args()
    baseline = json.loads(Path(args.baseline).read_text()) if Path(args.baseline).exists() else None
    tests = Path(args.tests).read_text(encoding="utf-8") if Path(args.tests).exists() else None
    Path(args.output).write_text(render(json.loads(Path(args.results).read_text()), baseline, tests), encoding="utf-8")


if __name__ == "__main__":
    main()
