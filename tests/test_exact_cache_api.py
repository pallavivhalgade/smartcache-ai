"""Cache routing and admission tests; neither a database nor paid API is used."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import SQLAlchemyError
from pydantic import ValidationError

from app.config import DatabaseSettings, Settings
from app.exact_cache import normalize_question, prepare_scope
from app.llm import LLMError, build_instructions, load_faq
from app.main import app


QUESTION = "How do I return unworn shoes?"


@pytest.fixture
def cache_setup(monkeypatch):
    tenant_id = uuid4()
    monkeypatch.setenv("CACHE_TENANT_ID", str(tenant_id))
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    scope, _ = prepare_scope(QUESTION)
    provider = SimpleNamespace(
        instructions=build_instructions(load_faq()),
        settings=Settings(openai_model="fictional-test-model"),
        generate_answer=AsyncMock(return_value=scope.approved_answer),
    )
    store = Mock()
    store.lookup.return_value = None
    factory = Mock(return_value=store)
    provider_factory = Mock(return_value=provider)
    monkeypatch.setattr("app.main.create_cache_store", factory)
    monkeypatch.setattr("app.main.create_provider", provider_factory)
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, tenant_id=tenant_id, scope=scope, provider=provider,
            store=store, factory=factory, provider_factory=provider_factory,
        )


def test_exact_hit_skips_provider_even_without_api_key(cache_setup):
    setup = cache_setup
    setup.store.lookup.return_value = setup.scope.approved_answer
    setup.provider_factory.side_effect = AssertionError("A hit must not construct the LLM provider")
    response = setup.client.post("/ask", json={"question": "  " + QUESTION + "  "})
    assert response.status_code == 200
    assert response.json()["cache_status"] == "exact_hit"
    assert response.json()["answer"] == setup.scope.approved_answer
    setup.provider_factory.assert_not_called()
    setup.store.save.assert_not_called()


def test_miss_generates_and_saves_only_approved_answer(cache_setup):
    setup = cache_setup
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["cache_status"] == "miss"
    assert response.json()["cache_reason"] == "stored"
    setup.provider.generate_answer.assert_awaited_once_with(QUESTION)
    setup.store.save.assert_called_once_with(setup.scope, setup.scope.approved_answer)


@pytest.mark.parametrize("question", [
    "Where is my refund for order 48321?",
    "My email is person@example.invalid; how do I reset my password?",
    "Cancel my order", "How do I return unworn shoes? My account is 48321.",
    "Can the FAQ tell me where my personal refund is?",
    "What about the other pair?", "how do i return unworn shoes?",
])
def test_nonallowlisted_or_personal_questions_skip_all_cache_io(cache_setup, question):
    setup = cache_setup
    response = setup.client.post("/ask", json={"question": question})
    assert response.status_code == 200
    assert response.json()["cache_status"] == "bypass"
    assert response.json()["cache_reason"] == "ineligible_question"
    setup.factory.assert_not_called()
    setup.provider.generate_answer.assert_awaited_once_with(question)


@pytest.mark.parametrize("answer", [
    "Refund for order 48321 belongs to person@example.invalid.",
    "Your account has a special 90-day return window.",
    "Here is an unverified paraphrase of the return policy.",
])
def test_personal_unsupported_or_unverified_answers_are_not_saved(cache_setup, answer):
    setup = cache_setup
    setup.provider.generate_answer.return_value = answer
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["answer"] == answer
    assert response.json()["cache_reason"] == "answer_or_context_not_admitted"
    setup.store.save.assert_not_called()


def test_unapproved_cached_content_is_not_served(cache_setup):
    setup = cache_setup
    setup.store.lookup.return_value = "Private information: fictional account 48321"
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_status"] == "miss"
    assert response.json()["answer"] == setup.scope.approved_answer
    setup.provider.generate_answer.assert_awaited_once()


def test_request_cannot_select_another_tenant(cache_setup):
    setup = cache_setup
    response = setup.client.post("/ask", json={"question": QUESTION, "tenant_id": str(uuid4())})
    assert response.status_code == 403
    setup.factory.assert_not_called()
    setup.provider_factory.assert_not_called()


def test_matching_tenant_assertion_is_accepted(cache_setup):
    setup = cache_setup
    response = setup.client.post("/ask", json={"question": QUESTION, "tenant_id": str(setup.tenant_id)})
    assert response.status_code == 200
    assert setup.store.lookup.call_args.args[0].tenant_id == setup.tenant_id


@pytest.mark.parametrize("operation, reason, status", [
    ("lookup", "database_unavailable", "bypass"),
    ("save", "cache_write_failed", "miss"),
])
def test_database_failure_preserves_generated_answer(cache_setup, operation, reason, status):
    setup = cache_setup
    getattr(setup.store, operation).side_effect = SQLAlchemyError("private-database-diagnostics")
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["answer"] == setup.scope.approved_answer
    assert response.json()["cache_reason"] == reason
    assert response.json()["cache_status"] == status
    assert "private-database" not in response.text
    setup.provider.generate_answer.assert_awaited_once()
    if operation == "lookup":
        setup.store.save.assert_not_called()


def test_generation_failure_never_saves(cache_setup):
    setup = cache_setup
    setup.provider.generate_answer.side_effect = LLMError(504, "Safe timeout.")
    assert setup.client.post("/ask", json={"question": QUESTION}).status_code == 504
    setup.store.save.assert_not_called()


def test_generation_context_change_prevents_admission(cache_setup):
    setup = cache_setup
    setup.provider.instructions += "Changed instructions."
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_reason"] == "answer_or_context_not_admitted"
    setup.store.save.assert_not_called()


def test_unknown_tenant_is_not_treated_as_database_outage(cache_setup):
    setup = cache_setup
    setup.store.lookup.side_effect = LLMError(404, "The configured cache tenant does not exist.")
    assert setup.client.post("/ask", json={"question": QUESTION}).status_code == 404
    setup.provider_factory.assert_not_called()


@pytest.mark.parametrize("question", [
    "Do NOT return item 48321; is the limit 14 or 30 days?",
    "Can I return opened items?", "Can I return unopened items?",
    "A  B\nC!", "返品できますか？",
])
def test_normalization_preserves_meaningful_details(question):
    assert normalize_question("  " + question + "  ") == question


@pytest.mark.parametrize("change", ["model", "tokens", "faq", "ttl"])
def test_exact_identity_changes_with_answer_context(cache_setup, monkeypatch, change):
    setup = cache_setup
    if change == "model":
        monkeypatch.setenv("OPENAI_MODEL", "another-fictional-model")
    elif change == "tokens":
        monkeypatch.setenv("OPENAI_MAX_OUTPUT_TOKENS", "2048")
    elif change == "ttl":
        monkeypatch.setenv("CACHE_TTL_SECONDS", "60")
    else:
        faq = load_faq().replace("30 days", "14 days")
        monkeypatch.setattr("app.exact_cache.load_faq", lambda: faq)
    changed, _ = prepare_scope(QUESTION)
    assert changed.exact_key != setup.scope.exact_key


def test_invalid_tenant_id_is_rejected(cache_setup):
    response = cache_setup.client.post("/ask", json={"question": QUESTION, "tenant_id": "not-a-uuid"})
    assert response.status_code == 422
    cache_setup.factory.assert_not_called()


def test_missing_database_credentials_fall_back_to_generation(cache_setup):
    setup = cache_setup
    try:
        DatabaseSettings(password="")
    except ValidationError as exc:
        setup.store.lookup.side_effect = exc
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 200
    assert response.json()["cache_reason"] == "database_unavailable"
    setup.provider.generate_answer.assert_awaited_once()
    setup.store.save.assert_not_called()


def test_faq_change_during_request_prevents_storage(cache_setup, monkeypatch):
    setup = cache_setup

    async def changed_source(question):
        monkeypatch.setattr("app.exact_cache.load_faq", lambda: load_faq().replace("30 days", "14 days"))
        return setup.scope.approved_answer

    setup.provider.generate_answer.side_effect = changed_source
    response = setup.client.post("/ask", json={"question": QUESTION})
    assert response.json()["cache_reason"] == "answer_or_context_not_admitted"
    setup.store.save.assert_not_called()
