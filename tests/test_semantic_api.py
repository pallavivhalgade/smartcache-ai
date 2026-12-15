"""Exercise exact-first routing, semantic fallback, and closed meaning rules."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.embeddings import EmbeddingError, QuestionEmbedding
from app.exact_cache import prepare_scope
from app.llm import build_instructions, load_faq
from app.main import app


QUESTION = "What is the process for returning shoes I have not worn?"


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setenv("CACHE_TENANT_ID", str(uuid4()))
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    monkeypatch.setenv("OPENAI_EMBEDDING_DIMENSIONS", "3")
    scope, _ = prepare_scope(QUESTION)
    exact, semantic = Mock(), Mock()
    exact.lookup.return_value = None
    semantic.lookup.return_value = scope.approved_answer
    vector = QuestionEmbedding((1.0, 0.0, 0.0), "text-embedding-3-small", 3)
    embedder = SimpleNamespace(embed=AsyncMock(return_value=vector))
    generator = SimpleNamespace(
        settings=Settings(openai_model="fictional-test-model"),
        instructions=build_instructions(load_faq()),
        generate_answer=AsyncMock(return_value=scope.approved_answer),
    )
    monkeypatch.setattr("app.main.create_cache_store", lambda: exact)
    monkeypatch.setattr("app.semantic_cache.create_semantic_store", lambda: semantic)
    monkeypatch.setattr("app.semantic_cache.create_embedding_provider", lambda: embedder)
    monkeypatch.setattr("app.main.create_provider", lambda: generator)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, exact=exact, semantic=semantic, embedder=embedder,
                              generator=generator, scope=scope, vector=vector)


def test_exact_hit_skips_both_embedding_and_generation(setup):
    setup.exact.lookup.return_value = setup.scope.approved_answer
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_status"] == "exact_hit"
    setup.embedder.embed.assert_not_awaited()
    setup.generator.generate_answer.assert_not_awaited()


def test_semantic_hit_after_exact_miss_skips_generation(setup):
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["cache_status"] == "semantic_hit"
    setup.exact.lookup.assert_called_once()
    setup.embedder.embed.assert_awaited_once_with(QUESTION)
    setup.semantic.lookup.assert_called_once_with(setup.scope, setup.vector, 0.95)
    setup.generator.generate_answer.assert_not_awaited()
    setup.exact.save.assert_not_called()


def test_semantic_miss_stores_admitted_answer_and_vector_together(setup):
    setup.semantic.lookup.return_value = None
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_status"] == "miss"
    setup.exact.save.assert_called_once_with(setup.scope, setup.scope.approved_answer, embedding=setup.vector)
    setup.generator.generate_answer.assert_awaited_once()


@pytest.mark.parametrize("failure", ["embedding_timeout", "embedding_provider_failure", "embedding_unconfigured"])
def test_embedding_failure_preserves_exact_only_storage(setup, failure):
    setup.embedder.embed.side_effect = EmbeddingError(failure)
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["semantic_reason"] == failure
    setup.exact.save.assert_called_once_with(setup.scope, setup.scope.approved_answer)
    setup.semantic.lookup.assert_not_called()


def test_semantic_database_failure_generates_without_another_write(setup):
    setup.semantic.lookup.side_effect = SQLAlchemyError("private-database-error")
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["semantic_reason"] == "semantic_database_unavailable"
    assert "private" not in response.text
    setup.generator.generate_answer.assert_awaited_once()
    setup.exact.save.assert_not_called()


def test_disabled_semantic_cache_preserves_exact_flow(setup, monkeypatch):
    monkeypatch.setenv("SEMANTIC_CACHE_ENABLED", "false")
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["semantic_reason"] == "disabled"
    setup.embedder.embed.assert_not_awaited()
    setup.exact.save.assert_called_once_with(setup.scope, setup.scope.approved_answer)


def test_invalid_threshold_falls_back_safely(setup, monkeypatch):
    monkeypatch.setenv("SEMANTIC_SIMILARITY_THRESHOLD", "nan")
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["semantic_reason"] == "invalid_semantic_configuration"
    setup.embedder.embed.assert_not_awaited()


def test_unapproved_generated_answer_never_stores_embedding(setup):
    setup.semantic.lookup.return_value = None
    setup.generator.generate_answer.return_value = "A fictional personal order 48321 answer."
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_reason"] == "answer_or_context_not_admitted"
    setup.exact.save.assert_not_called()


@pytest.mark.parametrize("question", [
    "Can I return shoes that I have NOT left unworn?",
    "What is the process for returning shoes I have not worn? My order is 48321.",
    "Can I return opened items?", "Can I return unopened items?", "What about that one?",
])
def test_unknown_conditions_or_private_questions_never_embed(setup, question):
    response = setup.client.post("/ask", json={"question": question})
    assert response.json()["cache_status"] == "bypass"
    setup.embedder.embed.assert_not_awaited()
    setup.exact.lookup.assert_not_called()


def test_configurable_threshold_is_passed_to_search(setup, monkeypatch):
    monkeypatch.setenv("SEMANTIC_SIMILARITY_THRESHOLD", "0.99")
    assert setup.client.post("/ask", json={"question": QUESTION}).status_code == 200
    setup.semantic.lookup.assert_called_once_with(setup.scope, setup.vector, 0.99)


def test_exact_database_failure_skips_embedding(setup):
    setup.exact.lookup.side_effect = SQLAlchemyError("private")
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["cache_reason"] == "database_unavailable"
    setup.embedder.embed.assert_not_awaited()


def test_threshold_change_during_search_prevents_reuse(setup, monkeypatch):
    def changed_threshold(*args):
        monkeypatch.setenv("SEMANTIC_SIMILARITY_THRESHOLD", "0.999")
        return setup.scope.approved_answer

    setup.semantic.lookup.side_effect = changed_threshold
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_status"] == "miss"
    assert response.json()["semantic_reason"] == "semantic_configuration_changed"
    setup.generator.generate_answer.assert_awaited_once()
