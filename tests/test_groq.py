"""Mocked Groq adapter and actual tenant-scoped PostgreSQL reuse; no live calls."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError, RateLimitError
from openai.types.responses import Response
from sqlalchemy import delete

from app.config import Settings, load_settings, load_semantic_settings
from app.database import session_scope
from app.exact_cache import ExactCache, prepare_scope, still_current
from app.llm import GroqProvider, LLMError, create_provider
from app.main import app
from app.models import CacheEntry, Tenant

MODEL = "openai/gpt-oss-20b"
SECRET = "fictional-groq-value-not-a-real-key"
QUESTION = "How do I return unworn shoes?"


def response(text="Fictional answer", status="completed"):
    return Response.model_validate({
        "id": "resp_fictional_groq", "object": "response", "created_at": 0,
        "model": MODEL, "status": status, "parallel_tool_calls": False,
        "tool_choice": "auto", "tools": [],
        "output": [{"id": "msg_fake", "type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": text, "annotations": []}]}],
        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                  "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
    })


@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    monkeypatch.setenv("GROQ_MODEL", MODEL)
    create = AsyncMock(return_value=response())
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=SimpleNamespace(responses=SimpleNamespace(create=create)))
    context.__aexit__ = AsyncMock(return_value=False)
    constructor = Mock(return_value=context)
    monkeypatch.setattr("app.llm.AsyncOpenAI", constructor)
    return SimpleNamespace(create=create, constructor=constructor, context=context)


def test_groq_uses_only_its_own_key_endpoint_and_supported_parameters(groq, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fictional-openai-must-not-be-sent-to-groq")
    provider = create_provider()
    assert isinstance(provider, GroqProvider)
    assert asyncio.run(provider.generate_answer("Fictional question")) == "Fictional answer"
    groq.constructor.assert_called_once_with(api_key=SECRET, base_url="https://api.groq.com/openai/v1", timeout=30.0, max_retries=0)
    groq.create.assert_awaited_once_with(model=MODEL, instructions=provider.instructions,
                                       input="Fictional question", max_output_tokens=1024)
    assert "store" not in groq.create.call_args.kwargs
    assert provider.usage == {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
    groq.context.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("text,status", [("", "completed"), (" \n", "completed"), ("partial", "incomplete"), ("partial", "failed")])
def test_empty_and_incomplete_groq_output_is_never_accepted(groq, text, status):
    groq.create.return_value = response(text, status)
    with pytest.raises(LLMError) as caught:
        asyncio.run(create_provider().generate_answer("Fictional question"))
    assert caught.value.status_code == 502
    groq.context.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("error_type,status,expected", [(AuthenticationError,401,503), (RateLimitError,429,503), (APIStatusError,500,502)])
def test_groq_failures_are_sanitized_and_never_fall_back_to_openai(groq, error_type, status, expected):
    upstream = httpx2.Response(status, request=httpx2.Request("POST", "https://api.groq.com/openai/v1/responses"))
    groq.create.side_effect = error_type("private-groq-detail-and-secret", response=upstream, body={"secret": SECRET})
    with pytest.raises(LLMError) as caught:
        asyncio.run(create_provider().generate_answer("Fictional question"))
    assert caught.value.status_code == expected
    assert "private" not in caught.value.detail and SECRET not in caught.value.detail
    assert groq.constructor.call_count == 1
    assert groq.create.await_count == 1


@pytest.mark.parametrize("error_type,expected", [(APITimeoutError,504), (APIConnectionError,502)])
def test_groq_network_errors_are_controlled(groq, error_type, expected):
    groq.create.side_effect = error_type(request=httpx2.Request("POST", "https://api.groq.com/openai/v1/responses"))
    with pytest.raises(LLMError) as caught:
        asyncio.run(create_provider().generate_answer("Fictional question"))
    assert caught.value.status_code == expected


def test_groq_timeout_and_output_budget_are_configurable(groq, monkeypatch):
    monkeypatch.setenv("GROQ_TIMEOUT_SECONDS", "0.01")
    monkeypatch.setenv("GROQ_MAX_OUTPUT_TOKENS", "2048")
    provider = create_provider()
    assert provider.settings.generation_max_output_tokens == 2048
    async def slow(**kwargs):
        await asyncio.sleep(60)
    groq.create.side_effect = slow
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Fictional question"))
    assert caught.value.status_code == 504
    groq.context.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("missing", ["GROQ_API_KEY", "GROQ_MODEL"])
def test_groq_requires_its_credentials_even_if_openai_is_configured(groq, monkeypatch, missing):
    monkeypatch.setenv("OPENAI_API_KEY", "fictional-openai")
    monkeypatch.setenv("OPENAI_MODEL", "fictional-model")
    monkeypatch.delenv(missing)
    with pytest.raises(LLMError) as caught:
        create_provider()
    assert caught.value.status_code == 503
    groq.constructor.assert_not_called()


def test_groq_secret_is_masked_and_semantic_lookup_requires_explicit_opt_in(groq, monkeypatch):
    settings = load_settings()
    assert settings.generation_configured and settings.openai_api_key is None
    assert SECRET not in repr(settings) and SECRET not in settings.model_dump_json()
    assert not load_semantic_settings().enabled
    monkeypatch.setenv("SEMANTIC_CACHE_ENABLED", "true")
    assert load_semantic_settings().enabled
    from app.embeddings import EmbeddingError, create_embedding_provider
    with pytest.raises(EmbeddingError, match="embedding_unconfigured"):
        create_embedding_provider()


def test_provider_switch_invalidates_exact_and_semantic_identity(groq, monkeypatch):
    monkeypatch.setenv("CACHE_TENANT_ID", str(uuid4()))
    first, _ = prepare_scope(QUESTION)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_MODEL", MODEL)
    second, _ = prepare_scope(QUESTION)
    assert first.model == second.model
    assert first.exact_key != second.exact_key and first.context_key != second.context_key
    assert not still_current(first)


def test_invalid_provider_fails_closed_without_sdk_call(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "unknown-provider")
    with pytest.raises(LLMError) as caught:
        create_provider()
    assert caught.value.status_code == 503


def test_groq_post_ask_returns_selected_model_and_actual_usage(groq):
    with TestClient(app) as client:
        result = client.post("/ask", json={"question": QUESTION})
    assert result.status_code == 200
    assert result.json()["model"] == MODEL
    assert result.json()["usage"]["total_tokens"] == 15


def test_groq_miss_then_exact_hit_works_without_openai_or_embeddings(groq, monkeypatch, database_engine):
    tenant = uuid4()
    monkeypatch.setenv("CACHE_TENANT_ID", str(tenant))
    scope, _ = prepare_scope(QUESTION)
    groq.create.return_value = response(scope.approved_answer)
    with session_scope(database_engine) as session:
        session.add(Tenant(id=tenant, name="Fictional Groq company"))
    monkeypatch.setattr("app.main.create_cache_store", lambda: ExactCache(lambda: database_engine))
    embedding = Mock(side_effect=AssertionError("Groq exact-only configuration attempted embeddings"))
    monkeypatch.setattr("app.semantic_cache.create_embedding_provider", embedding)
    try:
        with TestClient(app) as client:
            first = client.post("/ask", json={"question": QUESTION})
            second = client.post("/ask", json={"question": QUESTION})
        assert first.status_code == second.status_code == 200
        assert first.json()["cache_status"] == "miss" and first.json()["cache_reason"] == "stored"
        assert second.json()["cache_status"] == "exact_hit"
        assert first.json()["model"] == second.json()["model"] == MODEL
        assert groq.create.await_count == 1
        embedding.assert_not_called()
    finally:
        with session_scope(database_engine) as session:
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id == tenant))
            session.execute(delete(Tenant).where(Tenant.id == tenant))
