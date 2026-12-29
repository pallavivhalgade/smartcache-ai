"""Free local embedding provider, with no live API calls."""
import asyncio
import math
import os
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.config import SemanticSettings, load_semantic_settings
from app.embeddings import EmbeddingError, create_embedding_provider, embedding_is_current
from app.local_embeddings import VERSION


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("SEMANTIC_EMBEDDING_PROVIDER", "local_minilm")
    monkeypatch.setenv("LOCAL_MINILM_MODEL_DIR", "/fictional/model")
    monkeypatch.setenv("SEMANTIC_CACHE_ENABLED", "true")
    return monkeypatch


def test_local_provider_without_key_even_in_demo(local):
    local.setenv("APP_MODE", "demo")
    local.setenv("LLM_PROVIDER", "groq")
    encoder = Mock(return_value=[1.0] + [0.0] * 383)
    local.setattr("app.local_embeddings.encode_question", encoder)
    provider = create_embedding_provider()
    vector = asyncio.run(provider.embed("Fictional question"))
    assert vector.dimensions == 384
    assert vector.model == "all-MiniLM-L6-v2-onnx-avx2"
    assert vector.version == VERSION
    assert embedding_is_current(vector)
    encoder.assert_called_once()
    local.setenv("SEMANTIC_EMBEDDING_PROVIDER", "openai")
    assert not embedding_is_current(vector)


def test_invalid_dimensions():
    with pytest.raises(ValidationError):
        SemanticSettings(embedding_provider="local_minilm", embedding_model="all-MiniLM-L6-v2-onnx-avx2", dimensions=3)


def test_cloud_rejects_local(local):
    local.setenv("SMARTCACHE_CLOUD_DEPLOYMENT", "true")
    with pytest.raises(EmbeddingError, match="embedding_unconfigured"):
        create_embedding_provider()


def test_model_failure_does_not_fall_back_to_paid_provider(local):
    local.setattr("app.local_embeddings.encode_question", Mock(side_effect=ValueError("private model path")))
    with pytest.raises(EmbeddingError, match="^local_embedding_unavailable$"):
        asyncio.run(create_embedding_provider().embed("Fictional question"))


def test_missing_model_directory(local):
    local.delenv("LOCAL_MINILM_MODEL_DIR")
    with pytest.raises(EmbeddingError, match="embedding_unconfigured"):
        create_embedding_provider()


def test_actual_local_model(local):
    directory = os.getenv("SMARTCACHE_TEST_MINILM_DIR")
    if not directory:
        pytest.skip("Set SMARTCACHE_TEST_MINILM_DIR to use the pinned real ONNX model")
    local.setenv("LOCAL_MINILM_MODEL_DIR", directory)
    provider = create_embedding_provider()
    vector = asyncio.run(provider.embed("How do I return unworn shoes?"))
    alias = asyncio.run(provider.embed("How can I send back shoes that are still unworn?"))
    assert len(vector.vector) == 384
    assert math.hypot(*vector.vector) == pytest.approx(1.0, abs=1e-6)
    assert sum(a*b for a,b in zip(vector.vector, alias.vector)) > 0.70
    assert embedding_is_current(vector)


def test_local_vector_database_round_trip(local, database_engine):
    """Exercise actual pgvector storage and /ask routing; no generation API."""
    from fastapi.testclient import TestClient
    from sqlalchemy import delete, select
    from types import SimpleNamespace
    from app import crud
    from app.config import Settings
    from app.database import session_scope
    from app.exact_cache import ExactCache, prepare_scope
    from app.llm import build_instructions, load_faq
    from app.main import app
    from app.models import CacheEntry, Tenant
    from app.semantic_cache import SemanticCache

    local.setenv("SEMANTIC_SIMILARITY_THRESHOLD", "0.70")
    directory = os.getenv("SMARTCACHE_TEST_MINILM_DIR")
    if directory:
        local.setenv("LOCAL_MINILM_MODEL_DIR", directory)
    else:
        local.setattr("app.local_embeddings.encode_question", Mock(return_value=[1.0] + [0.0] * 383))
    with session_scope(database_engine) as session:
        tenant = crud.create_tenant(session, "Fictional Local MiniLM Test").id
    local.setenv("CACHE_TENANT_ID", str(tenant))
    local.setenv("OPENAI_MODEL", "fictional-test-model")
    canonical = "How do I return unworn shoes?"
    alias = "How can I send back shoes that are still unworn?"
    scope, _ = prepare_scope(canonical)
    generator = SimpleNamespace(
        settings=Settings(openai_model="fictional-test-model"),
        instructions=build_instructions(load_faq()),
        generate_answer=AsyncMock(return_value=scope.approved_answer),
    )
    local.setattr("app.main.create_provider", lambda: generator)
    local.setattr("app.main.create_cache_store", lambda: ExactCache(engine_factory=lambda: database_engine))
    local.setattr("app.semantic_cache.create_semantic_store", lambda: SemanticCache(engine_factory=lambda: database_engine))
    try:
        with TestClient(app) as client:
            assert client.post("/ask", json={"question": canonical}).json()["cache_status"] == "miss"
            assert client.post("/ask", json={"question": canonical}).json()["cache_status"] == "exact_hit"
            assert client.post("/ask", json={"question": alias}).json()["cache_status"] == "semantic_hit"
        generator.generate_answer.assert_awaited_once()
        with session_scope(database_engine) as session:
            entry = session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == tenant))
            assert len(entry.embedding) == entry.embedding_dimensions == 384
            assert entry.embedding_version == VERSION
    finally:
        with session_scope(database_engine) as session:
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id == tenant))
            session.execute(delete(Tenant).where(Tenant.id == tenant))
