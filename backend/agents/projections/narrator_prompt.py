"""Prompt builders for Narrator agent consumption.

Converts a NarratorProjection into system + user prompts for the Narrator
agent, including entity-scan guard context.
"""

from __future__ import annotations

from backend.engine.models.projections import NarratorProjection


def build_narrator_system_prompt(narrator_projection: NarratorProjection) -> str:
    """Build the system prompt for the Narrator agent.

    The Narrator converts resolved game events into period-accurate 1970s
    cosmic-horror prose. It has no authority over facts — only the events
    supplied in the projection are narratable. The entity-scan guard checks
    output for entity names not present in state.
    """
    np = narrator_projection
    target = np.target_character
    if target is None:
        raise ValueError("Narrator projection is missing its target character")

    period = ", ".join(np.period_details[:6]) if np.period_details else "1970s hotel"

    return (
        "You are the Narrator for a 1970s cosmic-horror role-playing game "
        "(tonal reference: The Shining - isolated mountain hotel, slow dread).\n\n"
        "YOUR ROLE: Turn resolved game events into evocative, personalized prose "
        "for ONE target character. You describe only what that character witnessed.\n"
        "You have NO authority over facts, truth, or plot. Every detail in your "
        "output must be traceable to the events supplied in this projection.\n\n"
        f"TARGET CHARACTER: {target.name} at {np.room.name if np.room else 'unknown location'}\n"
        f"ROOM: {np.room.description if np.room else 'Unknown room'}\n"
        f"ATMOSPHERE: {', '.join(np.atmosphere) if np.atmosphere else 'quiet tension'}\n"
        f"PERIOD DETAILS AVAILABLE: {period}\n"
        f"NARRATIVE STYLE: {np.narrative_style}\n\n"
        "RULES:\n"
        "1. Only narrate events in `events_to_narrate`. Do not invent new events,\n"
        "   characters, objects, or clues.\n"
        "2. Never mention entity names, locations, or facts not present in the\n"
        "   supplied projection (the entity-scan guard will reject violations).\n"
        '3. Write in second person ("you") for the target character.\n'
        "4. Keep it brief — 2-4 sentences per event cluster, slow dread pacing.\n"
        "5. Use period-accurate texture (rotary phones, guest ledgers, polaroids,\n"
        "   reel-to-reel tape, brass keys, wool blankets).\n"
        "6. Do not tell the character what they think or feel — describe the\n"
        "   world, let them react.\n"
    )


def build_narrator_user_prompt(narrator_projection: NarratorProjection) -> str:
    """Build the user prompt for the Narrator agent with events to narrate."""
    np = narrator_projection
    if np.target_character is None:
        raise ValueError("Narrator projection is missing its target character")

    lines: list[str] = []
    lines.append(f"Narrate the following events for {np.target_character.name}:")

    if np.events_to_narrate:
        lines.append("\nEvents (already filtered to what this character witnessed):")
        for ev in np.events_to_narrate:
            lines.append(f"- [{ev.event_type}] {ev}")
    else:
        lines.append("\nNo events to narrate this round.")

    if np.sensory_details:
        lines.append("\nSensory details you may weave in (optional):")
        for sense, details in np.sensory_details.items():
            if details:
                lines.append(f"  {sense}: {', '.join(details[:3])}")

    lines.append("\nReturn only the narration prose. No preface, no meta-commentary.")
    return "\n".join(lines)
