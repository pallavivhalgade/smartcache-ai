"""Anonymous portfolio access, bounded by shared PostgreSQL quotas and FAQ policy."""

import asyncio
from datetime import timedelta, timezone
import math
from time import perf_counter
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.config import load_cache_settings, load_public_demo_settings, load_settings, load_database_settings, load_deployment_settings, load_company_comparison_settings
from app.database import session_scope
from app.exact_cache import PUBLIC_QUESTIONS, prepare_scope
from app.faq_policy import canonical_question, public_clarification, return_policy_answer
from app.llm import LLMError
from app.models import CacheEntry, PublicDemoBucket
from app.operations import runtime_engine, record
from app.public_embeddings import public_semantic_enabled
from app.schemas import AnswerResponse, PublicQuestionRequest, QuestionRequest, CompanyComparisonRequest, PublicCompanyQuestionRequest

router = APIRouter(prefix="/demo", tags=["Public portfolio demo"])


def not_started_headers(code):
    """Only attach when the provider call has provably not started."""
    return {"X-SmartCache-Usage-Status":"not_started","X-SmartCache-LLM-Calls":"0",
            "X-SmartCache-Error-Code":code}


def public_policy_response(answer, started, *, reason="grounded_public_policy"):
    """A local policy response is neither a cache hit nor a generation."""
    return AnswerResponse(answer=answer, model="public-return-policy", request_id=str(uuid4()),
        elapsed_ms=round((perf_counter()-started)*1000, 3), cache_status="bypass",
        cache_reason=reason, response_origin="policy", llm_calls=0,
        llm_calls_saved=0, estimated_tokens_saved=0)


def configuration():
    try:
        settings = load_public_demo_settings()
        if not settings.enabled:
            raise HTTPException(404, "Public demo is disabled.")
        provider = load_settings()
        if not provider.generation_configured or (provider.app_mode == "live" and provider.llm_provider != "groq"):
            raise HTTPException(503, "The public demo is being configured. Please try the offline preview.")
        if provider.generation_max_output_tokens > 1024:
            raise HTTPException(503, "The public demo output budget is not configured.")
        tenant = load_cache_settings().tenant_id
        if tenant is None:
            raise HTTPException(503, "The public demo workspace is unavailable.")
        if load_deployment_settings().cloud:
            # Validate hosted settings without making a database/provider request.
            load_database_settings()
        return settings, provider, tenant
    except ValidationError:
        raise HTTPException(503, "Public demo configuration is unavailable.") from None


@router.get("/config")
def demo_config():
    try:
        settings, provider, tenant = configuration()
        # Fail closed to the browser preview if the hosted demo database cannot be verified.
        if provider.app_mode == 'demo' and load_deployment_settings().cloud:
            engine = None
            try:
                from app.tenant_isolation import inspect_isolation
                engine = runtime_engine()
                inspect_isolation(engine, tenant)
            except (SQLAlchemyError, ValidationError):
                return {"enabled": True, "configured": False, "detail": "Hosted database verification is unavailable.", "semantic_enabled": False}
            finally:
                if engine is not None:
                    engine.dispose()
        try:
            company_samples_enabled = load_company_comparison_settings().enabled
        except ValidationError:
            company_samples_enabled = False
        return {"enabled": True, "configured": True, "mode": provider.app_mode,
                "provider": provider.generation_provider, "semantic_enabled": public_semantic_enabled(),
                "semantic_scope": "Reviewed public questions; pinned precomputed MiniLM vectors" if public_semantic_enabled() else None,
                "generation_limit_per_day": settings.generations_per_day,
                "generation_limit_per_minute": settings.generations_per_minute,
                "hosting": "cloud" if load_deployment_settings().cloud else "local",
                "requires_local_server": not load_deployment_settings().cloud,
                "company_samples_enabled": company_samples_enabled,
                "questions": sorted(PUBLIC_QUESTIONS)}
    except HTTPException as error:
        return {"enabled": error.status_code != 404, "configured": False,
                "detail": error.detail, "semantic_enabled": False}


@router.get("/isolation")
async def demo_isolation():
    settings, _, tenant = configuration()
    def check():
        # The check is read-only; the shared request allowance is still reserved.
        reserve(tenant, settings)
        engine = runtime_engine()
        try:
            from app.tenant_isolation import inspect_isolation
            return inspect_isolation(engine, tenant)
        finally:
            engine.dispose()
    try:
        return await asyncio.wait_for(asyncio.to_thread(check), timeout=45)
    except (SQLAlchemyError, ValidationError):
        raise HTTPException(503, "Workspace isolation could not be verified. Please try later.") from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "The isolation check timed out. Please try later.") from None


@router.post("/isolation/compare")
async def demo_company_comparison(request: CompanyComparisonRequest):
    settings, _, tenant = configuration()
    try:
        comparison = load_company_comparison_settings()
        if not comparison.enabled:
            raise HTTPException(404, "The two-company demonstration is not enabled.")
        database = load_database_settings()
        if comparison.tenant_id == tenant or comparison.user == database.user:
            raise HTTPException(503, "Separate company access is being configured.")
        def run():
            from app.company_comparison import compare_companies
            from app.database import create_database_engine
            reserve(tenant, settings)
            first = second = None
            try:
                first = runtime_engine()
                second = create_database_engine(database.model_copy(update={
                    "user": comparison.user, "password": comparison.password}))
                return compare_companies(first, tenant, second, comparison.tenant_id)
            finally:
                if second is not None:
                    second.dispose()
                if first is not None:
                    first.dispose()
        return await asyncio.wait_for(asyncio.to_thread(run), timeout=45)
    except (SQLAlchemyError, ValidationError):
        raise HTTPException(503, "The company comparison is temporarily unavailable. No AI call was made.") from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "The company comparison timed out. Please try later.") from None


@router.post("/company/ask", response_model=AnswerResponse)
async def public_company_ask(request: PublicCompanyQuestionRequest):
    """Only allowlisted public sample companies; never accept a private tenant ID."""
    started = perf_counter()
    settings, _, primary_tenant = configuration()
    try:
        comparison = load_company_comparison_settings()
        if not comparison.enabled:
            raise HTTPException(404, "Public company samples are not enabled.")
        from app.company_comparison import QUESTION, SAMPLES, load_company_sample
        sample = SAMPLES[0 if request.company == "northstar" else 1]
        if request.question not in (QUESTION, "How do I return unworn shoes?"):
            clarification = public_clarification(request.question)
            answer = return_policy_answer(request.question, days=sample["days"])
            if answer:
                return public_policy_response(answer, started)
            return public_policy_response(clarification or
                "I can explain this company's return window, unworn-shoe eligibility and final-sale exclusions. "
                "Please ask a general policy question without personal order details.", started,
                reason="clarification_needed" if clarification else "public_sample_topics_only")
        database = load_database_settings()
        if comparison.tenant_id == primary_tenant or comparison.user == database.user:
            raise HTTPException(503, "Separate company access is being configured.")
        def run():
            from app.database import create_database_engine
            reserve(primary_tenant,settings)
            engine = None
            try:
                if request.company == "northstar":
                    engine = runtime_engine()
                    return load_company_sample(engine,primary_tenant,SAMPLES[0])[0]
                engine = create_database_engine(database.model_copy(update={"user":comparison.user,"password":comparison.password}))
                return load_company_sample(engine,comparison.tenant_id,SAMPLES[1])[0]
            finally:
                if engine is not None:
                    engine.dispose()
        data = await asyncio.wait_for(asyncio.to_thread(run),timeout=45)
        hit = data["cache_status"] == "exact_hit"
        return AnswerResponse(answer=data["answer"],model="approved-public-company-sample",request_id=str(uuid4()),
            elapsed_ms=round((perf_counter()-started)*1000,3),cache_status="exact_hit" if hit else "miss",
            cache_reason="fresh_exact_match" if hit else "approved_sample_loaded",response_origin="sample",
            llm_calls=0,llm_calls_saved=0,estimated_tokens_saved=0)
    except (SQLAlchemyError,ValidationError):
        raise HTTPException(503,"The public company sample is temporarily unavailable. No AI call was made.") from None
    except asyncio.TimeoutError:
        raise HTTPException(504,"The company sample request timed out. Please try later.") from None


def reserve(tenant, settings, *, generation=False):
    """Atomic quota reservation across all instances; failures cannot open the gate."""
    engine = runtime_engine()
    try:
        with session_scope(engine, tenant) as session:
            now = session.scalar(select(func.clock_timestamp())).astimezone(timezone.utc)
            minute = now.replace(second=0, microsecond=0)
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            windows = ([('provider_day:' + day.strftime('%Y%m%d'), settings.generations_per_day, day + timedelta(days=1)),
                        ('provider_min:' + minute.strftime('%Y%m%d%H%M'), settings.generations_per_minute, minute + timedelta(minutes=1))]
                       if generation else [('requests:' + minute.strftime('%Y%m%d%H%M'), settings.requests_per_minute, minute + timedelta(minutes=1))])
            session.execute(delete(PublicDemoBucket).where(PublicDemoBucket.tenant_id == tenant,
                                                          PublicDemoBucket.expires_at <= now))
            for key, limit, expiry in windows:
                statement = insert(PublicDemoBucket).values(tenant_id=tenant, window_key=key, used=1, expires_at=expiry)
                reserved = session.scalar(statement.on_conflict_do_update(
                    index_elements=[PublicDemoBucket.tenant_id, PublicDemoBucket.window_key],
                    set_={"used": PublicDemoBucket.used + 1}, where=PublicDemoBucket.used < limit
                ).returning(PublicDemoBucket.used))
                if reserved is None:
                    code = ("generation_daily_limit" if key.startswith("provider_day:") else
                            "generation_minute_limit" if generation else "public_request_limit")
                    detail = {"generation_daily_limit":"The shared daily AI allowance is used. Cached answers may still be available.",
                              "generation_minute_limit":"The shared per-minute AI limit is reached. Cached answers may still be available.",
                              "public_request_limit":"The shared public request limit is reached. Please try later."}[code]
                    retry = max(1, math.ceil((expiry-now).total_seconds()))
                    raise HTTPException(429, detail, headers={**not_started_headers(code),"Retry-After":str(retry)})
    finally:
        engine.dispose()


def saved_token_baseline(scope, answer):
    engine = runtime_engine()
    try:
        with session_scope(engine, scope.tenant_id) as session:
            return session.scalar(select(CacheEntry.total_tokens).where(
                CacheEntry.tenant_id == scope.tenant_id, CacheEntry.exact_key == scope.exact_key,
                CacheEntry.question == scope.question, CacheEntry.answer == answer,
                CacheEntry.expires_at > func.clock_timestamp()))
    finally:
        engine.dispose()


@router.post("/ask", response_model=AnswerResponse)
async def demo_ask(request: PublicQuestionRequest):
    started = perf_counter()
    generation_started = False
    try:
        settings, provider, tenant = configuration()
    except HTTPException as error:
        error.headers={**(error.headers or {}),**not_started_headers("configuration_unavailable")}
        raise
    # Whole-question recognition only. Unsupported/personal text is not sent out.
    if canonical_question(request.question) not in PUBLIC_QUESTIONS:
        from app.company_comparison import SAMPLES
        answer = return_policy_answer(request.question, days=SAMPLES[0]["days"])
        if answer:
            return public_policy_response(answer, started)
        clarification = public_clarification(request.question)
        return AnswerResponse(
            answer=clarification or "I can help with shoe returns and password resets. What would you like help with? Please do not share passwords or personal account details.",
            model="public-faq-policy", request_id=str(uuid4()), elapsed_ms=round((perf_counter()-started)*1000, 3),
            cache_status="bypass", cache_reason="clarification_needed" if clarification else "public_faq_only", response_origin="policy",
            llm_calls=0, llm_calls_saved=0, estimated_tokens_saved=0)
    try:
        await asyncio.to_thread(reserve, tenant, settings)
        scope, _ = prepare_scope(request.question, tenant)
        if scope is None:
            raise HTTPException(503, "Support is temporarily unavailable.")
        async def before_generation():
            nonlocal generation_started
            await asyncio.to_thread(reserve, tenant, settings, generation=True)
            # Once this is true, upstream work may occur; failures stay unknown.
            generation_started = True
        # Import lazily to keep the protected /ask coordinator as the single flow.
        from app.main import answer_question, REQUEST_DEADLINE_SECONDS
        response = await asyncio.wait_for(answer_question(
            QuestionRequest(question=request.question), public_request=True,
            before_generation=before_generation), timeout=max(0.001, REQUEST_DEADLINE_SECONDS-(perf_counter()-started)))
        hit = response.cache_status in ("exact_hit", "semantic_hit")
        live = provider.app_mode == "live"
        response.response_origin = ("cache" if hit else "llm") if live else "demo"
        response.llm_calls = int(live and not hit)
        response.llm_calls_saved = int(live and hit)
        response.estimated_tokens_saved = 0
        if hit and live:
            try:
                prior = await asyncio.to_thread(saved_token_baseline, scope, response.answer)
            except (SQLAlchemyError, ValidationError):
                prior = None
            response.estimated_tokens_saved = prior if prior is not None else math.ceil(
                len(scope.instructions + '\n' + scope.question + '\n' + response.answer) / 4)
            response.savings_basis = "prior_provider_usage" if prior is not None else "character_estimate"
        record("public_" + response.cache_status)
        response.elapsed_ms = round((perf_counter()-started)*1000, 3)
        return response
    except LLMError as error:
        raise HTTPException(error.status_code, error.detail,
            headers=None if generation_started else not_started_headers("generation_not_started")) from None
    except HTTPException as error:
        if not generation_started:
            error.headers={**not_started_headers("generation_not_started"),**(error.headers or {})}
        raise
    except (SQLAlchemyError, ValidationError):
        # Public generation is not allowed when durable quota checks are unavailable.
        raise HTTPException(503, "The public demo is temporarily unavailable. Please use the offline preview.",
            headers=None if generation_started else not_started_headers("generation_not_started")) from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "The public demo request timed out. Please try later.",
            headers=None if generation_started else not_started_headers("generation_not_started")) from None
