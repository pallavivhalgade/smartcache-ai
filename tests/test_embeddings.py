"""Embedding SDK boundary: synthetic vectors, real SDK errors, no network."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import httpx2
from openai import APIConnectionError, APITimeoutError, AuthenticationError, RateLimitError
from pydantic import SecretStr, ValidationError
import pytest

from app.config import SemanticSettings, load_semantic_settings
from app.embeddings import (
    EmbeddingError, OpenAIEmbeddingProvider, QuestionEmbedding, create_embedding_provider,
)


@pytest.fixture
def setup(monkeypatch):
    settings = SemanticSettings(dimensions=3)
    create = AsyncMock(return_value=SimpleNamespace(
        model="text-embedding-3-small", data=[SimpleNamespace(embedding=[1.0, 0.0, 0.0])]
    ))
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=SimpleNamespace(embeddings=SimpleNamespace(create=create)))
    context.__aexit__ = AsyncMock(return_value=False)
    constructor = Mock(return_value=context)
    monkeypatch.setattr("app.embeddings.AsyncOpenAI", constructor)
    return SimpleNamespace(
        provider=OpenAIEmbeddingProvider(settings, SecretStr("fictional-embedding-test-value")),
        create=create, context=context, constructor=constructor,
    )


def test_embedding_success_configuration_and_cleanup(setup):
    result = asyncio.run(setup.provider.embed("How do I reset my password?"))
    assert result == QuestionEmbedding((1.0, 0.0, 0.0), "text-embedding-3-small", 3)
    setup.create.assert_awaited_once_with(
        model="text-embedding-3-small", input="How do I reset my password?",
        dimensions=3, encoding_format="float",
    )
    setup.constructor.assert_called_once_with(
        api_key="fictional-embedding-test-value", timeout=10.0, max_retries=0
    )
    setup.context.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("vector", [[], [1.0], [0.0, 0.0, 0.0], [float("nan"), 0, 1],
                                       [float("inf"), 0, 1], [True, 0, 1], ["1", 0, 1]])
def test_bad_embedding_output_is_rejected(setup, vector):
    setup.create.return_value.data[0].embedding = vector
    with pytest.raises(EmbeddingError, match="invalid_embedding_response"):
        asyncio.run(setup.provider.embed("Public question"))


@pytest.mark.parametrize("malformation", ["no-data", "too-many", "wrong-model", "null-data", "null-vector"])
def test_invalid_response_identity(setup, malformation):
    if malformation == "no-data":
        setup.create.return_value.data = []
    elif malformation == "too-many":
        setup.create.return_value.data *= 2
    elif malformation == "wrong-model":
        setup.create.return_value.model = "wrong-embedding-model"
    elif malformation == "null-data":
        setup.create.return_value.data = None
    else:
        setup.create.return_value.data[0].embedding = None
    with pytest.raises(EmbeddingError):
        asyncio.run(setup.provider.embed("Public question"))


@pytest.mark.parametrize("kind", ["timeout", "connection", "authentication", "rate-limit"])
def test_provider_failures_are_sanitized_and_not_retried(setup, kind):
    request = httpx2.Request("POST", "https://example.invalid/v1/embeddings")
    if kind == "timeout":
        error = APITimeoutError(request=request)
    elif kind == "connection":
        error = APIConnectionError(request=request)
    else:
        cls, status = (AuthenticationError, 401) if kind == "authentication" else (RateLimitError, 429)
        error = cls("private-key-diagnostics", response=httpx2.Response(status, request=request), body={})
    setup.create.side_effect = error
    with pytest.raises(EmbeddingError) as caught:
        asyncio.run(setup.provider.embed("Public question"))
    assert "private" not in str(caught.value)
    setup.create.assert_awaited_once()
    setup.context.__aexit__.assert_awaited_once()


def test_total_embedding_deadline(setup):
    setup.provider.settings.timeout_seconds = 0.01

    async def delayed(**kwargs):
        await asyncio.sleep(60)

    setup.create.side_effect = delayed
    with pytest.raises(EmbeddingError, match="embedding_timeout"):
        asyncio.run(setup.provider.embed("Public question"))


def test_embedding_factory_requires_key_without_displaying_it():
    with pytest.raises(EmbeddingError, match="embedding_unconfigured"):
        create_embedding_provider()


@pytest.mark.parametrize("name,value", [
    ("SEMANTIC_SIMILARITY_THRESHOLD", "nan"), ("SEMANTIC_SIMILARITY_THRESHOLD", "1.1"),
    ("OPENAI_EMBEDDING_DIMENSIONS", "0"), ("OPENAI_EMBEDDING_DIMENSIONS", "1537"),
    ("OPENAI_EMBEDDING_MODEL", "unapproved-model"), ("EMBEDDING_TIMEOUT_SECONDS", "0"),
])
def test_invalid_embedding_configuration_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        load_semantic_settings()
