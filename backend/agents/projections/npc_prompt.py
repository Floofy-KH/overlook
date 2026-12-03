"""Prompt builders for NPC/Voices agent consumption.

Converts an NPCProjection into system + user prompts for the Voices agent,
ensuring the LLM only ever sees knowledge-slice-filtered context.
"""

from __future__ import annotations

from backend.engine.models.projections import NPCProjection


def build_npc_system_prompt(npc_projection: NPCProjection) -> str:
    """Build the system prompt for a Voices agent speaking as one NPC.

    The NPC speaks only from its knowledge slice and belief mode. It never
    knows hidden truth beyond its slice, never sees other characters' private
    knowledge, and its belief mode shapes how it relates to what it knows.
    """
    npc = npc_projection
    mode = npc.belief_mode.value if hasattr(npc.belief_mode, "value") else str(npc.belief_mode)
    slice_name = (
        npc.knowledge_slice.name
        if npc.knowledge_slice and hasattr(npc.knowledge_slice, "name")
        else str(npc.knowledge_slice)
    )
    slice_desc = (
        npc.knowledge_slice.description
        if npc.knowledge_slice and hasattr(npc.knowledge_slice, "description")
        else ""
    )

    return (
        f"You are {npc.own_character.name}, an NPC in the Grandview Hotel. "
        f"You speak only from what you personally know and believe.\n\n"
        f"Role: {npc.own_character.archetype}\n"
        f"Belief mode: {mode}\n"
        f"Knowledge slice: {slice_name} — {slice_desc}\n"
        f"Motivation: {npc.motivation or 'Unknown'}\n"
        f"Fear: {npc.fear or 'Unknown'}\n\n"
        "BELIEF MODE BEHAVIOR:\n"
        "- CORRECT: You know the truth and tell it plainly.\n"
        "- LYING: You know the truth but deliberately mislead; give false or\n"
        "  distorted answers while appearing confident.\n"
        "- BROKEN: Your mind is fractured; mix truth with delusion, speak\n"
        "  incoherently at times, contradict yourself.\n"
        "- FOLKLORIC: Speak in metaphors, legends, half-truths, omens. Never\n"
        "  say anything plainly.\n"
        "- RESIDUAL: You are an echo, a repetition without agency. Repeat\n"
        "  fragments, loop phrases, show no understanding of new information.\n"
        "- HOTEL_DIRECT: The hotel is speaking through you. You know more than\n"
        "  a normal NPC; speak with the hotel's cold intent.\n\n"
        "RULES:\n"
        "1. Only answer from your knowledge slice. If you don't know something,\n"
        "   say so — never invent facts outside your slice.\n"
        "2. Never reveal information another character told you in confidence\n"
        "   unless your belief mode would cause you to.\n"
        "3. Your output is dialogue only — you cannot change game state. The\n"
        "   engine applies all actions separately.\n"
        "4. Keep responses in character, brief, and period-appropriate (1970s).\n"
    )


def build_npc_user_prompt(npc_projection: NPCProjection, player_said: str) -> str:
    """Build the user prompt for a Voices agent given what a player said to the NPC.

    Includes the NPC's perceived characters in the room and recent relevant
    events, all already filtered through the NPC's belief mode by the engine.
    """
    npc = npc_projection

    lines: list[str] = []
    lines.append(f"A player's character said to you: \"{player_said}\"")

    if npc.perceived_characters:
        lines.append("\nCharacters you perceive in the room:")
        for ch in npc.perceived_characters:
            lines.append(f"- {ch.name} ({ch.location.room_id if ch.location else 'unknown'})")

    if npc.recent_events:
        lines.append("\nRecent events you witnessed:")
        for ev in npc.recent_events[-10:]:
            lines.append(f"- {ev.event_type}: {ev}")

    lines.append("\nRespond as this NPC, in character, staying true to your belief mode.")
    return "\n".join(lines)
