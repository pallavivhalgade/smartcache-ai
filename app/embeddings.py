"""Bounded asynchronous OpenAI or local MiniLM embeddings; no text or credentials in errors."""

import asyncio
from dataclasses import dataclass
import math
from pathlib import Path

from openai import APIError, APITimeoutError, AsyncOpenAI
from pydantic import ValidationError

from app.config import SemanticSettings, load_semantic_settings, load_settings, load_deployment_settings


EMBEDDING_VERSION = "openai-question-strip-v1"


def current_embedding_version(settings=None):
    import os
    settings = settings or load_semantic_settings()
    if settings.embedding_provider == "local_minilm":
        from app.local_embeddings import VERSION
        return VERSION
    return "offline-demo-v1" if os.getenv("APP_MODE", "live") == "demo" else EMBEDDING_VERSION


class EmbeddingError(Exception):
    pass


@dataclass(frozen=True)
class QuestionEmbedding:
    vector: tuple[float, ...]
    model: str
    dimensions: int
    version: str = EMBEDDING_VERSION

    def __post_init__(self):
        if (
            len(self.vector) != self.dimensions or not self.vector
            or any(isinstance(value, bool) or not isinstance(value, (float, int))
                   or not math.isfinite(value) or abs(value) > 3.4e38 for value in self.vector)
            or math.hypot(*self.vector) == 0
        ):
            raise EmbeddingError("invalid_embedding_response")


def embedding_is_current(embedding: QuestionEmbedding) -> bool:
    try:
        settings = load_semantic_settings()
    except ValidationError:
        return False
    return (
        settings.enabled and embedding.model == settings.embedding_model
        and embedding.dimensions == settings.dimensions and embedding.version == current_embedding_version(settings)
    )


class OpenAIEmbeddingProvider:
    def __init__(self, settings: SemanticSettings, api_key):
        self.settings = settings
        self.api_key = api_key

    async def embed(self, question: str) -> QuestionEmbedding:
        try:
            return await asyncio.wait_for(self._request(question), self.settings.timeout_seconds)
        except (asyncio.TimeoutError, APITimeoutError):
            raise EmbeddingError("embedding_timeout") from None
        except APIError:
            raise EmbeddingError("embedding_provider_failure") from None

    async def _request(self, question: str) -> QuestionEmbedding:
        async with AsyncOpenAI(
            api_key=self.api_key.get_secret_value(), timeout=self.settings.timeout_seconds, max_retries=0
        ) as client:
            response = await client.embeddings.create(
                model=self.settings.embedding_model, input=question,
                dimensions=self.settings.dimensions, encoding_format="float",
            )
        data = getattr(response, "data", None)
        if not isinstance(data, list) or len(data) != 1 or getattr(response, "model", None) != self.settings.embedding_model:
            raise EmbeddingError("invalid_embedding_response")
        vector = getattr(data[0], "embedding", None)
        if not isinstance(vector, (list, tuple)):
            raise EmbeddingError("invalid_embedding_response")
        return QuestionEmbedding(
            tuple(vector), response.model, self.settings.dimensions
        )


class LocalMiniLMEmbeddingProvider:
    def __init__(self, settings: SemanticSettings):
        self.settings = settings

    async def embed(self, question: str) -> QuestionEmbedding:
        from app.local_embeddings import VERSION, encode_question
        try:
            vector = await asyncio.wait_for(
                asyncio.to_thread(encode_question, Path(self.settings.local_model_dir), question),
                timeout=self.settings.timeout_seconds,
            )
            return QuestionEmbedding(tuple(vector), self.settings.embedding_model, 384, VERSION)
        except asyncio.TimeoutError:
            raise EmbeddingError("embedding_timeout") from None
        except Exception:
            # No path, question, provider exception, or other private details.
            raise EmbeddingError("local_embedding_unavailable") from None


def create_embedding_provider():
    import os
    try:
        settings = load_semantic_settings()
        if settings.embedding_provider == "local_minilm":
            if load_deployment_settings().cloud or not settings.local_model_dir:
                raise EmbeddingError("embedding_unconfigured")
            return LocalMiniLMEmbeddingProvider(settings)
        if os.getenv("APP_MODE", "live") == "demo":
            from app.demo import DemoEmbeddingProvider
            return DemoEmbeddingProvider()
        credentials = load_settings()
    except ValidationError:
        raise EmbeddingError("invalid_embedding_configuration") from None
    if credentials.openai_api_key is None:
        raise EmbeddingError("embedding_unconfigured")
    return OpenAIEmbeddingProvider(settings, credentials.openai_api_key)
