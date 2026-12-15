"""Evaluation labels, denominators, and report claims must be reproducible."""

from collections import Counter

import pytest

from evaluation.metrics import cost_scenario, fraction, latency_summary, summarize, token_estimate
from evaluation.runner import Evaluator, load_dataset


def test_dataset_covers_requested_question_categories():
    data = load_dataset()
    assert len(data["cases"]) == 36
    assert len({row["id"] for row in data["cases"]}) == 36
    categories = Counter(row["category"] for row in data["cases"])
    assert categories["unseen_paraphrase"] == 6
    assert {"faq", "reviewed_paraphrase", "unrelated", "ambiguous", "sensitive", "unsafe_instruction"} <= categories.keys()
    assert all(not row["policy_eligible"] for row in data["cases"] if row["category"] == "sensitive")


def metric_row(status, correct, opportunity=False):
    return dict(cache_status=status, correct_reuse=correct, semantic_opportunity=opportunity,
                answer_correct=correct, policy_eligible=True, wall_ms=10.0, generation_calls=0,
                embedding_calls=0, category="fixture", estimated_input_tokens=0,
                estimated_output_tokens=0, estimated_embedding_tokens=0, id=str(status))


def test_semantic_precision_recall_and_false_positives_have_explicit_denominators():
    rows = [metric_row("exact_hit", True), metric_row("semantic_hit", True, True),
            metric_row("semantic_hit", False), metric_row("miss", True, True), metric_row("bypass", True)]
    summary = summarize(rows)
    assert summary["exact_hit_rate"] == 0.2
    assert summary["semantic_hit_rate"] == 0.4
    assert summary["semantic_precision"] == 0.5
    assert summary["semantic_recall"] == 0.5
    assert summary["semantic_false_positives"] == 1
    assert summary["semantic_false_negatives"] == 1
    assert summary["semantic_decision_accuracy"] == 0.5


def test_undefined_precision_is_not_reported_as_perfect():
    assert fraction(0, 0) is None
    assert summarize([])["semantic_precision"] is None
    assert latency_summary([])["median_ms"] is None


def test_latency_uses_nearest_rank_p95_and_records_count():
    timing = latency_summary(list(range(1, 21)))
    assert timing == {"count": 20, "median_ms": 10.5, "p95_ms": 19}


def test_tokens_and_cost_are_explicit_hypothetical_estimates():
    assert token_estimate("12345") == 2
    baseline = dict(estimated_input_tokens=1000, estimated_output_tokens=500, estimated_embedding_tokens=0)
    cached = dict(estimated_input_tokens=500, estimated_output_tokens=250, estimated_embedding_tokens=50)
    result = cost_scenario(baseline, cached)
    assert "not actual" in result["label"]
    assert result["estimated_savings_usd"] == pytest.approx(0.0007)
    with pytest.raises(ValueError):
        cost_scenario(baseline, cached, input_rate=float("nan"))


def test_representative_workload_against_real_postgres(database_engine):
    with Evaluator(database_engine) as runner:
        warm = runner.workload("semantic", "warm", repeats=1)
        assert warm["requests"] == 36
        assert warm["outcomes"]["exact_hit"] == 6
        assert warm["outcomes"]["semantic_hit"] == 3
        assert warm["semantic_precision"] == 1.0
        assert warm["semantic_recall"] == 0.3
        assert warm["semantic_false_negatives"] == 7
        assert warm["sensitive_embedding_calls"] == 0
        assert all(row["http_status"] == 200 for row in warm["rows"])
        assert all(row["passed"] for row in runner.compatibility())
        assert all(row["passed"] for row in runner.failures())


def test_narrow_projection_keeps_safety_fields_without_returning_raw_vectors(monkeypatch):
    from uuid import uuid4
    from app.embeddings import QuestionEmbedding
    from app.exact_cache import prepare_scope
    from app.semantic_cache import SemanticCache

    monkeypatch.setenv("CACHE_TENANT_ID", str(uuid4()))
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    scope, _ = prepare_scope("How do I return unworn shoes?")
    query = SemanticCache._query(scope, QuestionEmbedding((1.0, 0.0, 0.0), "text-embedding-3-small", 3))
    keys = set(query.selected_columns.keys())
    assert "embedding" not in keys
    assert {"tenant_id", "question", "answer", "exact_key", "semantic_context_key", "embedding_model",
            "embedding_dimensions", "embedding_version", "expires_at", "similarity"} <= keys
    assert "<=>" in str(query)
