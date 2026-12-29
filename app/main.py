"""Local FAQ generation with exact-first, guarded semantic caching."""

import asyncio
from pathlib import Path
import os
from time import perf_counter
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.exact_cache import create_cache_store, prepare_scope, still_current
from app.faq_policy import normalize_answer_typography
from app.embeddings import embedding_is_current
from app.semantic_cache import SemanticAttempt, try_semantic
from app.public_embeddings import public_semantic_enabled
from app.llm import LLMError, create_provider
from app.schemas import AnswerResponse, ErrorResponse, HealthResponse, QuestionRequest
from app.security import authorize, BodyLimitMiddleware
from app.operations import record, snapshot


app = FastAPI(
    title="SmartCache AI",
    description="Local FAQ answers: exact lookup first, then guarded semantic reuse.",
    version="1.0.0",
)
app.add_middleware(BodyLimitMiddleware)
REQUEST_DEADLINE_SECONDS = 45
WEB = Path(__file__).with_name("web")
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic's default errors echo rejected inputs; omit those private values.
    return JSONResponse(status_code=422, content={"detail": [
        {"loc": list(error["loc"]), "type": error["type"], "msg": "Invalid request value."}
        for error in exc.errors()
    ]})


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(WEB / "index.html")


@app.get("/status", dependencies=[Depends(authorize)])
def status():
    from app.config import load_settings, load_semantic_settings
    try:
        settings = load_settings()
        return {"mode": settings.app_mode, "provider": settings.generation_provider,
                "provider_configured": settings.generation_configured,
                "semantic_enabled": load_semantic_settings().enabled, "counters": snapshot()}
    except ValidationError:
        raise HTTPException(503, "The provider configuration is invalid.") from None


@app.get("/ready", dependencies=[Depends(authorize)])
def ready():
    from app.config import load_cache_settings, load_settings, load_deployment_settings
    from app.operations import runtime_engine
    from app.database import session_scope
    from app.models import Tenant
    engine = None
    phase = "configuration"
    try:
        settings, cache = load_settings(), load_cache_settings()
        if cache.tenant_id is None or not settings.generation_configured:
            raise ValueError
        phase = "database"
        engine = runtime_engine()
        phase = "tenant_binding"
        with session_scope(engine, cache.tenant_id) as session:
            if session.get(Tenant, cache.tenant_id) is None:
                raise ValueError
        return {"status": "ready", "mode": settings.app_mode,
                "hosting": "cloud" if load_deployment_settings().cloud else "local"}
    except (ValueError, SQLAlchemyError) as error:
        # Fixed categories only: never return raw SQL, connection details or secrets.
        upstream = str(getattr(error, "orig", "")).lower()
        if "certificate" in upstream:
            phase = "database_tls"
        elif "authentication failed" in upstream:
            phase = "database_authentication"
        raise HTTPException(503, "Local configuration or database is not ready.",
                            headers={"X-SmartCache-Readiness": phase}) from None
    finally:
        if engine is not None:
            engine.dispose()


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Report application liveness, not model-provider availability."""
    return HealthResponse(status="ok")


@app.post(
    "/ask",
    response_model=AnswerResponse,
    responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 413, 429, 502, 503, 504)},
    summary="Answer a question using the fictional public FAQ",
)
async def ask(request: QuestionRequest, authorized=Depends(authorize)) -> AnswerResponse:
    try:
        response = await asyncio.wait_for(answer_question(request), timeout=REQUEST_DEADLINE_SECONDS)
        record(response.cache_status)
        return response
    except asyncio.TimeoutError:
        record("deadline_exceeded")
        raise HTTPException(504, "The request deadline was exceeded.") from None
    except HTTPException as exc:
        record(f"http_{exc.status_code}")
        raise


async def answer_question(request: QuestionRequest, *, public_request=False, before_generation=None) -> AnswerResponse:
    # Validation happens first, so invalid input cannot trigger a paid call.
    started = perf_counter()
    cache_status = "bypass"
    semantic = SemanticAttempt()
    try:
        scope, reason = prepare_scope(request.question, request.tenant_id)
        store = None
        if scope is not None:
            store = create_cache_store()
            try:
                cached = await asyncio.to_thread(store.lookup, scope)
                if cached is not None and scope.admits(cached) and still_current(scope):
                    return AnswerResponse(
                        answer=cached, model=scope.model, request_id=str(uuid4()),
                        elapsed_ms=round((perf_counter() - started) * 1000, 3),
                        cache_status="exact_hit", cache_reason="fresh_exact_match",
                    )
                cache_status, reason = "miss", "not_found_or_invalid"
            except (SQLAlchemyError, ValidationError):
                # Trusted server tenant/FAQ remain known; never serve stale data.
                scope = None
                reason = "database_unavailable"
        if scope is not None and (not public_request or public_semantic_enabled()):
            semantic = await try_semantic(scope, public=True) if public_request else await try_semantic(scope)
            if semantic.answer is not None and scope.admits(semantic.answer) and still_current(scope):
                return AnswerResponse(
                    answer=semantic.answer, model=scope.model, request_id=str(uuid4()),
                    elapsed_ms=round((perf_counter() - started) * 1000, 3),
                    cache_status="semantic_hit", cache_reason="safe_semantic_match",
                    semantic_reason=semantic.reason,
                )
        provider = create_provider()
        if before_generation is not None:
            await before_generation()
        answer = await provider.generate_answer(request.question)
        if scope is not None and not semantic.database_failed:
            # Providers may use a typographic nonbreaking hyphen. Validate the
            # entire corrected text literally; never accept a paraphrase here.
            candidate = normalize_answer_typography(answer)
            if scope.admits(candidate) and scope.matches_provider(provider) and still_current(scope):
                answer = candidate
                try:
                    usage = getattr(provider, "usage", None)
                    options = {"usage": usage} if isinstance(usage, dict) else {}
                    if semantic.embedding is not None and embedding_is_current(semantic.embedding):
                        await asyncio.to_thread(store.save, scope, answer, embedding=semantic.embedding, **options)
                    else:
                        await asyncio.to_thread(store.save, scope, answer, **options)
                    reason = "stored"
                except (SQLAlchemyError, ValidationError):
                    # A storage failure must not discard a successfully generated answer.
                    reason = "cache_write_failed"
            else:
                reason = "answer_or_context_not_admitted"
        elif semantic.database_failed:
            reason = "cache_write_skipped_database_failure"
    except LLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    return AnswerResponse(
        answer=answer,
        model=getattr(provider.settings, "generation_model", None) or getattr(provider.settings, "openai_model", None),
        request_id=str(uuid4()),
        elapsed_ms=round((perf_counter() - started) * 1000, 3),
        cache_status=cache_status,
        cache_reason=reason,
        semantic_reason=semantic.reason,
        usage=getattr(provider, "usage", None),
    )


from app.public_demo import router as public_demo_router
app.include_router(public_demo_router)


if __name__ == "__main__":
    import uvicorn

    # Loopback accepts connections from this computer, not the local network.
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
