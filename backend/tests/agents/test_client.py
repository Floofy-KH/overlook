from __future__ import annotations

import json
import logging

import httpx
import pytest

from backend.agents.client import (
    OpenAICompatibleClient,
    OpenAICompatibleConfig,
    OpenRouterClient,
    OpenRouterConfig,
)


@pytest.mark.asyncio
async def test_chat_completion_exposes_provider_truncation_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "cut off prose"}, "finish_reason": "length"}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 8, "cost": 0.001},
            },
        )

    client = OpenRouterClient(OpenRouterConfig(api_key="test-key"))
    client._client = httpx.AsyncClient(
        base_url="https://openrouter.test/api/v1",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer test-key"},
    )
    try:
        result = await client.chat_completion(
            [{"role": "user", "content": "test"}], trace_id="trace-test"
        )
    finally:
        await client.close()

    assert result.content == "cut off prose"
    assert result.finish_reason == "length"
    assert result.is_truncated is True
    assert client.stats["total_calls"] == 1
    assert client.stats["total_tokens"] == 12


@pytest.mark.asyncio
async def test_chat_completion_logs_safe_diagnostics_and_generation_id(caplog):
    caplog.set_level(logging.INFO, logger="nightshift.agents.client")

    sent_payload: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent_payload.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "gen-test",
                "model": "provider/model",
                "choices": [
                    {
                        "message": {
                            "content": "private response prose",
                            "reasoning": "private hidden reasoning",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 4,
                    "completion_tokens": 3,
                    "cost": 0.001,
                    "completion_tokens_details": {"reasoning_tokens": 1},
                },
            },
        )

    client = OpenRouterClient(OpenRouterConfig(api_key="test-key"))
    client._client = httpx.AsyncClient(
        base_url="https://openrouter.test/api/v1",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer test-key"},
    )
    try:
        await client.chat_completion(
            [{"role": "user", "content": "private prompt content"}],
            trace_id="trace-test",
            call_type="narrator",
            max_tokens=500,
            reasoning={"enabled": False},
        )
    finally:
        await client.close()

    entry = json.loads(caplog.records[0].message)
    assert entry["trace_id"] == "trace-test"
    assert entry["call_type"] == "narrator"
    assert entry["response_id"] == "gen-test"
    assert entry["provider_model"] == "provider/model"
    assert entry["prompt_tokens"] == 4
    assert entry["completion_tokens"] == 3
    assert entry["cost_usd"] == 0.001
    assert entry["response_content_chars"] == len("private response prose")
    assert entry["response_reasoning_chars"] == len("private hidden reasoning")
    assert entry["response_usage_details"]["completion_tokens_details"] == {"reasoning_tokens": 1}
    assert entry["request_max_tokens"] == 500
    assert sent_payload["max_tokens"] == 500
    assert sent_payload["reasoning"] == {"enabled": False}
    assert "private prompt content" not in caplog.text
    assert "private response prose" not in caplog.text
    assert "private hidden reasoning" not in caplog.text


@pytest.mark.asyncio
async def test_rejected_request_logs_request_length_without_content(caplog):
    caplog.set_level(logging.WARNING, logger="nightshift.agents.client")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "context too long"}})

    client = OpenRouterClient(OpenRouterConfig(api_key="test-key"))
    client._client = httpx.AsyncClient(
        base_url="https://openrouter.test/api/v1",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer test-key"},
    )
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await client.chat_completion(
                [{"role": "user", "content": "private prompt"}],
                trace_id="trace-test",
                call_type="narrator",
                max_tokens=500,
            )
    finally:
        await client.close()

    assert "status=400" in caplog.text
    assert "request_chars=14" in caplog.text
    assert "max_tokens=500" in caplog.text
    assert "private prompt" not in caplog.text


@pytest.mark.asyncio
async def test_generic_client_requires_model_when_none_is_configured():
    client = OpenAICompatibleClient(OpenAICompatibleConfig(max_retries=1))
    with pytest.raises(ValueError, match="No model configured"):
        await client.chat_completion(
            [{"role": "user", "content": "hello"}], trace_id="missing-model"
        )
    await client.close()


@pytest.mark.asyncio
async def test_generic_client_supports_local_endpoint_without_auth_or_reasoning():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
        )

    config = OpenAICompatibleConfig(
        base_url="http://local.test/v1",
        default_model="test-local-model",
        max_retries=1,
    )
    client = OpenAICompatibleClient(config)
    client._client = httpx.AsyncClient(
        base_url=config.base_url,
        transport=httpx.MockTransport(handler),
    )
    try:
        result = await client.chat_completion(
            [{"role": "user", "content": "hello"}],
            trace_id="local-trace",
            reasoning={"enabled": False},
        )
    finally:
        await client.close()

    assert result.content == "ok"
    assert result.prompt_tokens == 3
    assert result.completion_tokens == 2
    assert result.cost_usd == 0.0
    assert captured["url"] == "http://local.test/v1/chat/completions"
    assert captured["authorization"] is None
    sent_payload = captured["payload"]
    assert isinstance(sent_payload, dict)
    assert sent_payload["model"] == "test-local-model"
    assert "reasoning" not in sent_payload


@pytest.mark.asyncio
async def test_chat_completion_marks_normal_stop_as_complete():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "complete"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 3},
            },
        )

    client = OpenRouterClient(OpenRouterConfig(api_key="test-key"))
    client._client = httpx.AsyncClient(
        base_url="https://openrouter.test/api/v1",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer test-key"},
    )
    try:
        result = await client.chat_completion(
            [{"role": "user", "content": "test"}], trace_id="trace-test"
        )
    finally:
        await client.close()

    assert result.finish_reason == "stop"
    assert result.is_truncated is False
