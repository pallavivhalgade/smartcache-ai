"""Real pgvector cosine search with deterministic synthetic vectors, no API calls."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, select, update

from app import crud
from app.config import Settings
from app.database import session_scope
from app.embeddings import QuestionEmbedding
from app.exact_cache import ExactCache, prepare_scope
from app.llm import build_instructions, load_faq
from app.main import app
from app.models import CacheEntry, Tenant
from app.semantic_cache import SemanticCache, SemanticCandidate, safe_candidate


QUERY = "What is the process for returning shoes I have not worn?"
CANONICAL = "How do I return unworn shoes?"
ALIAS = "How can I send back shoes that are still unworn?"
WORN = "Can I return shoes worn outside?"
PASSWORD = "How do I reset my password?"


@pytest.fixture
def setup(database_engine, monkeypatch):
    with session_scope(database_engine) as session:
        first = crud.create_tenant(session, "Fictional Semantic Northstar").id
        second = crud.create_tenant(session, "Fictional Semantic Lakeside").id
    monkeypatch.setenv("CACHE_TENANT_ID", str(first))
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    monkeypatch.setenv("OPENAI_EMBEDDING_DIMENSIONS", "3")
    scope, _ = prepare_scope(QUERY)
    exact = ExactCache(engine_factory=lambda: database_engine)
    semantic = SemanticCache(engine_factory=lambda: database_engine)
    vector = QuestionEmbedding((1.0, 0.0, 0.0), "text-embedding-3-small", 3)

    def seed(question, values=(1.0, 0.0, 0.0)):
        source, _ = prepare_scope(question)
        exact.save(source, source.approved_answer, embedding=replace(vector, vector=values))
        return source

    try:
        yield SimpleNamespace(engine=database_engine, first=first, second=second,
                              scope=scope, exact=exact, semantic=semantic, vector=vector, seed=seed)
    finally:
        with session_scope(database_engine) as session:
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id.in_([first, second])))
            session.execute(delete(Tenant).where(Tenant.id.in_([first, second])))


def test_cosine_similarity_round_trip_and_threshold(setup):
    setup.seed(CANONICAL, (0.5, 0.8660254, 0.0))
    candidates = setup.semantic.candidates(setup.scope, setup.vector)
    assert len(candidates) == 1
    assert candidates[0].similarity == pytest.approx(0.5, abs=1e-6)
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.95) is None
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.49) == setup.scope.approved_answer
    with session_scope(setup.engine) as session:
        entry = session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == setup.first))
        assert list(entry.embedding) == pytest.approx([0.5, 0.8660254, 0.0])
        assert entry.embedding_dimensions == 3
        assert entry.embedding_model == "text-embedding-3-small"


def test_top_three_order_and_independent_meaning_gate(setup):
    setup.seed(WORN, (1.0, 0.0, 0.0))
    setup.seed(PASSWORD, (0.99, 0.01, 0.0))
    setup.seed(CANONICAL, (0.98, 0.02, 0.0))
    setup.seed(ALIAS, (0.97, 0.03, 0.0))
    candidates = setup.semantic.candidates(setup.scope, setup.vector)
    assert [candidate.question for candidate in candidates] == [WORN, PASSWORD, CANONICAL]
    assert len(candidates) == 3
    assert candidates[0].similarity == pytest.approx(1.0)
    assert not safe_candidate(setup.scope, candidates[0], setup.vector, 0.95)
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.95) == setup.scope.approved_answer


def test_no_fourth_candidate_fallback(setup):
    # Three incompatible but very similar questions consume the requested top-K.
    for question in (WORN, "Are shoes worn outdoors eligible for a return?", PASSWORD):
        setup.seed(question)
    setup.seed(CANONICAL, (0.99, 0.01, 0.0))
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.95) is None


def test_tenant_isolation_even_with_identical_vectors(setup, monkeypatch):
    monkeypatch.setenv("CACHE_TENANT_ID", str(setup.second))
    setup.seed(CANONICAL)
    monkeypatch.setenv("CACHE_TENANT_ID", str(setup.first))
    assert setup.semantic.candidates(setup.scope, setup.vector) == []
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.95) is None


@pytest.mark.parametrize("change", ["expired", "context", "embedding-model", "version", "dimension"])
def test_incompatible_rows_are_filtered_before_cosine_reuse(setup, change):
    setup.seed(CANONICAL)
    if change == "expired":
        values = {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}
    elif change == "context":
        values = {"semantic_context_key": "0" * 64}
    elif change == "embedding-model":
        values = {"embedding_model": "different-embedding-model"}
    elif change == "version":
        values = {"embedding_version": "different-preprocessing"}
    else:
        values = {"embedding": [1.0, 0.0], "embedding_dimensions": 2}
    with session_scope(setup.engine) as session:
        session.execute(update(CacheEntry).where(CacheEntry.tenant_id == setup.first).values(**values))
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.95) is None


@pytest.mark.parametrize("change", ["faq", "prompt", "generation-model", "output-budget"])
def test_generation_context_must_match(setup, monkeypatch, change):
    setup.seed(CANONICAL)
    if change == "faq":
        changed = load_faq().replace("30 days", "14 days")
        monkeypatch.setattr("app.exact_cache.load_faq", lambda: changed)
    elif change == "prompt":
        monkeypatch.setattr("app.exact_cache.build_instructions", lambda faq: "Changed prompt " + faq)
    elif change == "generation-model":
        monkeypatch.setenv("OPENAI_MODEL", "different-fictional-model")
    else:
        monkeypatch.setenv("OPENAI_MAX_OUTPUT_TOKENS", "2048")
    current, _ = prepare_scope(QUERY)
    assert setup.semantic.lookup(current, setup.vector, 0.95) is None


def test_current_row_is_rechecked_after_candidate_retrieval(setup, monkeypatch):
    setup.seed(CANONICAL)
    original = setup.semantic.candidates

    def expire_after_retrieval(scope, embedding):
        result = original(scope, embedding)
        with session_scope(setup.engine) as session:
            session.execute(update(CacheEntry).where(CacheEntry.tenant_id == setup.first).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)
            ))
        return result

    monkeypatch.setattr(setup.semantic, "candidates", expire_after_retrieval)
    assert setup.semantic.lookup(setup.scope, setup.vector, 0.95) is None


def test_crud_edits_clear_vector_eligibility(setup):
    setup.seed(CANONICAL)
    with session_scope(setup.engine) as session:
        entry = session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == setup.first))
        crud.update_cache_entry(session, setup.first, entry.id, question=CANONICAL, answer=entry.answer)
    assert setup.semantic.candidates(setup.scope, setup.vector) == []


def test_nonadmitted_answers_never_store_vectors(setup):
    with pytest.raises(ValueError):
        setup.exact.save(setup.scope, "A private fictional order 48321 answer", embedding=setup.vector)
    assert setup.semantic.candidates(setup.scope, setup.vector) == []


def test_exact_hit_still_works_for_row_without_embedding(setup):
    setup.exact.save(setup.scope, setup.scope.approved_answer)
    assert setup.exact.lookup(setup.scope) == setup.scope.approved_answer
    assert setup.semantic.candidates(setup.scope, setup.vector) == []


def test_http_exact_then_semantic_flow_with_real_pgvector(setup, monkeypatch):
    generator = SimpleNamespace(
        settings=Settings(openai_model="fictional-test-model"),
        instructions=build_instructions(load_faq()),
        generate_answer=AsyncMock(return_value=setup.scope.approved_answer),
    )
    embedder = SimpleNamespace(embed=AsyncMock(return_value=setup.vector))
    monkeypatch.setattr("app.main.create_cache_store", lambda: setup.exact)
    monkeypatch.setattr("app.main.create_provider", lambda: generator)
    monkeypatch.setattr("app.semantic_cache.create_semantic_store", lambda: setup.semantic)
    monkeypatch.setattr("app.semantic_cache.create_embedding_provider", lambda: embedder)
    with TestClient(app) as client:
        first = client.post("/ask", json={"question": CANONICAL})
        second = client.post("/ask", json={"question": CANONICAL})
        third = client.post("/ask", json={"question": QUERY})
    assert [r.status_code for r in (first, second, third)] == [200, 200, 200]
    assert [r.json()["cache_status"] for r in (first, second, third)] == ["miss", "exact_hit", "semantic_hit"]
    assert generator.generate_answer.await_count == 1
    assert embedder.embed.await_count == 2


@pytest.mark.parametrize("change", ["tenant", "answer", "question", "expiry", "exact-key", "score", "nan"])
def test_candidate_gate_rejects_incompatible_data_even_at_high_similarity(setup, change):
    source = setup.seed(CANONICAL)
    candidate = SemanticCandidate(
        uuid4(), setup.first, CANONICAL, source.approved_answer, source.exact_key,
        source.context_key, setup.vector.model, 3, setup.vector.version,
        datetime.now(timezone.utc) + timedelta(hours=1), 1.0,
    )
    assert safe_candidate(setup.scope, candidate, setup.vector, 0.95)
    changes = {
        "tenant": {"tenant_id": setup.second},
        "answer": {"answer": "Private fictional account information"},
        "question": {"question": WORN},
        "expiry": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)},
        "exact-key": {"exact_key": "0" * 64},
        "score": {"similarity": 0.94}, "nan": {"similarity": float("nan")},
    }
    assert not safe_candidate(setup.scope, replace(candidate, **changes[change]), setup.vector, 0.95)
