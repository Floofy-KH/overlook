"""Event system for the Nightshift game engine.

All state changes are represented as events in an append-only log.
State = fold(events). Replay must be deterministic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from .ids import (
    CharacterId,
    EventId,
    JournalId,
    LoreFactId,
    NPCId,
    PlayerId,
    PropId,
    RoomId,
    SessionId,
    TraceId,
    ZoneId,
    new_event_id,
    new_trace_id,
)
from .lore import LoreTier
from .npc import BeliefMode


class EventType(StrEnum):
    """Types of events that can occur in the game."""

    # Player actions
    ACTION = "action"
    MOVE = "move"
    EXAMINE = "examine"
    TALK = "talk"
    SHOUT = "shout"
    PHONE = "phone"
    INTERCOM = "intercom"
    USE = "use"
    SHARE = "share"
    READ_JOURNAL = "read_journal"

    # Revelation system
    REVELATION = "revelation"
    TIER_CROSSING = "tier_crossing"

    # Sanity & Rift
    SANITY_CHANGE = "sanity_change"
    RIFT_CHANGE = "rift_change"
    TRUST_CHANGE = "trust_change"

    # Hotel actor
    HOTEL_ACTION = "hotel_action"
    WHISPER = "whisper"
    SHOW_THING = "show_thing"
    LOCK_DOOR = "lock_door"
    CORRUPT_ECHO = "corrupt_echo"

    # Clocks & timeline
    CLOCK_TICK = "clock_tick"
    STORM_ADVANCE = "storm_advance"
    NIGHT_ADVANCE = "night_advance"
    HOTEL_ACTIVITY_CHANGE = "hotel_activity_change"

    # Communication
    COMMUNICATION = "communication"
    JOURNAL_WRITE = "journal_write"
    JOURNAL_READ = "journal_read"
    JOURNAL_DISCOVERED = "journal_discovered"

    # Knowledge
    KNOWLEDGE_GAINED = "knowledge_gained"
    FALSE_BELIEF_FORMED = "false_belief_formed"
    KNOWLEDGE_SHARED = "knowledge_shared"

    # Meta
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    PLAYER_JOINED = "player_joined"
    PLAYER_LEFT = "player_left"
    ROUND_START = "round_start"
    ROUND_END = "round_end"


class BaseEvent(BaseModel):
    """Base class for all events."""

    event_id: EventId = Field(default_factory=new_event_id)
    event_type: Any
    session_id: SessionId
    trace_id: TraceId = Field(default_factory=new_trace_id)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    round_number: int = 0
    actor_id: CharacterId | None = None  # Character who performed the action
    witness_ids: list[CharacterId] = Field(default_factory=list)  # Characters who perceived this

    model_config = {"frozen": True}


# =============================================================================
# Action Events
# =============================================================================


class ActionEvent(BaseEvent):
    """Base class for player action events."""

    event_type: Any = EventType.ACTION
    action_type: Any
    target_id: Any = None  # Room, Prop, Character, etc.
    elaboration: str = ""  # Free-text elaboration from player
    success: bool = True
    error_message: str | None = None
    failure_code: str | None = None


class MoveEvent(ActionEvent):
    """Character moves between rooms."""

    event_type: Literal[EventType.MOVE] = EventType.MOVE
    action_type: Literal["move"] = "move"
    from_room: RoomId
    to_room: RoomId
    via_zone: ZoneId | None = None


class ExamineEvent(ActionEvent):
    """Character examines a prop or room."""

    event_type: Literal[EventType.EXAMINE] = EventType.EXAMINE
    action_type: Literal["examine"] = "examine"
    target_id: PropId | RoomId = Field(...)
    revelations: list[LoreFactId] = Field(default_factory=list)  # Lore facts revealed


class TalkEvent(ActionEvent):
    """Character talks to another character in the same room."""

    event_type: Literal[EventType.TALK] = EventType.TALK
    action_type: Literal["talk"] = "talk"
    target_id: CharacterId = Field(...)  # Target character
    topic: str = ""
    knowledge_shared: list[LoreFactId] = Field(default_factory=list)


class ShoutEvent(ActionEvent):
    """Character shouts to adjacent rooms."""

    event_type: Literal[EventType.SHOUT] = EventType.SHOUT
    action_type: Literal["shout"] = "shout"
    message: str
    heard_by: list[CharacterId] = Field(default_factory=list)


class PhoneEvent(ActionEvent):
    """Character uses phone/intercom system."""

    event_type: Literal[EventType.PHONE] = EventType.PHONE
    action_type: Literal["phone"] = "phone"
    target_id: CharacterId = Field(...)
    message: str
    line_cut: bool = False  # Hotel may cut the line
    failure_reason: str | None = None


class IntercomEvent(ActionEvent):
    """Character uses intercom system."""

    event_type: Literal[EventType.INTERCOM] = EventType.INTERCOM
    action_type: Literal["intercom"] = "intercom"
    zone_id: ZoneId
    message: str
    heard_by: list[CharacterId] = Field(default_factory=list)
    system_degraded: bool = False


class UseEvent(ActionEvent):
    """Character uses a prop."""

    event_type: Literal[EventType.USE] = EventType.USE
    action_type: Literal["use"] = "use"
    target_id: PropId = Field(...)
    effect: str = ""


class ShareEvent(ActionEvent):
    """Character shares knowledge with another character."""

    event_type: Literal[EventType.SHARE] = EventType.SHARE
    action_type: Literal["share"] = "share"
    target_id: CharacterId = Field(...)
    lore_fact_ids: list[LoreFactId] = Field(default_factory=list)
    believed_by_target: bool = True  # Target may disbelieve


class ReadJournalEvent(ActionEvent):
    """Character reads a journal entry."""

    event_type: Literal[EventType.READ_JOURNAL] = EventType.READ_JOURNAL
    action_type: Literal["read_journal"] = "read_journal"
    journal_entry_id: JournalId
    author_id: CharacterId
    knowledge_gained: list[LoreFactId] = Field(default_factory=list)
    false_beliefs_gained: list[str] = Field(default_factory=list)


# =============================================================================
# Revelation Events
# =============================================================================


class RevelationEvent(BaseEvent):
    """A lore fact is revealed to a character."""

    event_type: Literal[EventType.REVELATION] = EventType.REVELATION
    character_id: CharacterId
    lore_fact_id: LoreFactId
    tier: LoreTier
    trigger: str  # What caused this revelation (action, location, time, etc.)
    sanity_cost: int = 0
    rift_cost: int = 0


class TierCrossingEvent(BaseEvent):
    """Character crosses a revelation tier threshold."""

    event_type: Literal[EventType.TIER_CROSSING] = EventType.TIER_CROSSING
    character_id: CharacterId
    from_tier: LoreTier
    to_tier: LoreTier
    crossing_cost_paid: bool = True


# =============================================================================
# Sanity & Rift Events
# =============================================================================


class SanityEvent(BaseEvent):
    """Character's sanity changes."""

    event_type: Literal[EventType.SANITY_CHANGE] = EventType.SANITY_CHANGE
    character_id: CharacterId
    delta: int  # Negative = loss, positive = recovery (rare)
    current_sanity: int
    cause: str
    triggered_revelation: LoreFactId | None = None


class RiftEvent(BaseEvent):
    """Rift/trust between characters changes."""

    event_type: Literal[EventType.RIFT_CHANGE] = EventType.RIFT_CHANGE
    character_id: CharacterId  # Character whose trust changed
    target_id: CharacterId = Field(...)
    delta: int  # Negative = trust lost (rift increased)
    current_rift: int
    cause: str


class TrustChangeEvent(BaseEvent):
    """Explicit trust change (alias for RiftEvent for clarity)."""

    event_type: Literal[EventType.TRUST_CHANGE] = EventType.TRUST_CHANGE
    character_id: CharacterId
    target_id: CharacterId = Field(...)
    delta: int
    current_trust: int
    cause: str


# =============================================================================
# Hotel Actor Events
# =============================================================================


class HotelActionEvent(BaseEvent):
    """Base class for hotel actor actions."""

    event_type: Any = EventType.HOTEL_ACTION
    actor_id: CharacterId | None = None  # Hotel has no character ID
    hotel_action_type: Any
    activity_points_spent: int
    remaining_activity_points: int


class WhisperEvent(HotelActionEvent):
    """Hotel whispers to a character through pipes/walls."""

    event_type: Literal[EventType.WHISPER] = EventType.WHISPER
    hotel_action_type: Literal["whisper"] = "whisper"
    target_id: CharacterId = Field(...)
    content: str
    is_true: bool  # Whether the whisper contains truth or deception
    related_lore_fact: LoreFactId | None = None


class ShowThingEvent(HotelActionEvent):
    """Hotel shows something to a character (vision, hallucination)."""

    event_type: Literal[EventType.SHOW_THING] = EventType.SHOW_THING
    hotel_action_type: Literal["show_thing"] = "show_thing"
    target_id: CharacterId = Field(...)
    description: str
    is_real: bool  # Whether it's a real phenomenon or pure hallucination
    sanity_impact: int = 0


class LockDoorEvent(HotelActionEvent):
    """Hotel locks/unlocks a door."""

    event_type: Literal[EventType.LOCK_DOOR] = EventType.LOCK_DOOR
    hotel_action_type: Literal["lock_door"] = "lock_door"
    room_id: RoomId
    locked: bool
    door_description: str = ""


class CorruptEchoEvent(HotelActionEvent):
    """Hotel corrupts an NPC echo (changes belief mode)."""

    event_type: Literal[EventType.CORRUPT_ECHO] = EventType.CORRUPT_ECHO
    hotel_action_type: Literal["corrupt_echo"] = "corrupt_echo"
    npc_id: NPCId
    old_mode: BeliefMode
    new_mode: BeliefMode
    trigger: str


# =============================================================================
# Clock & Timeline Events
# =============================================================================


class ClockTickEvent(BaseEvent):
    """Generic clock tick."""

    event_type: Literal[EventType.CLOCK_TICK] = EventType.CLOCK_TICK
    clock_name: str
    old_value: int
    new_value: int


class StormAdvanceEvent(BaseEvent):
    """Storm timeline advances."""

    event_type: Literal[EventType.STORM_ADVANCE] = EventType.STORM_ADVANCE
    old_stage: int
    new_stage: int
    effects: list[str] = Field(default_factory=list)  # e.g., "phone_lines_cut", "road_blocked"


class NightAdvanceEvent(BaseEvent):
    """Night counter advances."""

    event_type: Literal[EventType.NIGHT_ADVANCE] = EventType.NIGHT_ADVANCE
    old_night: int
    new_night: int
    hotel_activity_reset: int  # New activity point pool


class HotelActivityChangeEvent(BaseEvent):
    """Hotel activity level changes."""

    event_type: Literal[EventType.HOTEL_ACTIVITY_CHANGE] = EventType.HOTEL_ACTIVITY_CHANGE
    zone_id: ZoneId
    old_level: int
    new_level: int
    cause: str


# =============================================================================
# Communication Events
# =============================================================================


class CommunicationEvent(BaseEvent):
    """Generic communication event."""

    event_type: Literal[EventType.COMMUNICATION] = EventType.COMMUNICATION
    from_id: CharacterId
    to_ids: list[CharacterId]
    channel: str  # "talk", "shout", "phone", "intercom", "journal"
    content: str
    delivered: bool = True
    degraded: bool = False


class JournalWriteEvent(BaseEvent):
    """Character writes a journal entry."""

    event_type: Literal[EventType.JOURNAL_WRITE] = EventType.JOURNAL_WRITE
    author_id: CharacterId
    entry_id: JournalId
    content: str
    location: RoomId
    is_private: bool = True


class JournalReadEvent(BaseEvent):
    """Character reads a journal entry."""

    event_type: Literal[EventType.JOURNAL_READ] = EventType.JOURNAL_READ
    reader_id: CharacterId
    entry_id: JournalId
    author_id: CharacterId
    knowledge_gained: list[LoreFactId] = Field(default_factory=list)
    false_beliefs_gained: list[str] = Field(default_factory=list)


class JournalDiscoveredEvent(BaseEvent):
    """Character discovers a physical journal."""

    event_type: Literal[EventType.JOURNAL_DISCOVERED] = EventType.JOURNAL_DISCOVERED
    discoverer_id: CharacterId
    entry_id: JournalId
    author_id: CharacterId
    location: RoomId


# =============================================================================
# Knowledge Events
# =============================================================================


class KnowledgeGainedEvent(BaseEvent):
    """Character gains knowledge of a lore fact."""

    event_type: Literal[EventType.KNOWLEDGE_GAINED] = EventType.KNOWLEDGE_GAINED
    character_id: CharacterId
    lore_fact_id: LoreFactId
    source: str  # "examine", "talk", "whisper", "journal", "revelation"
    tier: LoreTier


class FalseBeliefFormedEvent(BaseEvent):
    """Character forms a false belief."""

    event_type: Literal[EventType.FALSE_BELIEF_FORMED] = EventType.FALSE_BELIEF_FORMED
    character_id: CharacterId
    belief_content: str
    source: str  # "whisper", "hallucination", "corrupted_echo", "misread_journal"
    related_lore_fact: LoreFactId | None = None


class KnowledgeSharedEvent(BaseEvent):
    """Knowledge shared between characters."""

    event_type: Literal[EventType.KNOWLEDGE_SHARED] = EventType.KNOWLEDGE_SHARED
    from_id: CharacterId
    to_id: CharacterId
    lore_fact_ids: list[LoreFactId]
    believed: bool


# =============================================================================
# Meta Events
# =============================================================================


class SessionStartEvent(BaseEvent):
    """Game session starts."""

    event_type: Literal[EventType.SESSION_START] = EventType.SESSION_START
    scenario_id: str
    player_character_map: dict[PlayerId, CharacterId] = Field(default_factory=dict)


class SessionEndEvent(BaseEvent):
    """Game session ends."""

    event_type: Literal[EventType.SESSION_END] = EventType.SESSION_END
    outcome: str  # "victory", "defeat", "abandoned", "in_progress"
    final_state_summary: str = ""


class PlayerJoinedEvent(BaseEvent):
    """Player joins session."""

    event_type: Literal[EventType.PLAYER_JOINED] = EventType.PLAYER_JOINED
    player_id: PlayerId
    character_id: CharacterId


class PlayerLeftEvent(BaseEvent):
    """Player leaves session."""

    event_type: Literal[EventType.PLAYER_LEFT] = EventType.PLAYER_LEFT
    player_id: PlayerId
    character_id: CharacterId


class RoundStartEvent(BaseEvent):
    """Round begins."""

    event_type: Literal[EventType.ROUND_START] = EventType.ROUND_START
    round_number: int = Field(...)


class RoundEndEvent(BaseEvent):
    """Round ends."""

    event_type: Literal[EventType.ROUND_END] = EventType.ROUND_END
    round_number: int = Field(...)
    actions_processed: int


# =============================================================================
# Union type for all events
# =============================================================================

GameEvent = (
    ActionEvent
    | MoveEvent
    | ExamineEvent
    | TalkEvent
    | ShoutEvent
    | PhoneEvent
    | IntercomEvent
    | UseEvent
    | ShareEvent
    | ReadJournalEvent
    | RevelationEvent
    | TierCrossingEvent
    | SanityEvent
    | RiftEvent
    | TrustChangeEvent
    | HotelActionEvent
    | WhisperEvent
    | ShowThingEvent
    | LockDoorEvent
    | CorruptEchoEvent
    | ClockTickEvent
    | StormAdvanceEvent
    | NightAdvanceEvent
    | HotelActivityChangeEvent
    | CommunicationEvent
    | JournalWriteEvent
    | JournalReadEvent
    | JournalDiscoveredEvent
    | KnowledgeGainedEvent
    | FalseBeliefFormedEvent
    | KnowledgeSharedEvent
    | SessionStartEvent
    | SessionEndEvent
    | PlayerJoinedEvent
    | PlayerLeftEvent
    | RoundStartEvent
    | RoundEndEvent
)


def create_event(event_type: EventType, **kwargs) -> GameEvent:
    """Factory function to create events by type."""
    event_classes = {
        EventType.ACTION: ActionEvent,
        EventType.MOVE: MoveEvent,
        EventType.EXAMINE: ExamineEvent,
        EventType.TALK: TalkEvent,
        EventType.SHOUT: ShoutEvent,
        EventType.PHONE: PhoneEvent,
        EventType.INTERCOM: IntercomEvent,
        EventType.USE: UseEvent,
        EventType.SHARE: ShareEvent,
        EventType.READ_JOURNAL: ReadJournalEvent,
        EventType.REVELATION: RevelationEvent,
        EventType.TIER_CROSSING: TierCrossingEvent,
        EventType.SANITY_CHANGE: SanityEvent,
        EventType.RIFT_CHANGE: RiftEvent,
        EventType.TRUST_CHANGE: TrustChangeEvent,
        EventType.HOTEL_ACTION: HotelActionEvent,
        EventType.WHISPER: WhisperEvent,
        EventType.SHOW_THING: ShowThingEvent,
        EventType.LOCK_DOOR: LockDoorEvent,
        EventType.CORRUPT_ECHO: CorruptEchoEvent,
        EventType.CLOCK_TICK: ClockTickEvent,
        EventType.STORM_ADVANCE: StormAdvanceEvent,
        EventType.NIGHT_ADVANCE: NightAdvanceEvent,
        EventType.HOTEL_ACTIVITY_CHANGE: HotelActivityChangeEvent,
        EventType.COMMUNICATION: CommunicationEvent,
        EventType.JOURNAL_WRITE: JournalWriteEvent,
        EventType.JOURNAL_READ: JournalReadEvent,
        EventType.JOURNAL_DISCOVERED: JournalDiscoveredEvent,
        EventType.KNOWLEDGE_GAINED: KnowledgeGainedEvent,
        EventType.FALSE_BELIEF_FORMED: FalseBeliefFormedEvent,
        EventType.KNOWLEDGE_SHARED: KnowledgeSharedEvent,
        EventType.SESSION_START: SessionStartEvent,
        EventType.SESSION_END: SessionEndEvent,
        EventType.PLAYER_JOINED: PlayerJoinedEvent,
        EventType.PLAYER_LEFT: PlayerLeftEvent,
        EventType.ROUND_START: RoundStartEvent,
        EventType.ROUND_END: RoundEndEvent,
    }
    cls = event_classes.get(event_type)
    if cls is None:
        raise ValueError(f"Unknown event type: {event_type}")
    return cls(**kwargs)
