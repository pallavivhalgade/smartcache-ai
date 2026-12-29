"""Top-three cosine retrieval plus independent, closed-policy answer validation."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.config import load_semantic_settings
from app.embeddings import (
    EmbeddingError, QuestionEmbedding, create_embedding_provider, embedding_is_current,
)
from app.exact_cache import CacheScope, ExactCache, prepare_scope, still_current
from app.database import session_scope
from app.models import CacheEntry


TOP_K = 3


@dataclass(frozen=True)
class SemanticCandidate:
    id: UUID
    tenant_id: UUID
    question: str
    answer: str
    exact_key: str
    context_key: str
    embedding_model: str
    dimensions: int
    version: str
    expires_at: datetime
    similarity: float


def safe_candidate(scope: CacheScope, candidate: SemanticCandidate,
                   embedding: QuestionEmbedding, threshold: float) -> bool:
    """Closeness alone is never sufficient, even at similarity 1."""
    if (
        not math.isfinite(threshold) or not -1 <= threshold <= 1
        or not math.isfinite(candidate.similarity) or candidate.similarity < threshold
        or candidate.tenant_id != scope.tenant_id or candidate.context_key != scope.context_key
        or candidate.embedding_model != embedding.model or candidate.dimensions != embedding.dimensions
        or candidate.version != embedding.version
        or candidate.expires_at <= datetime.now(timezone.utc)
        or not scope.admits(candidate.answer)
    ):
        return False
    source, _ = prepare_scope(candidate.question, scope.tenant_id)
    return (
        source is not None and source.exact_key == candidate.exact_key
        and source.context_key == scope.context_key
        and source.canonical_question == scope.canonical_question
        and source.admits(candidate.answer) and still_current(scope)
    )


class SemanticCache(ExactCache):
    @staticmethod
    def _query(scope: CacheScope, embedding: QuestionEmbedding):
        distance = CacheEntry.embedding.cosine_distance(list(embedding.vector))
        # Rank with the vector in PostgreSQL, but do not transfer/materialize
        # large vector values or unused timestamps just to validate an answer.
        return select(
            CacheEntry.id, CacheEntry.tenant_id, CacheEntry.question, CacheEntry.answer,
            CacheEntry.exact_key, CacheEntry.semantic_context_key, CacheEntry.embedding_model,
            CacheEntry.embedding_dimensions, CacheEntry.embedding_version, CacheEntry.expires_at,
            (1 - distance).label("similarity"),
        ).where(
            CacheEntry.tenant_id == scope.tenant_id,
            CacheEntry.semantic_context_key == scope.context_key,
            CacheEntry.embedding_model == embedding.model,
            CacheEntry.embedding_dimensions == embedding.dimensions,
            CacheEntry.embedding_version == embedding.version,
            CacheEntry.embedding.is_not(None),
            CacheEntry.exact_key.is_not(None),
            CacheEntry.expires_at > func.clock_timestamp(),
        ).order_by(distance, CacheEntry.id)

    @staticmethod
    def _candidate(row) -> SemanticCandidate:
        return SemanticCandidate(
            row.id, row.tenant_id, row.question, row.answer, row.exact_key,
            row.semantic_context_key, row.embedding_model, row.embedding_dimensions,
            row.embedding_version, row.expires_at, float(row.similarity),
        )

    def candidates(self, scope: CacheScope, embedding: QuestionEmbedding) -> list[SemanticCandidate]:
        engine = self.engine_factory()
        try:
            with session_scope(engine) as session:
                self._check_tenant(session, scope.tenant_id)
                return [self._candidate(row) for row in session.execute(self._query(scope, embedding).limit(TOP_K))]
        finally:
            engine.dispose()

    def lookup(self, scope: CacheScope, embedding: QuestionEmbedding, threshold: float) -> str | None:
        if not embedding_is_current(embedding):
            return None
        for candidate in self.candidates(scope, embedding):
            if not safe_candidate(scope, candidate, embedding, threshold):
                continue
            # Re-read this tenant's row and recompute its score: an edit/expiry
            # after retrieval must not turn a previously safe candidate into a hit.
            engine = self.engine_factory()
            try:
                with session_scope(engine) as session:
                    self._check_tenant(session, scope.tenant_id)
                    row = session.execute(self._query(scope, embedding).where(CacheEntry.id == candidate.id)).first()
                    if row is not None:
                        fresh = self._candidate(row)
                        if safe_candidate(scope, fresh, embedding, threshold) and embedding_is_current(embedding):
                            return fresh.answer
            finally:
                engine.dispose()
        return None


def create_semantic_store() -> SemanticCache:
    from app.operations import runtime_engine
    return SemanticCache(runtime_engine)


@dataclass(frozen=True)
class SemanticAttempt:
    answer: str | None = None
    embedding: QuestionEmbedding | None = None
    reason: str = "not_attempted"
    database_failed: bool = False


async def try_semantic(scope: CacheScope, *, public=False) -> SemanticAttempt:
    try:
        settings = load_semantic_settings()
        if not settings.enabled:
            return SemanticAttempt(reason="disabled")
        if public:
            from app.public_embeddings import public_embedding
            embedding = public_embedding(scope.question)
        else:
            provider = create_embedding_provider()
            embedding = await provider.embed(scope.question)
        if not embedding_is_current(embedding):
            return SemanticAttempt(reason="embedding_configuration_changed")
        answer = await asyncio.to_thread(
            create_semantic_store().lookup, scope, embedding, settings.threshold
        )
        if load_semantic_settings() != settings:
            return SemanticAttempt(reason="semantic_configuration_changed")
        return SemanticAttempt(answer, embedding, "safe_candidate" if answer else "no_safe_candidate")
    except EmbeddingError as exc:
        return SemanticAttempt(reason=str(exc))
    except ValidationError:
        return SemanticAttempt(reason="invalid_semantic_configuration")
    except SQLAlchemyError:
        return SemanticAttempt(reason="semantic_database_unavailable", database_failed=True)
