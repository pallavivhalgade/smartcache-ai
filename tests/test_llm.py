"""Test the adapter with mocked SDK calls and real SDK response/error types."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
import httpx2
from openai import (
    APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError,
    PermissionDeniedError, RateLimitError,
)
from openai.types.responses import Response

from app.config import Settings
from app.llm import LLMError, OpenAIProvider, create_provider


def make_response(text="A fictional FAQ answer.", status="completed"):
    """Use the SDK's parser, including its real output_text property."""
    return Response.model_validate({
        "id": "resp_fictional", "created_at": 0, "model": "fictional-test-model",
        "object": "response", "parallel_tool_calls": False,
        "tool_choice": "auto", "tools": [], "status": status,
        "output": [{
            "id": "msg_fictional", "type": "message", "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }],
    })


@pytest.fixture
def sdk(monkeypatch):
    create = AsyncMock(return_value=make_response())
    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=client)
    context.__aexit__ = AsyncMock(return_value=False)
    constructor = Mock(return_value=context)
    monkeypatch.setattr("app.llm.AsyncOpenAI", constructor)
    return SimpleNamespace(create=create, context=context, constructor=constructor)


@pytest.fixture
def provider():
    return OpenAIProvider(
        Settings(openai_api_key="fictional-test-value-not-a-real-key",
                 openai_model="fictional-test-model"),
        "Fictional FAQ: unworn shoes can be returned within 30 days.",
    )


def test_responses_api_success_and_client_cleanup(provider, sdk):
    sdk.create.return_value = make_response("  A fictional FAQ answer.  ")
    assert asyncio.run(provider.generate_answer("How do I return shoes?")) == "A fictional FAQ answer."
    sdk.constructor.assert_called_once_with(
        api_key="fictional-test-value-not-a-real-key", timeout=30.0, max_retries=0
    )
    sdk.create.assert_awaited_once_with(
        model="fictional-test-model", input="How do I return shoes?",
        instructions=provider.instructions, max_output_tokens=1024, store=False,
    )
    assert "unworn shoes" in provider.instructions
    sdk.context.__aexit__.assert_awaited_once()


def test_actual_usage_is_reported_without_estimation(provider, sdk):
    response = make_response()
    response.usage = SimpleNamespace(input_tokens=100, output_tokens=20, total_tokens=120)
    sdk.create.return_value = response
    asyncio.run(provider.generate_answer("Fictional question"))
    assert provider.usage == {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}


@pytest.mark.parametrize("text", ["", " \n\t "])
def test_empty_answer_is_rejected(provider, sdk, text):
    sdk.create.return_value = make_response(text)
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Question"))
    assert caught.value.status_code == 502
    assert caught.value.detail == "The answer provider returned no usable answer."


@pytest.mark.parametrize("status", ["incomplete", "failed", "cancelled", "queued"])
def test_noncompleted_answer_is_rejected_even_with_text(provider, sdk, status):
    sdk.create.return_value = make_response("Potentially partial text", status)
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Question"))
    assert caught.value.status_code == 502
    assert "incomplete" in caught.value.detail


def test_sdk_timeout_is_controlled(provider, sdk):
    sdk.create.side_effect = APITimeoutError(request=httpx2.Request("POST", "https://example.invalid/v1/responses"))
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Question"))
    assert caught.value.status_code == 504
    sdk.context.__aexit__.assert_awaited_once()


def test_total_deadline_cancels_slow_request(provider, sdk):
    provider.settings.openai_timeout_seconds = 0.01

    async def slow_request(**kwargs):
        await asyncio.sleep(60)
        return make_response()

    sdk.create.side_effect = slow_request
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Question"))
    assert caught.value.status_code == 504
    sdk.context.__aexit__.assert_awaited_once()


@pytest.mark.parametrize(
    "error_type, upstream_status, expected_status",
    [(APIStatusError, 500, 502), (RateLimitError, 429, 503),
     (AuthenticationError, 401, 503), (PermissionDeniedError, 403, 503)],
)
def test_provider_failures_do_not_expose_upstream_details(
    provider, sdk, error_type, upstream_status, expected_status
):
    response = httpx2.Response(
        upstream_status, request=httpx2.Request("POST", "https://example.invalid/v1/responses")
    )
    sdk.create.side_effect = error_type(
        "private-upstream-detail-and-credential", response=response,
        body={"private": "provider diagnostics"},
    )
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Question"))
    assert caught.value.status_code == expected_status
    assert "private" not in caught.value.detail
    assert "credential" not in caught.value.detail
    sdk.create.assert_awaited_once()


def test_connection_failure_is_controlled(provider, sdk):
    sdk.create.side_effect = APIConnectionError(request=httpx2.Request("POST", "https://example.invalid/v1/responses"))
    with pytest.raises(LLMError) as caught:
        asyncio.run(provider.generate_answer("Question"))
    assert caught.value.status_code == 502


def test_provider_factory_reads_configured_model_and_faq(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fictional-test-value-not-a-real-key")
    monkeypatch.setenv("OPENAI_MODEL", "fictional-configurable-model")
    provider = create_provider()
    assert provider.settings.openai_model == "fictional-configurable-model"
    assert "Northstar Gear" in provider.instructions


@pytest.mark.parametrize("missing", ["OPENAI_API_KEY", "OPENAI_MODEL"])
def test_provider_factory_requires_both_settings(monkeypatch, missing):
    monkeypatch.setenv("OPENAI_API_KEY", "fictional-test-value-not-a-real-key")
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    monkeypatch.delenv(missing)
    with pytest.raises(LLMError) as caught:
        create_provider()
    assert caught.value.status_code == 503


@pytest.mark.parametrize("value", ["bad", "0", "-1", "nan", "inf", "121"])
def test_invalid_timeout_is_controlled(monkeypatch, value):
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", value)
    with pytest.raises(LLMError) as caught:
        create_provider()
    assert caught.value.status_code == 503
    assert caught.value.detail == "The answer provider configuration is invalid."


@pytest.mark.parametrize("exists", [True, False])
def test_missing_or_empty_faq_is_controlled(monkeypatch, exists):
    monkeypatch.setenv("OPENAI_API_KEY", "fictional-test-value-not-a-real-key")
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    faq_path = Mock()
    if exists:
        faq_path.read_text.return_value = "   "
    else:
        faq_path.read_text.side_effect = FileNotFoundError()
    monkeypatch.setattr("app.llm.FAQ_PATH", faq_path)
    with pytest.raises(LLMError) as caught:
        create_provider()
    assert caught.value.status_code == 503
    assert caught.value.detail == "Support information is temporarily unavailable."
