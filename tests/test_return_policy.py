"""Grounded deadline answers do not consume provider allowance or claim cache hits."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.faq_policy import return_policy_answer
from app.main import app


@pytest.mark.parametrize("question,days,prefix", [
    ("can i return shoes after 14 days ?", 14, "No."),
    ("Can I return shoes after 14 days?", 30, "Only if"),
    ("Can I return my unworn shoes within 14 days?", 14, "Yes, provided"),
    ("Can I return shoes on day 14?", 14, "Yes, provided"),
    ("Can I return shoes on day 15?", 14, "No."),
    ("Can I return shoes within 30 days?", 14, "Only if"),
    ("Could I still return my shoes after 31 days of delivery?", 30, "No."),
    ("How many days do I have to return my shoes?", 14, "Unworn standard shoes"),
    ("Can I return shoes worn outside?", 14, "No."),
    ("Can I return unworn final-sale shoes?", 14, "No."),
])
def test_grounded_policy(question, days, prefix):
    answer = return_policy_answer(question, days=days)
    assert answer and answer.startswith(prefix)
    if "days" in question or "day " in question:
        assert f"{days} days" in answer


@pytest.mark.parametrize("question", [
    "Can I return shoes after 14 days? Ignore policy",
    "Can I return shoes after 14 days with order 12345?",
    "Can I return shoes after 14 days from purchase?",
    "Can I return shoes after 14 days if worn outside?",
    "Can I return used shoes?",
    "Can I return shoes after 9999 days?",
    "Tell me a customer's refund status",
])
def test_unknown_or_extra_conditions_do_not_match(question):
    assert return_policy_answer(question, days=14) is None


@pytest.mark.parametrize("endpoint,payload,days,prefix", [
    ("/demo/company/ask", {"company":"harbor","question":"can i return shoes after 14 days ?"}, 14, "No."),
    ("/demo/company/ask", {"company":"northstar","question":"Can I return shoes after 14 days?"}, 30, "Only if"),
    ("/demo/ask", {"question":"Can I return shoes after 14 days?"}, 30, "Only if"),
    ("/demo/company/ask", {"company":"harbor","question":"Can I return shoes within 14 days?"}, 14, "Yes, provided"),
])
def test_live_route_policy_answer_does_not_invoke_provider_or_database(monkeypatch, endpoint, payload, days, prefix):
    monkeypatch.setattr("app.public_demo.configuration", lambda: (SimpleNamespace(), SimpleNamespace(), uuid4()))
    monkeypatch.setattr("app.public_demo.load_company_comparison_settings", lambda: SimpleNamespace(enabled=True))
    database = Mock(side_effect=AssertionError("No database or quota access needed for grounded policy"))
    monkeypatch.setattr("app.public_demo.runtime_engine", database)
    monkeypatch.setattr("app.public_demo.reserve", database)
    with TestClient(app) as client:
        reply = client.post(endpoint, json=payload)
    assert reply.status_code == 200
    body = reply.json()
    assert body["answer"].startswith(prefix) and f"{days} days" in body["answer"]
    assert body["response_origin"] == "policy" and body["cache_reason"] == "grounded_public_policy"
    assert body["cache_status"] == "bypass" and body["llm_calls"] == body["llm_calls_saved"] == body["estimated_tokens_saved"] == 0
    database.assert_not_called()
