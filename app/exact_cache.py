"""Strict public-FAQ eligibility and tenant-scoped PostgreSQL exact reuse."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.config import load_cache_settings, load_settings
from app.database import create_database_engine, session_scope, set_tenant
from app.llm import LLMError, build_instructions, load_faq
from app.models import CacheEntry, Tenant
from app.faq_policy import REVIEWED_PARAPHRASES, canonical_question


PUBLIC_QUESTIONS = frozenset({
    "How do I return unworn shoes?",
    "Can I return shoes worn outside?",
    "How do I reset my password?",
})
POLICY_VERSION = "exact-public-faq-v2"


def normalize_question(question: str) -> str:
    """Remove outer whitespace only; never alter case, numbers, or punctuation."""
    return question.strip()


def public_answers(faq: str) -> dict[str, str]:
    """Read only explicitly allowlisted questions from the trusted local FAQ."""
    answers = {}
    for block in faq.split("\n\n"):
        lines = block.splitlines()
        if len(lines) >= 2 and lines[0].startswith("Q: ") and lines[1].startswith("A: "):
            question = lines[0][3:]
            if question in PUBLIC_QUESTIONS:
                answers[question] = " ".join([lines[1][3:], *(line.strip() for line in lines[2:])]).strip()
    return answers


@dataclass(frozen=True)
class CacheScope:
    tenant_id: UUID
    question: str
    approved_answer: str
    instructions: str
    model: str
    max_output_tokens: int
    ttl_seconds: int
    exact_key: str
    context_key: str
    canonical_question: str
    provider_name: str = "openai"

    def admits(self, answer: str) -> bool:
        # No heuristic PII detector or another LLM can certify arbitrary output.
        return isinstance(answer, str) and answer.strip() == self.approved_answer

    def matches_provider(self, provider) -> bool:
        return (
            provider.instructions == self.instructions
            and provider.settings.generation_model == self.model
            and provider.settings.generation_max_output_tokens == self.max_output_tokens
            and provider.settings.generation_provider == self.provider_name
        )


def prepare_scope(question: str, requested_tenant: UUID | None = None) -> tuple[CacheScope | None, str]:
    try:
        cache = load_cache_settings()
    except ValidationError:
        raise LLMError(503, "The cache tenant configuration is invalid.") from None
    if requested_tenant is not None and requested_tenant != cache.tenant_id:
        raise LLMError(403, "The requested tenant is not configured for this server.")
    if cache.tenant_id is None:
        return None, "unscoped_request"
    question = normalize_question(question)
    canonical = canonical_question(question)
    if canonical not in PUBLIC_QUESTIONS:
        return None, "ineligible_question"
    try:
        settings = load_settings()
    except ValidationError:
        raise LLMError(503, "The answer provider configuration is invalid.") from None
    if not settings.generation_model:
        return None, "model_unconfigured"
    instructions = build_instructions(faq := load_faq())
    approved_answer = public_answers(faq).get(canonical)
    if not approved_answer:
        return None, "ineligible_question"
    identity_fields = {
        "question": question, "instructions": instructions, "model": settings.generation_model,
        "max_output_tokens": settings.generation_max_output_tokens,
        "provider": settings.generation_provider,
        "provider_mode": settings.app_mode,
        "policy": POLICY_VERSION, "ttl_seconds": cache.ttl_seconds,
    }
    identity = json.dumps(identity_fields, sort_keys=True, ensure_ascii=False)
    context_fields = {key: value for key, value in identity_fields.items() if key != "question"}
    context_fields["semantic_policy"] = REVIEWED_PARAPHRASES
    context_key = hashlib.sha256(json.dumps(context_fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return CacheScope(
        cache.tenant_id, question, approved_answer, instructions, settings.generation_model,
        settings.generation_max_output_tokens, cache.ttl_seconds,
        hashlib.sha256(identity.encode("utf-8")).hexdigest(),
        context_key, canonical, settings.generation_provider,
    ), "eligible"


def still_current(scope: CacheScope) -> bool:
    current, _ = prepare_scope(scope.question)
    return current == scope


class ExactCache:
    """Short synchronous DB work; HTTP handler runs it off the event loop."""

    def __init__(self, engine_factory=create_database_engine, *, pooled=False):
        self.engine_factory = engine_factory
        self.pooled = pooled

    def _release_engine(self, engine):
        if not self.pooled:
            engine.dispose()

    def _validate_runtime(self, session):
        if self.pooled:
            from app.operations import check_runtime
            check_runtime(session.connection())

    @staticmethod
    def _check_tenant(session, tenant_id: UUID):
        set_tenant(session, tenant_id)
        session.execute(text("SET LOCAL statement_timeout = '5s'"))
        session.execute(text("SET LOCAL lock_timeout = '2s'"))
        if session.get(Tenant, tenant_id) is None:
            raise LLMError(404, "The configured cache tenant does not exist.")

    def lookup(self, scope: CacheScope) -> str | None:
        engine = self.engine_factory()
        try:
            with session_scope(engine) as session:
                self._validate_runtime(session)
                self._check_tenant(session, scope.tenant_id)
                entry = session.scalar(select(CacheEntry).where(
                    CacheEntry.tenant_id == scope.tenant_id,
                    CacheEntry.exact_key == scope.exact_key,
                    CacheEntry.question == scope.question,
                    CacheEntry.expires_at > func.clock_timestamp(),
                ))
                if entry is not None and scope.admits(entry.answer):
                    # Do not extend lifetime on reads; check again before returning.
                    if entry.expires_at > datetime.now(timezone.utc):
                        return entry.answer
                return None
        finally:
            self._release_engine(engine)

    def save(self, scope: CacheScope, answer: str, *, embedding=None, usage=None) -> None:
        if not scope.admits(answer):
            raise ValueError("Only approved public FAQ answers may enter the exact cache")
        if embedding is not None:
            from app.embeddings import QuestionEmbedding, embedding_is_current
            if not isinstance(embedding, QuestionEmbedding) or not embedding_is_current(embedding):
                raise ValueError("Incompatible embedding configuration")
        engine = self.engine_factory()
        try:
            with session_scope(engine) as session:
                self._validate_runtime(session)
                self._check_tenant(session, scope.tenant_id)
                now = datetime.now(timezone.utc)
                # Serialize admissions for this tenant so concurrent writes respect its cap.
                session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:tenant, 0))"),
                                {"tenant": str(scope.tenant_id)})
                session.execute(delete(CacheEntry).where(CacheEntry.tenant_id == scope.tenant_id,
                                                        CacheEntry.expires_at <= func.clock_timestamp()))
                values = dict(
                    tenant_id=scope.tenant_id, question=scope.question, answer=answer.strip(),
                    exact_key=scope.exact_key, expires_at=now + timedelta(seconds=scope.ttl_seconds),
                    created_at=now, updated_at=now,
                    semantic_context_key=scope.context_key,
                    embedding=list(embedding.vector) if embedding is not None else None,
                    embedding_model=embedding.model if embedding is not None else None,
                    embedding_dimensions=embedding.dimensions if embedding is not None else None,
                    embedding_version=embedding.version if embedding is not None else None,
                )
                fields = ("input_tokens", "output_tokens", "total_tokens")
                valid_usage = isinstance(usage, dict) and all(type(usage.get(name)) is int and usage[name] >= 0 for name in fields)
                values.update({name: usage[name] if valid_usage else None for name in fields})
                statement = insert(CacheEntry).values(id=uuid4(), **values)
                session.execute(statement.on_conflict_do_update(
                    constraint="uq_entry_tenant_exact_key", set_=values
                ))
                excess = select(CacheEntry.id).where(CacheEntry.tenant_id == scope.tenant_id).order_by(
                    CacheEntry.created_at.desc(), CacheEntry.id).offset(load_cache_settings().max_entries)
                session.execute(delete(CacheEntry).where(CacheEntry.tenant_id == scope.tenant_id,
                                                        CacheEntry.id.in_(excess)))
        finally:
            self._release_engine(engine)


def create_cache_store() -> ExactCache:
    from app.operations import runtime_engine
    return ExactCache(runtime_engine)
