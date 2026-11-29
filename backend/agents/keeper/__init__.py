"""Scripted Keeper for the Nightshift engine.

Deterministic policy-based action generation for player characters.
No LLM calls - pure Python logic for testing and M1 baseline.
"""

from __future__ import annotations

from backend.agents.keeper.policy import (
    PRIORITY_INVESTIGATION,
    PRIORITY_NPC_COMMUNICATION,
    PRIORITY_REST,
    PRIORITY_RIFT_REDUCTION,
    PRIORITY_SAFETY,
    ActionContext,
    decide_action,
    resolve_intent,
)
from backend.agents.keeper.scripted import ScriptedKeeper

__all__ = [
    "ScriptedKeeper",
    "resolve_intent",
    "decide_action",
    "ActionContext",
    "PRIORITY_NPC_COMMUNICATION",
    "PRIORITY_INVESTIGATION",
    "PRIORITY_SAFETY",
    "PRIORITY_RIFT_REDUCTION",
    "PRIORITY_REST",
]
