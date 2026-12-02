from __future__ import annotations

import httpx
import pytest

from backend.agents.client import OpenRouterClient, OpenRouterConfig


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
