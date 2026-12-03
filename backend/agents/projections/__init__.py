"""Prompt builders from engine projections for agent consumption.

Converts engine CharacterProjection/NPCProjection/KeeperProjection into
LLM-ready prompt context, ensuring agents only see sanitized views.
"""

from .npc_prompt import build_npc_system_prompt, build_npc_user_prompt
from .narrator_prompt import build_narrator_system_prompt, build_narrator_user_prompt

__all__ = [
    "build_npc_system_prompt",
    "build_npc_user_prompt",
    "build_narrator_system_prompt",
    "build_narrator_user_prompt",
]
