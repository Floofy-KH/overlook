"""Narration for the Nightshift gateway.

Builds NarrationPayload from events and projections.
For M1, generates structured payload with event summaries and projections.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from ..engine.models import (
    ActionEvent,
    CharacterId,
    CharacterSheet,
    CommunicationEvent,
    CorruptEchoEvent,
    ExamineEvent,
    FalseBeliefFormedEvent,
    GameEvent,
    GameState,
    IntercomEvent,
    KnowledgeGainedEvent,
    KnowledgeSharedEvent,
    LockDoorEvent,
    MoveEvent,
    NightAdvanceEvent,
    PhoneEvent,
    ProjectionContext,
    ProjectionType,
    ReadJournalEvent,
    RevelationEvent,
    RiftEvent,
    RoundEndEvent,
    RoundStartEvent,
    SanityEvent,
    ShareEvent,
    ShoutEvent,
    ShowThingEvent,
    StormAdvanceEvent,
    TalkEvent,
    UseEvent,
    WhisperEvent,
)
from ..engine.models.ids import SessionId
from ..engine.models.projections import (
    build_player_projection,
)


@dataclass(frozen=True, slots=True)
class NPCDialogue:
    """Structured dialogue proposed by an NPC Voices agent."""

    npc_id: str
    npc_name: str
    text: str
    belief_mode: str


@dataclass(frozen=True, slots=True)
class CharacterNarration:
    """Narration for a specific character."""

    character_id: CharacterId
    prose_summary: str  # Human-readable summary of what happened to them
    event_summaries: list[str]  # Structured event summaries
    projection: dict  # The character's projection (serialized)
    npc_dialogues: list[NPCDialogue] = field(default_factory=list)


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
        if (
            isinstance(event, CommunicationEvent)
            and event.channel == "phone"
            and not event.delivered
        ):
            continue
        if isinstance(event, PhoneEvent) and not _phone_event_delivered(event):
            if event.actor_id == character_id:
                witnessed.append(event)
            continue
        if isinstance(event, ActionEvent) and not event.success:
            if event.actor_id == character_id:
                witnessed.append(event)
            continue
        witness_ids = getattr(event, "witness_ids", [])
        actor_id = getattr(event, "actor_id", None)

        # Explicit delivery/participant fields supplement event witness metadata.
        recipients = set(witness_ids)
        recipients.update(getattr(event, "heard_by", []))
        recipients.update(getattr(event, "to_ids", []))
        recipients.update(
            getattr(event, field, None)
            for field in ("target_id", "character_id", "reader_id", "from_id", "to_id")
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

    # Keep private payloads out of summaries shown to uninvolved characters.
    if isinstance(event, TalkEvent) and character_id not in {
        event.actor_id,
        event.target_id,
    }:
        return "A private conversation occurred."
    if isinstance(event, PhoneEvent | ShareEvent) and character_id not in {
        event.actor_id,
        event.target_id,
    }:
        return "A private interaction occurred."
    if isinstance(event, WhisperEvent | ShowThingEvent) and character_id != event.target_id:
        return "A private event occurred."
    if isinstance(event, KnowledgeSharedEvent) and character_id not in {
        event.from_id,
        event.to_id,
    }:
        return "A private interaction occurred."
    if isinstance(event, KnowledgeGainedEvent) and character_id != event.character_id:
        return "A private event occurred."

    if isinstance(event, ActionEvent) and not event.success:
        action = {
            "failed_attempt": "do that",
            "move": "move",
            "examine": "examine",
            "read_journal": "read",
            "talk": "talk",
            "shout": "shout",
            "phone": "call",
            "intercom": "use the intercom",
            "share": "share what you know",
            "use": "use that",
        }.get(event.action_type, "do that")
        reason = _failure_reason_for_player(event.failure_code)
        if character_id != event.actor_id:
            return f"Someone tried to {action}, but {reason}"
        return f"You tried to {action}, but {reason}"
    if isinstance(event, MoveEvent):
        return (
            f"{_get_actor_name(event, character_id)} moved from "
            f"{event.from_room} to {event.to_room}"
        )
    if isinstance(event, ExamineEvent):
        summary = f"{_get_actor_name(event, character_id)} examined {event.target_id}"
        if event.revelations:
            summary += f" and found {len(event.revelations)} clues"
        return summary
    if isinstance(event, TalkEvent):
        summary = (
            f"You talked to {event.target_id}"
            if character_id == event.actor_id
            else "Someone talked to you"
        )
        return summary + (f" about {event.topic}" if event.topic else "")
    if isinstance(event, ShoutEvent):
        if character_id == event.actor_id:
            return f'You shouted: "{event.message}"'
        return f'You heard a shout: "{event.message}"'
    if isinstance(event, PhoneEvent):
        if not _phone_event_delivered(event) and character_id != event.actor_id:
            return "A private interaction occurred."
        summary = (
            f"You called {event.target_id}"
            if character_id == event.actor_id
            else "You received a phone call"
        )
        if event.failure_reason == "no_phone":
            return summary + " [NO PHONE HERE]"
        if event.failure_reason == "target_no_phone":
            return summary + " [NO PHONE AT DESTINATION]"
        return summary + (" [LINE CUT]" if event.line_cut else "")
    if isinstance(event, IntercomEvent):
        if character_id == event.actor_id:
            return f'You announced on the intercom ({event.zone_id}): "{event.message}"'
        return f'You heard an intercom announcement: "{event.message}"'
    if isinstance(event, ShareEvent):
        if character_id == event.actor_id:
            return f"You shared knowledge with {event.target_id}"
        return "Someone shared knowledge with you"
    if isinstance(event, UseEvent):
        return f"{_get_actor_name(event, character_id)} used {event.target_id}: {event.effect}"
    if isinstance(event, ReadJournalEvent):
        return f"{_get_actor_name(event, character_id)} read journal entry {event.journal_entry_id}"
    if isinstance(event, WhisperEvent):
        truth = "TRUE" if event.is_true else "FALSE"
        return f'A whisper reached {event.target_id}: "{event.content}" [{truth}]'
    if isinstance(event, ShowThingEvent):
        reality = "REAL" if event.is_real else "HALLUCINATION"
        return f"{event.target_id} saw a vision: {event.description} [{reality}]"
    if isinstance(event, LockDoorEvent):
        status = "locked" if event.locked else "unlocked"
        return f"The door to {event.room_id} was {status}"
    if isinstance(event, CorruptEchoEvent):
        return f"NPC {event.npc_id}'s behavior shifted: {event.old_mode} -> {event.new_mode}"
    if isinstance(event, RevelationEvent):
        return f"{event.character_id} learned: {event.lore_fact_id} (Tier {event.tier.value})"
    if isinstance(event, SanityEvent):
        return f"{event.character_id} sanity changed by {event.delta} ({event.cause})"
    if isinstance(event, RiftEvent):
        return f"Trust between {event.character_id} and {event.target_id} changed by {event.delta}"
    if isinstance(event, StormAdvanceEvent):
        effects = ", ".join(event.effects)
        return f"Storm advanced to stage {event.new_stage}: {effects}"
    if isinstance(event, NightAdvanceEvent):
        return (
            f"Night {event.new_night} began. Hotel activity reset to {event.hotel_activity_reset}"
        )
    if isinstance(event, RoundStartEvent):
        return f"Round {event.round_number} began"
    if isinstance(event, RoundEndEvent):
        return f"Round {event.round_number} ended ({event.actions_processed} actions)"
    if isinstance(event, KnowledgeGainedEvent):
        return f"{event.character_id} gained knowledge: {event.lore_fact_id} (via {event.source})"
    if isinstance(event, FalseBeliefFormedEvent):
        return f"{event.character_id} formed false belief: {event.belief_content}"
    return f"A {event_type.replace('_', ' ')} event occurred."


def _phone_event_delivered(event: PhoneEvent) -> bool:
    """Failed calls are visible to their sender, never as received by the target."""
    return event.failure_reason is None and not event.line_cut


def _failure_reason_for_player(failure_codes: str | None) -> str:
    """Translate engine precondition identifiers into concise player-facing feedback."""
    codes = set((failure_codes or "").split(","))
    if "keeper_unavailable" in codes:
        return "the Keeper couldn't make out a clear action"
    if "phone" in codes or "call" in codes:
        return "the call cannot connect from here"
    if "room_locked" in codes:
        return "the way is locked"
    if codes & {"not_reachable", "not_adjacent"}:
        return "you cannot reach that place from here"
    if codes & {"hazard_blocks_movement", "hazard_blocks_entry"}:
        return "a hazard blocks the way"
    if "too_dark" in codes:
        return "it is too dark to do that without a light"
    if "not_same_room" in codes:
        return "they are not close enough to hear you"
    if "target_not_found" in codes:
        return "the person you called isn't available"
    if "no_intercom" in codes:
        return "there is no intercom here"
    if "intercom_down" in codes:
        return "the intercom is not working"
    if codes & {"no_phone", "target_no_phone", "phone_lines_down"}:
        return "the call cannot connect from here"
    if codes & {"no_uses_remaining", "flashlight_dead", "generator_not_fueled"}:
        return "it is not working"
    if codes & {"prop_not_accessible", "room_not_accessible", "journal_not_accessible"}:
        return "it is not within reach"
    if "target_unconscious" in codes:
        return "they cannot respond right now"
    if codes & {"incapacitated", "restrained"}:
        return "you cannot do that in your current condition"
    if "muted" in codes:
        return "you cannot speak right now"
    if "already_in_room" in codes:
        return "you are already there"
    return "it cannot be done right now"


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
        room = state.get_room(character.location.room_id)
        room_name = room.name if room else "unknown room"
        return f"{character.name} spends a quiet moment in the {room_name}."

    # For M1, just concatenate event summaries
    summaries = []
    for event in events:
        if event.event_type.value in (
            "action",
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
        in (
            "action",
            "move",
            "examine",
            "talk",
            "shout",
            "phone",
            "intercom",
            "share",
            "use",
            "read_journal",
        )
    ]
    hotel_events = [
        e
        for e in events
        if e.event_type.value in ("whisper", "show_thing", "lock_door", "corrupt_echo")
    ]
    revelation_events = [e for e in events if isinstance(e, RevelationEvent)]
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
