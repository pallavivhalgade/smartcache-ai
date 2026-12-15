"""Two public sample companies, real tenant-owned cache rows, no AI generation."""

from datetime import timedelta
import hashlib
from uuid import uuid4

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.config import load_cache_settings
from app.database import session_scope, set_tenant
from app.models import CacheEntry, RuntimeIdentity, Tenant
from app.operations import check_runtime

QUESTION = "What is your return policy?"
SAMPLES = (
    {"company": "northstar", "name": "Northstar Gear", "days": 30,
     "answer": "Unworn standard shoes can be returned within 30 days of delivery. Final-sale items are excluded."},
    {"company": "harbor", "name": "Harbor Outfitters", "days": 14,
     "answer": "Unworn standard shoes can be returned within 14 days of delivery. Final-sale items are excluded."},
)
# Deliberately identical across companies: the tenant boundary must separate rows.
EXACT_KEY = hashlib.sha256(("public-company-comparison-v1\n" + QUESTION).encode()).hexdigest()


def load_company_sample(engine, tenant, sample):
    with session_scope(engine, tenant) as session:
        check_runtime(session.connection())
        binding = session.scalar(select(RuntimeIdentity.tenant_id))
        if binding != tenant or session.get(Tenant, tenant) is None:
            raise SQLAlchemyError("Public company binding is unavailable")
        role = session.scalar(text("SELECT current_user"))
        # Use the same capacity lock as the main cache. Samples cannot exceed its cap.
        session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:tenant, 0))"), {"tenant": str(tenant)})
        now = session.scalar(select(func.clock_timestamp()))
        entry = session.scalar(select(CacheEntry).where(
            CacheEntry.tenant_id == tenant, CacheEntry.exact_key == EXACT_KEY,
            CacheEntry.question == QUESTION, CacheEntry.answer == sample["answer"],
            CacheEntry.expires_at > now))
        status = "exact_hit" if entry is not None else "sample_loaded"
        if entry is None:
            values = dict(question=QUESTION, answer=sample["answer"], tenant_id=tenant,
                          exact_key=EXACT_KEY, expires_at=now+timedelta(hours=1),
                          created_at=now, updated_at=now, input_tokens=None, output_tokens=None,
                          total_tokens=None, embedding=None, embedding_model=None,
                          embedding_dimensions=None, embedding_version=None, semantic_context_key=None)
            statement = insert(CacheEntry).values(id=uuid4(), **values)
            entry_id = session.scalar(statement.on_conflict_do_update(
                constraint="uq_entry_tenant_exact_key", set_=values).returning(CacheEntry.id))
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id == tenant, CacheEntry.expires_at <= now))
            excess = select(CacheEntry.id).where(CacheEntry.tenant_id == tenant).order_by(
                CacheEntry.created_at.desc(), CacheEntry.id).offset(load_cache_settings().max_entries)
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id == tenant, CacheEntry.id.in_(excess)))
        else:
            entry_id = entry.id
    return {"company": sample["company"], "name": sample["name"], "return_window_days": sample["days"],
            "question": QUESTION, "answer": sample["answer"], "cache_status": status,
            "data_scope": "Only this company's public sample", "provider_calls": 0}, entry_id, role


def verify_foreign_reads(engine_a, tenant_a, entry_a, engine_b, tenant_b, entry_b):
    with session_scope(engine_a, tenant_a) as first, session_scope(engine_b, tenant_b) as second:
        # Hold shared row locks so concurrent cleanup cannot remove a row and
        # produce a false "blocked" result by probing an already deleted ID.
        for session, own_entry in ((first, entry_a), (second, entry_b)):
            if session.scalar(select(CacheEntry.id).where(CacheEntry.id == own_entry).with_for_update(read=True)) is None:
                raise SQLAlchemyError("Company sample could not be verified")
        reads, contexts = [], []
        for session, other_tenant, other_entry in ((first, tenant_b, entry_b), (second, tenant_a, entry_a)):
            reads.append(session.scalar(select(CacheEntry.id).where(CacheEntry.id == other_entry)) is None)
            set_tenant(session, other_tenant)
            contexts.append(session.scalar(select(CacheEntry.id).where(CacheEntry.id == other_entry)) is None)
        return all(reads), all(contexts)


def compare_companies(engine_a, tenant_a, engine_b, tenant_b):
    if tenant_a == tenant_b:
        raise SQLAlchemyError("Comparison requires separate company bindings")
    company_a, entry_a, role_a = load_company_sample(engine_a, tenant_a, SAMPLES[0])
    company_b, entry_b, role_b = load_company_sample(engine_b, tenant_b, SAMPLES[1])
    if role_a == role_b:
        raise SQLAlchemyError("Comparison requires separate restricted logins")
    reads_blocked, contexts_blocked = verify_foreign_reads(engine_a, tenant_a, entry_a, engine_b, tenant_b, entry_b)
    checks = {"different_tenants": True, "separate_database_logins": True,
              "different_company_answers": company_a["answer"] != company_b["answer"],
              "cross_company_reads_blocked": reads_blocked,
              "context_switch_bypass_blocked": contexts_blocked}
    if not all(checks.values()):
        raise SQLAlchemyError("Public company separation could not be verified")
    return {"question": QUESTION, "companies": [company_a, company_b], "checks": checks,
            "provider_calls": 0, "verification": "Live PostgreSQL with two restricted company logins",
            "data_source": "Approved fictional public samples; no AI generation or private customer records",
            "shared_cache": False,
            "scope": "Both companies are public demonstration fixtures. Customer signup and private workspace authorization are not implemented."}
