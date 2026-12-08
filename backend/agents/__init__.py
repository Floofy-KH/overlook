"""Agent layer for the Nightshift engine.

LLM components behind the proposal contract:
- Keeper (orchestrator): intent parsing → structured action proposals
- Voices: NPC agents with knowledge slices + belief modes
- Narrator: prose generation from resolved events

Boundary contract: agents receive projections (sanitized context) and return
proposals (schema-validated tool calls / narration drafts). The engine
validates and applies. No agent ever mutates state directly.
"""

from __future__ import annotations

from backend.agents.client import (
    LLMCallResult,
    LLMClient,
    OpenAICompatibleClient,
    OpenAICompatibleConfig,
    OpenRouterClient,
    OpenRouterConfig,
)
from backend.agents.keeper.llm_keeper import KeeperProposal, LLMKeeper
from backend.agents.keeper.scripted import ScriptedKeeper

__all__ = [
    "LLMCallResult",
    "LLMClient",
    "OpenAICompatibleClient",
    "OpenAICompatibleConfig",
    "OpenRouterClient",
    "OpenRouterConfig",
    "KeeperProposal",
    "LLMKeeper",
    "ScriptedKeeper",
]
