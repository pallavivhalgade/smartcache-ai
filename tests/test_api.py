"""Exercise the HTTP boundary with an in-process client, without paid calls."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.llm import LLMError
from app.schemas import MAX_QUESTION_LENGTH, QuestionRequest


@pytest.fixture
def client(monkeypatch):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def provider(monkeypatch):
    fake = SimpleNamespace(
        generate_answer=AsyncMock(return_value="Unworn shoes may be returned within 30 days."),
        settings=SimpleNamespace(openai_model="fictional-test-model"),
    )
    monkeypatch.setattr("app.main.create_provider", Mock(return_value=fake))
    return fake


def test_health_works_without_provider_configuration(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "question",
    ["How do I return unworn shoes?", "a", "x" * MAX_QUESTION_LENGTH, "返品できますか？"],
    ids=["normal", "minimum-length", "maximum-length", "unicode"],
)
def test_valid_question_returns_answer(client, provider, question):
    response = client.post("/ask", json={"question": question})
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "Unworn shoes may be returned within 30 days."
    assert body["model"] == "fictional-test-model"
    assert body["request_id"]
    assert body["elapsed_ms"] >= 0
    provider.generate_answer.assert_awaited_once_with(question)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"question": ""},
        {"question": " \t\n "},
        {"question": None},
        {"question": 123},
        {"question": True},
        {"question": ["hello"]},
        {"question": {"text": "hello"}},
        {"question": "x" * (MAX_QUESTION_LENGTH + 1)},
        {"question": "Hello", "unsupported": "field"},
        ["hello"],
    ],
    ids=[
        "missing", "empty", "whitespace-only", "null", "number", "boolean",
        "list-value", "object-value", "too-long", "unknown-field", "list-body",
    ],
)
def test_invalid_question_is_rejected_before_handler(client, monkeypatch, payload):
    factory = Mock(side_effect=AssertionError("Invalid input reached provider setup"))
    monkeypatch.setattr("app.main.create_provider", factory)
    response = client.post("/ask", json=payload)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    factory.assert_not_called()


def test_missing_body_is_rejected(client):
    assert client.post("/ask").status_code == 422


def test_malformed_json_is_rejected(client):
    response = client.post(
        "/ask", content='{"question":', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422


def test_question_trims_only_outer_whitespace():
    request = QuestionRequest(question="  Can I return unopened items?  ")
    assert request.question == "Can I return unopened items?"


def test_question_preserves_meaningful_details():
    question = "Do NOT return item 48321; is the limit 14 or 30 days?"
    assert QuestionRequest(question=question).question == question


def test_ask_requires_configuration_but_health_does_not(client):
    response = client.post("/ask", json={"question": "How do I return shoes?"})
    assert response.status_code == 503
    assert response.json() == {"detail": "The answer provider is not configured."}
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("code", [502, 503, 504])
def test_provider_errors_are_controlled(client, provider, code):
    provider.generate_answer.side_effect = LLMError(code, "Safe public error.")
    response = client.post("/ask", json={"question": "How do I return shoes?"})
    assert response.status_code == code
    assert response.json() == {"detail": "Safe public error."}


def test_repeated_questions_each_call_provider(client, provider):
    payload = {"question": "How do I return unworn shoes?"}
    first = client.post("/ask", json=payload)
    second = client.post("/ask", json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json()["request_id"] != second.json()["request_id"]
    assert provider.generate_answer.await_count == 2
