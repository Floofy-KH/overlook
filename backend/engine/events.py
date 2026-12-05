"""Event log and deterministic replay for the Nightshift game engine.

Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import (
    ActionEvent,
    ClockTickEvent,
    CorruptEchoEvent,
    EventType,
    FalseBeliefFormedEvent,
    GameEvent,
    GameState,
    HotelActionEvent,
    JournalReadEvent,
    JournalWriteEvent,
    KnowledgeGainedEvent,
    LockDoorEvent,
    MoveEvent,
    NightAdvanceEvent,
    PlayerJoinedEvent,
    RevelationEvent,
    RiftEvent,
    RoundStartEvent,
    SanityEvent,
    SessionId,
    SessionStartEvent,
    ShowThingEvent,
    StormAdvanceEvent,
    TierCrossingEvent,
    TrustChangeEvent,
    UseEvent,
    WhisperEvent,
)
from .models.state import (
    CharacterId,
    CharacterSheet,
    ClockState,
    FalseBelief,
    HotelActorState,
    JournalEntry,
    JournalId,
    Location,
    LoreFactId,
    NPCId,
    PlayerId,
    Prop,
    PropId,
    Room,
    RoomId,
    StormTimeline,
    WorldTruth,
    Zone,
    ZoneId,
)


@dataclass(frozen=True, slots=True)
class EventLog:
    """Append-only event log with deterministic ordering."""

    events: tuple[GameEvent, ...] = field(default_factory=tuple)

    def append(self, event: GameEvent) -> EventLog:
        """Return new EventLog with event appended."""
        return EventLog(events=self.events + (event,))

    def get_events(self, since_round: int = 0) -> tuple[GameEvent, ...]:
        """Get all events from a given round number (inclusive)."""
        return tuple(e for e in self.events if e.round_number >= since_round)

    def get_events_by_type(self, event_type: EventType) -> tuple[GameEvent, ...]:
        """Get all events of a specific type."""
        return tuple(e for e in self.events if e.event_type == event_type)

    def get_latest_round(self) -> int:
        """Get the highest round number in the log."""
        if not self.events:
            return 0
        return max(e.round_number for e in self.events)

    def __len__(self) -> int:
        return len(self.events)

    def __iter__(self):
        return iter(self.events)

    def __getitem__(self, index: int) -> GameEvent:
        return self.events[index]


def _apply_session_start(state: GameState, event: SessionStartEvent) -> GameState:
    """Apply session start event."""
    return state.model_copy(
        update={
            "scenario_id": event.scenario_id,
            "player_character_map": event.player_character_map,
            "round_number": 0,
            "is_active": True,
        }
    )


def _apply_round_start(state: GameState, event: RoundStartEvent) -> GameState:
    """Apply round start event."""
    return state.model_copy(update={"round_number": event.round_number})


def _apply_player_joined(state: GameState, event: PlayerJoinedEvent) -> GameState:
    """Apply a player join by adding its player-to-character assignment."""
    return state.model_copy(
        update={
            "player_character_map": {
                **state.player_character_map,
                event.player_id: event.character_id,
            }
        }
    )


def _apply_move(state: GameState, event: GameEvent) -> GameState:
    """Apply move event."""
    if not isinstance(event, MoveEvent):
        return state
    if event.actor_id is None:
        return state
    char = state.characters.get(event.actor_id)
    if not char:
        return state
    # Handle unknown room gracefully
    dest_room = state.rooms.get(event.to_room)
    if not dest_room:
        return state
    new_char = char.model_copy(
        update={
            "location": Location(
                zone_id=dest_room.zone_id,
                room_id=event.to_room,
            )
        }
    )
    return state.model_copy(update={"characters": {**state.characters, event.actor_id: new_char}})


def _apply_sanity_change(state: GameState, event: GameEvent) -> GameState:
    """Apply sanity change event."""
    if not isinstance(event, SanityEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    new_sanity = max(0, min(char.max_sanity, char.sanity + event.delta))
    new_char = char.model_copy(update={"sanity": new_sanity})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_rift_change(state: GameState, event: GameEvent) -> GameState:
    """Apply rift/trust change event."""
    if not isinstance(event, RiftEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    rift_value = max(0, min(100, getattr(event, "current_rift", 50)))
    trust_value = 100 - rift_value  # Trust is inverse of rift
    new_rift = {**char.rift, event.target_id: rift_value}
    new_trust = {**char.trust, event.target_id: trust_value}
    new_char = char.model_copy(update={"rift": new_rift, "trust": new_trust})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_trust_change(state: GameState, event: GameEvent) -> GameState:
    """Apply a trust change without overwriting the corresponding rift value."""
    if not isinstance(event, TrustChangeEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    trust_value = max(0, min(100, getattr(event, "current_trust", 50)))
    new_trust = {**char.trust, event.target_id: trust_value}
    new_char = char.model_copy(update={"trust": new_trust})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_knowledge_gained(state: GameState, event: GameEvent) -> GameState:
    """Apply knowledge gained event."""
    if not isinstance(event, KnowledgeGainedEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    new_known = set(char.knowledge.known_lore_facts)
    new_known.add(event.lore_fact_id)
    new_knowledge = char.knowledge.model_copy(update={"known_lore_facts": new_known})
    new_char = char.model_copy(update={"knowledge": new_knowledge})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_false_belief_formed(state: GameState, event: GameEvent) -> GameState:
    """Apply false belief formed event."""
    if not isinstance(event, FalseBeliefFormedEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    belief = FalseBelief(
        belief_id=f"belief_{len(char.knowledge.false_beliefs)}",
        content=event.belief_content,
        source=event.source,
        formed_round=event.round_number,
        related_lore_fact=getattr(event, "related_lore_fact", None),
    )
    new_beliefs = list(char.knowledge.false_beliefs) + [belief]
    new_knowledge = char.knowledge.model_copy(update={"false_beliefs": new_beliefs})
    new_char = char.model_copy(update={"knowledge": new_knowledge})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_hotel_action(state: GameState, event: GameEvent) -> GameState:
    """Apply hotel action event."""
    if not isinstance(event, HotelActionEvent):
        return state
    new_hotel = state.hotel.model_copy(
        update={
            "activity_points": event.remaining_activity_points,
            "total_activity_spent": state.hotel.total_activity_spent + event.activity_points_spent,
            "last_action_round": event.round_number,
            "action_history": state.hotel.action_history + [event.hotel_action_type],
        }
    )
    return state.model_copy(update={"hotel": new_hotel})


def _apply_storm_advance(state: GameState, event: GameEvent) -> GameState:
    """Apply storm advance event."""
    if not isinstance(event, StormAdvanceEvent):
        return state
    # Storm is a one-way ratchet - only advance forward
    if event.new_stage > state.storm.current_stage:
        new_storm = state.storm.model_copy(
            update={
                "current_stage": event.new_stage,
                "rounds_at_stage": 0,
            }
        )
        return state.model_copy(update={"storm": new_storm})
    return state


def _apply_night_advance(state: GameState, event: GameEvent) -> GameState:
    """Apply night advance event."""
    if not isinstance(event, NightAdvanceEvent):
        return state
    new_hotel = state.hotel.model_copy(update={"activity_points": event.hotel_activity_reset})
    return state.model_copy(
        update={"night": event.new_night, "hotel": new_hotel, "round_number": 0}
    )


def _apply_clock_tick(state: GameState, event: GameEvent) -> GameState:
    """Apply clock tick event."""
    if not isinstance(event, ClockTickEvent):
        return state

    # Special handling for storm clock - updates storm.rounds_at_stage
    if event.clock_name == "storm":
        new_storm = state.storm.model_copy(update={"rounds_at_stage": event.new_value})
        return state.model_copy(update={"storm": new_storm})

    clocks = dict(state.clocks)
    if event.clock_name in clocks:
        clocks[event.clock_name] = clocks[event.clock_name].model_copy(
            update={"value": event.new_value}
        )
    return state.model_copy(update={"clocks": clocks})


def _apply_whisper(state: GameState, event: GameEvent) -> GameState:
    """Apply whisper event - may create false belief or knowledge."""
    if not isinstance(event, WhisperEvent | ShowThingEvent):
        return state
    # Whisper effects are handled via sanity/knowledge events
    return state


def _apply_lock_door(state: GameState, event: GameEvent) -> GameState:
    """Apply lock door event."""
    if not isinstance(event, LockDoorEvent):
        return state
    room = state.rooms.get(event.room_id)
    if not room:
        return state
    new_room = room.model_copy(update={"is_locked": event.locked})
    return state.model_copy(update={"rooms": {**state.rooms, event.room_id: new_room}})


def _apply_corrupt_echo(state: GameState, event: GameEvent) -> GameState:
    """Apply corrupt echo event."""
    if not isinstance(event, CorruptEchoEvent):
        return state
    new_hotel = state.hotel.model_copy(
        update={
            "corrupted_echoes": {
                **state.hotel.corrupted_echoes,
                event.npc_id: event.new_mode.value,
            }
        }
    )
    return state.model_copy(update={"hotel": new_hotel})


def _apply_journal_write(state: GameState, event: GameEvent) -> GameState:
    """Apply journal write event."""
    if not isinstance(event, JournalWriteEvent):
        return state
    entry_id = JournalId(event.entry_id)
    entry = JournalEntry(
        entry_id=entry_id,
        author_id=event.author_id,
        content=event.content,
        round_written=event.round_number,
        location=event.location,
        is_private=event.is_private,
    )
    author = state.characters.get(event.author_id)
    if not author:
        return state
    new_author = author.model_copy(
        update={"journal_entries": list(author.journal_entries) + [entry]}
    )
    return state.model_copy(
        update={
            "characters": {**state.characters, event.author_id: new_author},
            "all_journal_entries": {
                **state.all_journal_entries,
                entry_id: entry,
            },
        }
    )


def _apply_journal_read(state: GameState, event: GameEvent) -> GameState:
    """Apply journal read event."""
    if not isinstance(event, JournalReadEvent):
        return state
    reader = state.characters.get(event.reader_id)
    if not reader:
        return state
    entry_id = JournalId(event.entry_id)
    entry = state.all_journal_entries.get(entry_id)
    if not entry:
        return state
    new_discovered = set(entry.discovered_by)
    new_discovered.add(event.reader_id)
    new_entry = entry.model_copy(update={"discovered_by": new_discovered})
    new_known = set(reader.knowledge.known_lore_facts)
    for fact_id in event.knowledge_gained:
        new_known.add(fact_id)
    new_beliefs = list(reader.knowledge.false_beliefs)
    for belief in event.false_beliefs_gained:
        new_beliefs.append(
            FalseBelief(
                belief_id=f"belief_{len(new_beliefs)}",
                content=belief,
                source="journal",
                formed_round=event.round_number,
            )
        )
    new_knowledge = reader.knowledge.model_copy(
        update={"known_lore_facts": new_known, "false_beliefs": new_beliefs}
    )
    new_reader = reader.model_copy(update={"knowledge": new_knowledge})
    return state.model_copy(
        update={
            "characters": {**state.characters, event.reader_id: new_reader},
            "all_journal_entries": {
                **state.all_journal_entries,
                entry_id: new_entry,
            },
        }
    )


def _apply_revelation(state: GameState, event: GameEvent) -> GameState:
    """Apply revelation event."""
    if not isinstance(event, RevelationEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    new_known = set(char.knowledge.known_lore_facts)
    new_known.add(event.lore_fact_id)
    revealed_tiers = dict(char.knowledge.revealed_tiers)
    revealed_tiers[event.tier.value] = True
    new_knowledge = char.knowledge.model_copy(
        update={"known_lore_facts": new_known, "revealed_tiers": revealed_tiers}
    )
    new_char = char.model_copy(update={"knowledge": new_knowledge})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_tier_crossing(state: GameState, event: GameEvent) -> GameState:
    """Apply tier crossing event."""
    if not isinstance(event, TierCrossingEvent):
        return state
    char = state.characters.get(event.character_id)
    if not char:
        return state
    revealed_tiers = dict(char.knowledge.revealed_tiers)
    revealed_tiers[event.to_tier.value] = True
    new_knowledge = char.knowledge.model_copy(update={"revealed_tiers": revealed_tiers})
    new_char = char.model_copy(update={"knowledge": new_knowledge})
    return state.model_copy(
        update={"characters": {**state.characters, event.character_id: new_char}}
    )


def _apply_prop_move(state: GameState, event: GameEvent) -> GameState:
    """Apply prop movement (pickup/drop)."""
    if not isinstance(event, ActionEvent) or event.target_id is None or event.actor_id is None:
        return state
    if not isinstance(event, UseEvent):
        return state
    prop = state.props.get(event.target_id)
    if not prop:
        return state
    new_prop = prop.model_copy(update={"carrier_id": event.actor_id, "room_id": None})
    return state.model_copy(update={"props": {**state.props, event.target_id: new_prop}})


# Event type -> handler mapping
_EVENT_HANDLERS = {
    EventType.SESSION_START: _apply_session_start,
    EventType.PLAYER_JOINED: _apply_player_joined,
    EventType.ROUND_START: _apply_round_start,
    EventType.MOVE: _apply_move,
    EventType.SANITY_CHANGE: _apply_sanity_change,
    EventType.RIFT_CHANGE: _apply_rift_change,
    EventType.TRUST_CHANGE: _apply_trust_change,
    EventType.KNOWLEDGE_GAINED: _apply_knowledge_gained,
    EventType.FALSE_BELIEF_FORMED: _apply_false_belief_formed,
    EventType.HOTEL_ACTION: _apply_hotel_action,
    EventType.WHISPER: _apply_whisper,
    EventType.SHOW_THING: _apply_whisper,  # Similar handling
    EventType.LOCK_DOOR: _apply_lock_door,
    EventType.CORRUPT_ECHO: _apply_corrupt_echo,
    EventType.STORM_ADVANCE: _apply_storm_advance,
    EventType.NIGHT_ADVANCE: _apply_night_advance,
    EventType.CLOCK_TICK: _apply_clock_tick,
    EventType.JOURNAL_WRITE: _apply_journal_write,
    EventType.JOURNAL_READ: _apply_journal_read,
    EventType.REVELATION: _apply_revelation,
    EventType.TIER_CROSSING: _apply_tier_crossing,
}


def fold_events(events: tuple[GameEvent, ...], initial_state: GameState | None = None) -> GameState:
    """
    Deterministically reconstruct GameState from event log.

    This is the core replay function - given the same events in the same order,
    it must always produce byte-identical state.
    """
    state = initial_state
    if state is None:
        # Find session start event to get scenario_id
        session_start = next((e for e in events if e.event_type == EventType.SESSION_START), None)
        if isinstance(session_start, SessionStartEvent):
            state = GameState(
                session_id=session_start.session_id,
                scenario_id=session_start.scenario_id,
                world_truth=WorldTruth(
                    entity_nature="",
                    entity_goal="",
                    lake_role="",
                ),
            )
            # Apply session start to set player_character_map
            state = _apply_session_start(state, session_start)
        else:
            # Minimal empty state
            state = GameState(
                session_id=SessionId(""),
                scenario_id="",
                world_truth=WorldTruth(
                    entity_nature="",
                    entity_goal="",
                    lake_role="",
                ),
            )

    for event in events:
        handler = _EVENT_HANDLERS.get(event.event_type)
        if event.event_type == EventType.SESSION_START and isinstance(event, SessionStartEvent):
            state = _apply_session_start(state, event)
        elif handler:
            state = handler(state, event)
        # Always append event to log for persistence/replay
        state = state.model_copy(update={"event_log": list(state.event_log) + [event]})

    return state


def replay_from_log(events: tuple[GameEvent, ...]) -> GameState:
    """
    Full replay equality test entry point.

    Reconstructs state from scratch using only the event log.
    Used for testing replay determinism: same events -> identical state.
    """
    return fold_events(events)


def create_initial_state(
    session_id: SessionId,
    scenario_id: str,
    world_truth: WorldTruth,
    zones: dict[ZoneId, Zone],
    rooms: dict[RoomId, Room],
    props: dict[PropId, Prop],
    characters: dict[CharacterId, CharacterSheet],
    player_character_map: dict[PlayerId, CharacterId],
    npcs: dict[NPCId, CharacterSheet],
    storm: StormTimeline,
    clocks: dict[str, ClockState],
    lore_facts: dict[LoreFactId, Any],
    revelation_dag: Any,
) -> tuple[GameState, EventLog]:
    """
    Create initial game state with SessionStartEvent.

    Returns (state, event_log) where event_log contains the SessionStartEvent.
    """
    session_start = SessionStartEvent(
        session_id=session_id,
        scenario_id=scenario_id,
        player_character_map=player_character_map,
        round_number=0,
    )

    state = GameState(
        session_id=session_id,
        scenario_id=scenario_id,
        round_number=0,
        night=1,
        world_truth=world_truth,
        zones=zones,
        rooms=rooms,
        props=props,
        characters=characters,
        player_character_map=player_character_map,
        npcs=npcs,
        hotel=HotelActorState(),
        storm=storm,
        clocks=clocks,
        lore_facts=lore_facts,
        revelation_dag=revelation_dag,
        is_active=True,
    )

    event_log = EventLog(events=(session_start,))
    state = fold_events(event_log.events, state)

    return state, event_log
