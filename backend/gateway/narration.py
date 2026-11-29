"""Narration for the Nightshift gateway.

Builds NarrationPayload from events and projections.
For M1, generates structured payload with event summaries and projections.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from ..engine.models import (
    CharacterId,
    CharacterSheet,
    GameEvent,
    GameState,
    ProjectionContext,
    ProjectionType,
)
from ..engine.models.ids import SessionId
from ..engine.models.projections import (
    build_player_projection,
)


@dataclass(frozen=True, slots=True)
class CharacterNarration:
    """Narration for a specific character."""

    character_id: CharacterId
    prose_summary: str  # Human-readable summary of what happened to them
    event_summaries: list[str]  # Structured event summaries
    projection: dict  # The character's projection (serialized)


@dataclass(frozen=True, slots=True)
class NarrationPayload:
    """Complete narration payload for a round."""

    session_id: SessionId
    round_number: int
    timestamp: str
    events: list[GameEvent]  # All events that occurred
    character_narrations: dict[CharacterId, CharacterNarration]
    keeper_summary: str  # Summary for keeper agent
    narrator_notes: list[str] = field(default_factory=list)  # Atmosphere/style notes


def narrate_events(
    events: list[GameEvent],
    state: GameState,
    round_number: int,
) -> NarrationPayload:
    """
    Build a NarrationPayload from events and current state.

    For each character:
    - Build their projection
    - Generate event summaries for events they witnessed
    - Generate prose summary (stub: event.type + key fields)

    Returns structured NarrationPayload.
    """
    timestamp = datetime.now(UTC).isoformat()

    # Build projections for all player characters
    character_narrations = {}

    for char_id, character in state.characters.items():
        # Skip NPCs for player narrations
        if char_id in state.npcs:
            continue

        # Build player projection using the character's player_id
        if not character.player_id:
            continue  # Skip characters without player (shouldn't happen for PCs)

        context = ProjectionContext(
            projection_type=ProjectionType.PLAYER,
            recipient_id=character.player_id,
            session_id=state.session_id,
            round_number=round_number,
            include_private_thoughts=False,
            include_hidden_truth=False,
            max_events=50,
        )

        projection = build_player_projection(state, character.player_id, context)

        # Filter events this character witnessed
        witnessed_events = _filter_witnessed_events(events, char_id)

        # Generate event summaries
        event_summaries = [_summarize_event(e, char_id) for e in witnessed_events]

        # Generate prose summary (stub)
        prose_summary = _generate_prose_summary(witnessed_events, character, state)

        # Serialize projection (exclude non-serializable fields)
        projection_dict = _serialize_projection(projection)

        character_narrations[char_id] = CharacterNarration(
            character_id=char_id,
            prose_summary=prose_summary,
            event_summaries=event_summaries,
            projection=projection_dict,
        )

    # Keeper summary
    keeper_summary = _generate_keeper_summary(events, state, round_number)

    # Narrator notes (atmosphere)
    narrator_notes = _generate_narrator_notes(state)

    return NarrationPayload(
        session_id=state.session_id,
        round_number=round_number,
        timestamp=timestamp,
        events=events,
        character_narrations=character_narrations,
        keeper_summary=keeper_summary,
        narrator_notes=narrator_notes,
    )


def _filter_witnessed_events(events: list[GameEvent], character_id: CharacterId) -> list[GameEvent]:
    """Filter events to only those witnessed by the character."""
    witnessed = []
    for event in events:
        witness_ids = getattr(event, "witness_ids", [])
        actor_id = getattr(event, "actor_id", None)

        # Explicit delivery/participant fields supplement event witness metadata.
        recipients = set(witness_ids)
        recipients.update(getattr(event, "heard_by", []))
        recipients.update(getattr(event, "to_ids", []))
        recipients.update(
            getattr(event, field, None)
            for field in ("target_id", "character_id", "reader_id")
            if getattr(event, field, None) is not None
        )
        if character_id in recipients or character_id == actor_id:
            witnessed.append(event)
        # Also include public events (round start/end, storm advance, etc.)
        elif event.event_type.value in (
            "round_start",
            "round_end",
            "storm_advance",
            "night_advance",
            "session_start",
            "session_end",
        ):
            witnessed.append(event)

    return witnessed


def _summarize_event(event: GameEvent, character_id: CharacterId) -> str:
    """Generate a structured summary of an event for a character."""
    event_type = event.event_type.value
    actor_id = getattr(event, "actor_id", None)

    # Keep private payloads out of summaries shown to uninvolved characters.
    if event_type == "talk" and character_id not in {
        getattr(event, "actor_id", None),
        getattr(event, "target_id", None),
    }:
        return "A private conversation occurred."
    if event_type in {"phone", "share"} and character_id not in {
        getattr(event, "actor_id", None),
        getattr(event, "target_id", None),
    }:
        return "A private interaction occurred."
    if event_type in {"whisper", "show_thing"} and character_id != getattr(
        event, "target_id", None
    ):
        return "A private event occurred."

    summaries = {
        "move": lambda e: (
            f"{_get_actor_name(e, character_id)} moved from {e.from_room} to {e.to_room}"
        ),
        "examine": lambda e: (
            f"{_get_actor_name(e, character_id)} examined {e.target_id}"
            + (f" and found {len(e.revelations)} clues" if e.revelations else "")
        ),
        "talk": lambda e: (
            (
                f"You talked to {e.target_id}"
                if character_id == e.actor_id
                else "Someone talked to you"
            )
            + (f" about {e.topic}" if e.topic else "")
        ),
        "shout": lambda e: (
            f'You shouted: "{e.message}"'
            if character_id == e.actor_id
            else f'You heard a shout: "{e.message}"'
        ),
        "phone": lambda e: (
            (
                f"You called {e.target_id}"
                if character_id == e.actor_id
                else "You received a phone call"
            )
            + (" [LINE CUT]" if e.line_cut else "")
        ),
        "intercom": lambda e: (
            f'You announced on the intercom ({e.zone_id}): "{e.message}"'
            if character_id == e.actor_id
            else f'You heard an intercom announcement: "{e.message}"'
        ),
        "share": lambda e: (
            f"You shared knowledge with {e.target_id}"
            if character_id == e.actor_id
            else "Someone shared knowledge with you"
        ),
        "use": lambda e: f"{_get_actor_name(e, character_id)} used {e.target_id}: {e.effect}",
        "read_journal": lambda e: (
            f"{_get_actor_name(e, character_id)} read journal entry {e.journal_entry_id}"
        ),
        "whisper": lambda e: (
            f'A whisper reached {e.target_id}: "{e.content}"'
            + (" [TRUE]" if e.is_true else " [FALSE]")
        ),
        "show_thing": lambda e: (
            f"{e.target_id} saw a vision: {e.description}"
            + (" [REAL]" if e.is_real else " [HALLUCINATION]")
        ),
        "lock_door": lambda e: (
            f"The door to {e.room_id} was {'locked' if e.locked else 'unlocked'}"
        ),
        "corrupt_echo": lambda e: (
            f"NPC {e.npc_id}'s behavior shifted: {e.old_mode} -> {e.new_mode}"
        ),
        "revelation": lambda e: f"{e.character_id} learned: {e.lore_fact_id} (Tier {e.tier.value})",
        "sanity_change": lambda e: f"{e.character_id} sanity changed by {e.delta} ({e.cause})",
        "rift_change": lambda e: (
            f"Trust between {e.character_id} and {e.target_id} changed by {e.delta}"
        ),
        "storm_advance": lambda e: f"Storm advanced to stage {e.new_stage}: {', '.join(e.effects)}",
        "night_advance": lambda e: (
            f"Night {e.new_night} began. Hotel activity reset to {e.hotel_activity_reset}"
        ),
        "round_start": lambda e: f"Round {e.round_number} began",
        "round_end": lambda e: f"Round {e.round_number} ended ({e.actions_processed} actions)",
        "knowledge_gained": lambda e: (
            f"{e.character_id} gained knowledge: {e.lore_fact_id} (via {e.source})"
        ),
        "false_belief_formed": lambda e: (
            f"{e.character_id} formed false belief: {e.belief_content}"
        ),
    }

    summarizer = summaries.get(event_type)
    if summarizer:
        return summarizer(event)

    return f"A {event_type.replace('_', ' ')} event occurred."


def _get_actor_name(event: GameEvent, character_id: CharacterId) -> str:
    """Get actor name for summary (You if it's the character, otherwise name)."""
    actor_id = getattr(event, "actor_id", None)
    if actor_id == character_id:
        return "You"
    elif actor_id:
        return str(actor_id)
    return "Someone"


def _generate_prose_summary(
    events: list[GameEvent],
    character: CharacterSheet,
    state: GameState,
) -> str:
    """Generate a prose summary of events for a character (stub)."""
    if not events:
        return f"{character.name} spends a quiet moment in the {state.get_room(character.location.room_id).name if state.get_room(character.location.room_id) else 'unknown room'}."

    # For M1, just concatenate event summaries
    summaries = []
    for event in events:
        if event.event_type.value in (
            "move",
            "examine",
            "talk",
            "shout",
            "phone",
            "intercom",
            "share",
            "use",
            "read_journal",
        ):
            summaries.append(_summarize_event(event, character.character_id))

    if not summaries:
        return f"{character.name} perceives the hotel's slow turning."

    return ". ".join(summaries) + "."


def _generate_keeper_summary(events: list[GameEvent], state: GameState, round_number: int) -> str:
    """Generate a summary for the keeper agent."""
    action_events = [
        e
        for e in events
        if e.event_type.value
        in ("move", "examine", "talk", "shout", "phone", "intercom", "share", "use", "read_journal")
    ]
    hotel_events = [
        e
        for e in events
        if e.event_type.value in ("whisper", "show_thing", "lock_door", "corrupt_echo")
    ]
    revelation_events = [e for e in events if e.event_type.value == "revelation"]
    sanity_events = [e for e in events if e.event_type.value == "sanity_change"]

    lines = [
        f"Round {round_number} Summary:",
        f"  Player actions: {len(action_events)}",
        f"  Hotel actions: {len(hotel_events)}",
        f"  Revelations: {len(revelation_events)}",
        f"  Sanity changes: {len(sanity_events)}",
    ]

    if revelation_events:
        lines.append("  Revelations:")
        for e in revelation_events:
            lines.append(f"    {e.character_id}: {e.lore_fact_id} (Tier {e.tier.value})")

    return "\n".join(lines)


def _generate_narrator_notes(state: GameState) -> list[str]:
    """Generate atmosphere/style notes for narrator."""
    notes = []

    # Storm
    if state.storm.current_stage >= 3:
        notes.append("Storm rages - the hotel shudders with each gust")
    elif state.storm.current_stage >= 2:
        notes.append("Wind howls through corridors, rattling windows")
    elif state.storm.current_stage >= 1:
        notes.append("Atmospheric pressure builds, ears pop")

    # Hotel activity
    if state.hotel.activity_points > 7:
        notes.append("The hotel stirs with malevolent purpose")
    elif state.hotel.activity_points > 4:
        notes.append("Something shifts in the periphery of perception")

    # Time
    if state.night >= 3:
        notes.append("The long night deepens - exhaustion weighs on all")

    return notes


def _serialize_projection(projection) -> dict:
    """Serialize a projection to a dict (excluding non-serializable fields)."""
    # Use model_dump if it's a Pydantic model
    if hasattr(projection, "model_dump"):
        data = projection.model_dump()
    else:
        data = projection.__dict__

    # Helper to get name from Room/Zone object or dict
    def get_name(obj):
        if obj is None:
            return None
        if hasattr(obj, "name"):
            return obj.name
        if isinstance(obj, dict):
            return obj.get("name")
        return str(obj)

    # Helper to get names from list of objects or dicts
    def get_names(items):
        names = []
        for item in items or []:
            if hasattr(item, "name"):
                names.append(item.name)
            elif isinstance(item, dict):
                names.append(item.get("name", ""))
            else:
                names.append(str(item))
        return names

    # Remove fields that can't be JSON serialized easily
    # For M1, we'll just return a simplified version
    return {
        "projection_type": data.get("projection_type").value
        if hasattr(data.get("projection_type", ""), "value")
        else str(data.get("projection_type", "")),
        "recipient_id": str(data.get("recipient_id", "")),
        "session_id": str(data.get("session_id")) if data.get("session_id") else None,
        "round_number": data.get("round_number"),
        "current_room": get_name(data.get("current_room")),
        "current_zone": get_name(data.get("current_zone")),
        "visible_props": get_names(data.get("visible_props", [])),
        "visible_characters": get_names(data.get("visible_characters", [])),
        "known_lore_count": len(data.get("known_lore_facts", [])),
        "sanity_level": data.get("sanity_level", "").value
        if hasattr(data.get("sanity_level", ""), "value")
        else str(data.get("sanity_level", "")),
        "stress_level": data.get("stress_level", 0),
        "environmental_cues": data.get("environmental_cues", []),
        "suggested_actions": data.get("suggested_actions", []),
    }
