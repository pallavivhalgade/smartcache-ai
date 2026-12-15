"""Exercise real incoming authentication and bounded requests without paid calls."""

from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.security import authorize, reset_limiter

KEY = "fictional-local-service-credential-32-characters"


@pytest.fixture
def secure_client(monkeypatch):
    app.dependency_overrides.pop(authorize, None)
    monkeypatch.setenv("SMARTCACHE_API_KEY", KEY)
    reset_limiter()
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("header", [None, "Bearer incorrect", "Basic ZmFrZQ==", "Bearer"])
def test_missing_or_wrong_credential_never_reaches_provider(secure_client, monkeypatch, header):
    provider = Mock(side_effect=AssertionError("Unauthorized caller reached provider"))
    monkeypatch.setattr("app.main.create_provider", provider)
    response = secure_client.post("/ask", json={"question": "hello"},
                                  headers={"Authorization": header} if header else {})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert KEY not in response.text
    provider.assert_not_called()


def test_unconfigured_auth_fails_closed_but_health_and_ui_work(secure_client, monkeypatch):
    monkeypatch.delenv("SMARTCACHE_API_KEY")
    assert secure_client.post("/ask", json={"question": "hello"}).status_code == 503
    assert secure_client.get("/health").json() == {"status": "ok"}
    assert secure_client.get("/").status_code == 200


def test_valid_key_and_offline_mode_work_without_openai(secure_client, monkeypatch):
    monkeypatch.setenv("APP_MODE", "demo")
    response = secure_client.post("/ask", json={"question": "How do I reset my password?"},
                                  headers={"Authorization": f"Bearer {KEY}"})
    assert response.status_code == 200
    assert response.json()["model"] == "offline-demo"
    assert "Forgot password" in response.json()["answer"]


def test_rate_limit_is_after_auth_and_does_not_call_provider(secure_client, monkeypatch):
    monkeypatch.setenv("REQUESTS_PER_MINUTE", "1")
    headers = {"Authorization": f"Bearer {KEY}"}
    assert secure_client.get("/status").status_code == 401
    assert secure_client.get("/status", headers=headers).status_code == 200
    response = secure_client.post("/ask", json={"question": "hello"}, headers=headers)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"


@pytest.mark.parametrize("setting", ["0", "oops", "10001"])
def test_invalid_limit_configuration_fails_closed(secure_client, monkeypatch, setting):
    monkeypatch.setenv("REQUESTS_PER_MINUTE", setting)
    assert secure_client.get("/status", headers={"Authorization": f"Bearer {KEY}"}).status_code == 503


def test_streamed_body_limit_without_content_length(secure_client):
    def oversized():
        yield b'{"question":"'
        yield b"x" * 17000
        yield b'"}'
    response = secure_client.post("/ask", content=oversized(), headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_validation_does_not_echo_sensitive_input(secure_client):
    response = secure_client.post("/ask", json={"question": {"private": "fictional-sensitive-marker"}},
                                  headers={"Authorization": f"Bearer {KEY}"})
    assert response.status_code == 422
    assert "fictional-sensitive-marker" not in response.text


def test_ui_assets_are_local_and_secret_free(secure_client):
    assert "Northstar" in secure_client.get("/").text
    script = secure_client.get("/static/app.js")
    assert script.status_code == 200
    assert "localStorage" not in script.text
    assert "innerHTML" not in script.text
    assert KEY not in script.text
    assert script.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in script.headers["content-security-policy"]


def test_existing_fastapi_documentation_and_bearer_schema_remain_available(secure_client):
    assert secure_client.get("/docs").status_code == 200
    assert secure_client.get("/redoc").status_code == 200
    schema = secure_client.get("/openapi.json").json()
    assert schema["paths"]["/ask"]["post"]["security"] == [{"HTTPBearer": []}]
    assert "cdn.jsdelivr.net" in secure_client.get("/docs").headers["content-security-policy"]
    assert "cdn.jsdelivr.net" not in secure_client.get("/").headers["content-security-policy"]


def test_readiness_requires_database_and_configuration(secure_client):
    response = secure_client.get("/ready", headers={"Authorization": f"Bearer {KEY}"})
    assert response.status_code == 503
    assert "password" not in response.text


def test_total_request_deadline_cancels_generation(secure_client, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    cancelled = []
    async def slow_answer(question):
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.append(True)
    monkeypatch.setattr("app.main.REQUEST_DEADLINE_SECONDS", 0.01)
    monkeypatch.setattr("app.main.create_provider", lambda: SimpleNamespace(generate_answer=slow_answer))
    response = secure_client.post("/ask", json={"question": "hello"},
                                  headers={"Authorization": f"Bearer {KEY}"})
    assert response.status_code == 504
    assert cancelled == [True]
