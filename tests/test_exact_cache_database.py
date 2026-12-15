"""Real PostgreSQL exact-key behavior, lifecycle, and HTTP integration."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, func, select, update

from app import crud
from app.config import Settings
from app.database import session_scope
from app.exact_cache import ExactCache, prepare_scope
from app.llm import LLMError, build_instructions, load_faq
from app.main import app
from app.models import CacheEntry, Tenant


QUESTION = "How do I return unworn shoes?"


@pytest.fixture
def setup(database_engine, monkeypatch):
    with session_scope(database_engine) as session:
        first = crud.create_tenant(session, "Fictional Northstar Cache Test").id
        second = crud.create_tenant(session, "Fictional Lakeside Cache Test").id
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    monkeypatch.setenv("CACHE_TENANT_ID", str(first))
    scope, _ = prepare_scope(QUESTION)
    store = ExactCache(engine_factory=lambda: database_engine)
    try:
        yield SimpleNamespace(engine=database_engine, first=first, second=second, scope=scope, store=store)
    finally:
        with session_scope(database_engine) as session:
            session.execute(delete(CacheEntry).where(CacheEntry.tenant_id.in_([first, second])))
            session.execute(delete(Tenant).where(Tenant.id.in_([first, second])))


def test_cache_entry_is_scoped_to_tenant(setup, monkeypatch):
    assert setup.store.lookup(setup.scope) is None
    setup.store.save(setup.scope, setup.scope.approved_answer)
    assert setup.store.lookup(setup.scope) == setup.scope.approved_answer
    monkeypatch.setenv("CACHE_TENANT_ID", str(setup.second))
    other_scope, _ = prepare_scope(QUESTION)
    assert other_scope.exact_key == setup.scope.exact_key
    assert setup.store.lookup(other_scope) is None
    setup.store.save(other_scope, other_scope.approved_answer)
    with session_scope(setup.engine) as session:
        assert session.scalar(select(func.count()).select_from(CacheEntry)) == 2


def test_expired_entries_miss_and_hits_do_not_extend_expiry(setup):
    setup.store.save(setup.scope, setup.scope.approved_answer)
    with session_scope(setup.engine) as session:
        entry = session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == setup.first))
        expiry = entry.expires_at
    assert setup.store.lookup(setup.scope) is not None
    with session_scope(setup.engine) as session:
        entry = session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == setup.first))
        assert entry.expires_at == expiry
        entry.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert setup.store.lookup(setup.scope) is None


def test_legacy_records_do_not_become_hits(setup):
    with session_scope(setup.engine) as session:
        crud.create_cache_entry(session, setup.first, QUESTION, setup.scope.approved_answer)
    assert setup.store.lookup(setup.scope) is None


def test_repeated_saves_replace_one_exact_entry(setup):
    setup.store.save(setup.scope, setup.scope.approved_answer)
    setup.store.save(setup.scope, setup.scope.approved_answer)
    with session_scope(setup.engine) as session:
        assert session.scalar(select(func.count()).select_from(CacheEntry)) == 1


def test_capacity_removes_oldest_entries_in_own_tenant_only(setup, monkeypatch):
    from app.faq_policy import REVIEWED_PARAPHRASES
    monkeypatch.setenv("CACHE_MAX_ENTRIES", "3")
    with session_scope(setup.engine) as session:
        crud.create_cache_entry(session, setup.second, "Fictional other question", "Other answer")
    for question in [QUESTION, *REVIEWED_PARAPHRASES]:
        scope, _ = prepare_scope(question)
        setup.store.save(scope, scope.approved_answer)
    with session_scope(setup.engine) as session:
        assert session.scalar(select(func.count()).select_from(CacheEntry).where(CacheEntry.tenant_id == setup.first)) == 3
        assert session.scalar(select(func.count()).select_from(CacheEntry).where(CacheEntry.tenant_id == setup.second)) == 1


def test_generic_crud_edits_invalidate_reuse(setup):
    setup.store.save(setup.scope, setup.scope.approved_answer)
    with session_scope(setup.engine) as session:
        entry = session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == setup.first))
        crud.update_cache_entry(session, setup.first, entry.id, question=QUESTION, answer=setup.scope.approved_answer)
    assert setup.store.lookup(setup.scope) is None


def test_unapproved_row_content_and_write_are_rejected(setup):
    with pytest.raises(ValueError):
        setup.store.save(setup.scope, "Private order 48321 information")
    setup.store.save(setup.scope, setup.scope.approved_answer)
    with session_scope(setup.engine) as session:
        session.execute(update(CacheEntry).where(CacheEntry.tenant_id == setup.first).values(answer="Fictional private account information"))
    assert setup.store.lookup(setup.scope) is None


def test_unknown_tenant_cannot_use_cache(setup, monkeypatch):
    monkeypatch.setenv("CACHE_TENANT_ID", str(uuid4()))
    missing, _ = prepare_scope(QUESTION)
    with pytest.raises(LLMError) as caught:
        setup.store.lookup(missing)
    assert caught.value.status_code == 404


def test_http_miss_then_hit_and_second_tenant_miss(setup, monkeypatch):
    provider = SimpleNamespace(
        settings=Settings(openai_model="fictional-test-model"),
        instructions=build_instructions(load_faq()),
        generate_answer=AsyncMock(return_value=setup.scope.approved_answer),
    )
    monkeypatch.setattr("app.main.create_provider", lambda: provider)
    monkeypatch.setattr("app.main.create_cache_store", lambda: setup.store)
    with TestClient(app) as client:
        first = client.post("/ask", json={"question": QUESTION})
        second = client.post("/ask", json={"question": "  " + QUESTION + "  "})
        assert first.status_code == second.status_code == 200
        assert first.json()["cache_status"] == "miss"
        assert second.json()["cache_status"] == "exact_hit"
        assert provider.generate_answer.await_count == 1
        monkeypatch.setenv("CACHE_TENANT_ID", str(setup.second))
        third = client.post("/ask", json={"question": QUESTION})
        assert third.json()["cache_status"] == "miss"
        assert provider.generate_answer.await_count == 2
