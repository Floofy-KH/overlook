"""Shared configuration for backend tests."""

import pytest


@pytest.fixture(autouse=True)
def set_placeholder_llm_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow default LLM clients in tests without enabling network calls."""
    monkeypatch.setenv("OVERLOOK_OPENAI_KEY", "test-key")
