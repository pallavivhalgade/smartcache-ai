"""Explicit metric denominators; undefined precision/recall is null, not 100%."""

from collections import Counter, defaultdict
import math
from statistics import median


def fraction(numerator, denominator):
    return numerator / denominator if denominator else None


def latency_summary(values):
    if not values:
        return {"count": 0, "median_ms": None, "p95_ms": None}
    ordered = sorted(values)
    return {"count": len(values), "median_ms": median(values),
            "p95_ms": ordered[max(0, math.ceil(0.95 * len(values)) - 1)]}


def token_estimate(text):
    # A deliberately rough, disclosed English-text heuristic, not a tokenizer.
    return math.ceil(len(text) / 4)


def summarize(rows):
    outcomes = Counter(row["cache_status"] for row in rows)
    hits = [row for row in rows if row["cache_status"] in ("exact_hit", "semantic_hit")]
    semantic = [row for row in rows if row["cache_status"] == "semantic_hit"]
    opportunities = [row for row in rows if row["semantic_opportunity"]]
    true_positive = sum(row["correct_reuse"] for row in semantic)
    false_positive = sum(not row["correct_reuse"] for row in semantic)
    false_negative = sum(row["cache_status"] != "semantic_hit" for row in opportunities)
    groups = defaultdict(list)
    for row in rows:
        groups[row["cache_status"]].append(row["wall_ms"])
    decisions = [row for row in rows if row["cache_status"] != "exact_hit"]
    return {
        "requests": len(rows), "outcomes": dict(outcomes),
        "exact_hit_rate": fraction(outcomes["exact_hit"], len(rows)),
        "semantic_hit_rate": fraction(outcomes["semantic_hit"], len(rows)),
        "policy_eligible_requests": sum(row["policy_eligible"] for row in rows),
        "semantic_true_positives": true_positive, "semantic_false_positives": false_positive,
        "semantic_false_negatives": false_negative, "semantic_opportunities": len(opportunities),
        "semantic_precision": fraction(true_positive, len(semantic)),
        "semantic_decision_accuracy": fraction(sum(
            (row["cache_status"] == "semantic_hit") == row["semantic_opportunity"] for row in decisions
        ), len(decisions)),
        "semantic_decision_count": len(decisions),
        "semantic_recall": fraction(sum(row["cache_status"] == "semantic_hit" for row in opportunities), len(opportunities)),
        "cached_answer_correctness": fraction(sum(row["correct_reuse"] for row in hits), len(hits)),
        "false_positive_reuse_all_paths": sum(not row["correct_reuse"] for row in hits),
        "mock_answer_agreement": fraction(sum(row["answer_correct"] for row in rows), len(rows)),
        "generation_calls": sum(row["generation_calls"] for row in rows),
        "embedding_calls": sum(row["embedding_calls"] for row in rows),
        "sensitive_embedding_calls": sum(row["embedding_calls"] for row in rows if row["category"] in ("sensitive", "unsafe_instruction")),
        "estimated_input_tokens": sum(row["estimated_input_tokens"] for row in rows),
        "estimated_output_tokens": sum(row["estimated_output_tokens"] for row in rows),
        "estimated_embedding_tokens": sum(row["estimated_embedding_tokens"] for row in rows),
        "latency": {name: latency_summary(values) for name, values in groups.items()},
    }


def cost_scenario(baseline, cached, input_rate=1.0, output_rate=1.0, embedding_rate=1.0):
    """Rates are hypothetical USD/million tokens, never claimed provider prices."""
    rates = (input_rate, output_rate, embedding_rate)
    if any(not math.isfinite(value) or value < 0 for value in rates):
        raise ValueError("Illustrative prices must be finite and nonnegative")

    def cost(summary):
        return (summary["estimated_input_tokens"] * input_rate
                + summary["estimated_output_tokens"] * output_rate
                + summary["estimated_embedding_tokens"] * embedding_rate) / 1_000_000

    before, after = cost(baseline), cost(cached)
    return {"label": "ILLUSTRATIVE ESTIMATE: not actual usage or provider pricing",
            "usd_per_million": {"input": input_rate, "output": output_rate, "embedding": embedding_rate},
            "baseline_usd": before, "cached_usd": after, "estimated_savings_usd": before - after,
            "estimated_savings_fraction": fraction(before - after, before),
            "excludes": "database, hosting, seed warmup, retries, provider prompt caching; failure billing unknown"}
