"""Game state models for the Nightshift engine.

Pure domain models - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Annotated, Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

from .ids import (
    CharacterId,
    JournalId,
    LoreFactId,
    NPCId,
    PlayerId,
    PropId,
    RoomId,
    SessionId,
    ZoneId,
    new_character_id,
    new_journal_id,
    new_session_id,
)
from .lore import LoreFact, RevelationDAG
from .ids import LoreTier


# =============================================================================
# Enums
# =============================================================================


class RoomCondition(str, Enum):
    """Condition of a room."""

    PRISTINE = "pristine"
    DUSTY = "dusty"
    DAMAGED = "damaged"
    CORRUPTED = "corrupted"  # Hotel influence
    HAZARDOUS = "hazardous"  # Physical danger


class PropType(str, Enum):
    """Types of props in the game."""

    # Information props
    LEDGER = "ledger"
    SWITCHBOARD = "switchboard"
    GUEST_BOOK = "guest_book"
    PHOTOGRAPH = "photograph"
    LETTER = "letter"
    NEWSPAPER = "newspaper"
    MAP = "map"
    KEY = "key"
    DIARY = "diary"

    # Utility props
    GENERATOR = "generator"
    RADIO = "radio"
    PHONE = "phone"
    INTERCOM = "intercom"
    FLASHLIGHT = "flashlight"
    CANDLE = "candle"
    MATCHES = "matches"
    ROPE = "rope"
    CROWBAR = "crowbar"

    # Environmental
    BOILER = "boiler"
    FURNACE = "furnace"
    WATER_PUMP = "water_pump"
    ROWBOAT = "rowboat"
    DOOR = "door"
    WINDOW = "window"
    MIRROR = "mirror"
    PAINTING = "painting"
    STATUE = "statue"

    # Consumable
    ALCOHOL = "alcohol"
    PILLS = "pills"
    FOOD = "food"
    TOBACCO = "tobacco"

    # Custom
    CUSTOM = "custom"


class Hazard(str, Enum):
    """Environmental hazards."""

    NONE = "none"
    COLD = "cold"
    DARKNESS = "darkness"
    GAS_LEAK = "gas_leak"
    STRUCTURAL = "structural"
    SUPERNATURAL = "supernatural"
    FIRE = "fire"
    FLOODING = "flooding"


class SanityLevel(str, Enum):
    """Sanity level descriptors."""

    STABLE = "stable"  # 80-100
    SHAKEN = "shaken"  # 60-79
    FRAGILE = "fragile"  # 40-59
    BREAKING = "breaking"  # 20-39
    SHATTERED = "shattered"  # 0-19


class LoreTier(int, Enum):
    """Lore revelation tiers (0-3)."""

    TIER_0 = 0  # Surface oddities
    TIER_1 = 1  # Pattern recognition
    TIER_2 = 2  # Hidden truth
    TIER_3 = 3  # Core reality


class RiftLevel(str, Enum):
    """Rift/trust level descriptors."""

    CLOSE = "close"  # 80-100 trust
    ALLIED = "allied"  # 60-79
    NEUTRAL = "neutral"  # 40-59
    DISTANT = "distant"  # 20-39
    HOSTILE = "hostile"  # 0-19


class TrustLevel(str, Enum):
    """Trust level (inverse of rift)."""

    IMPLICIT = "implicit"  # 90-100
    STRONG = "strong"  # 70-89
    MODERATE = "moderate"  # 50-69
    WEAK = "weak"  # 30-49
    NONE = "none"  # 0-29


# =============================================================================
# Location
# =============================================================================


class Location(BaseModel):
    """Character or object location."""

    zone_id: ZoneId
    room_id: RoomId
    coordinates: Optional[tuple[float, float]] = None  # For precise positioning

    model_config = {"frozen": True}


# =============================================================================
# World Truth (Hidden)
# =============================================================================


class WorldTruth(BaseModel):
    """Canonical hidden facts about the scenario. Never directly readable by agents/players."""

    # Entity nature
    entity_nature: str  # What the hotel/lake entity actually is
    entity_goal: str  # What it wants (succession, replacement, feeding, etc.)
    lake_role: str  # The lake's connection to the entity

    # Hotel properties
    hotel_name: str = "Grandview Hotel"
    hotel_history: str = ""  # Hidden history
    hotel_hunger: str = ""  # What feeds it

    # Victory conditions
    win_conditions: list[str] = Field(default_factory=list)  # e.g., "leave_before_commitment", "break_succession", "sever_lake_connection"
    loss_conditions: list[str] = Field(default_factory=list)  # e.g., "all_succumbed", "succession_completed"

    # Tier definitions
    tier_definitions: dict[int, str] = Field(default_factory=dict)  # 0-3: description of each tier

    model_config = {"frozen": True}


# =============================================================================
# Zone & Room
# =============================================================================


class Zone(BaseModel):
    """A zone containing multiple rooms."""

    zone_id: ZoneId
    name: str
    description: str
    room_ids: list[RoomId] = Field(default_factory=list)
    hotel_activity_level: int = 0  # 0-100, hotel's influence in this zone
    connected_zone_ids: list[ZoneId] = Field(default_factory=list)
    is_accessible: bool = True
    special_properties: dict[str, Any] = Field(default_factory=dict)

    model_config = {"frozen": True}


class Room(BaseModel):
    """A room within a zone."""

    room_id: RoomId
    zone_id: ZoneId
    name: str
    description: str
    condition: RoomCondition = RoomCondition.PRISTINE
    prop_ids: list[PropId] = Field(default_factory=list)
    hazard: Hazard = Hazard.NONE
    hazard_severity: int = 0  # 0-100
    is_locked: bool = False
    lock_description: str = ""
    connected_room_ids: dict[str, RoomId] = Field(default_factory=dict)  # direction -> room_id
    hotel_activity_modifier: int = 0  # Modifier to zone's activity level
    secrets: list[str] = Field(default_factory=list)  # Hidden features
    temperature: int = 70  # Fahrenheit
    lighting: str = "electric"  # "electric", "candle", "dark", "emergency"

    model_config = {"frozen": True}


# =============================================================================
# Props
# =============================================================================


class Prop(BaseModel):
    """An interactive object in a room."""

    prop_id: PropId
    prop_type: PropType
    name: str
    description: str
    room_id: Optional[RoomId] = None  # None if carried
    carrier_id: Optional[CharacterId] = None  # Character carrying it
    is_portable: bool = True
    is_consumable: bool = False
    uses_remaining: Optional[int] = None  # For consumables
    state: dict[str, Any] = Field(default_factory=dict)  # e.g., {"lit": true, "fuel": 50}
    lore_fact_ids: list[LoreFactId] = Field(default_factory=list)  # Lore revealed by examining
    custom_data: dict[str, Any] = Field(default_factory=dict)

    model_config = {"frozen": True}


# =============================================================================
# Hotel Actor State
# =============================================================================


class HotelActorState(BaseModel):
    """State of the hotel as an autonomous actor."""

    activity_points: int = 0  # Current pool for this night
    max_activity_points: int = 10  # Per night
    activity_level_by_zone: dict[ZoneId, int] = Field(default_factory=dict)  # 0-100
    total_activity_spent: int = 0  # This night
    last_action_round: int = 0
    action_history: list[str] = Field(default_factory=list)  # For tension pacing
    tension_level: int = 0  # 0-100, overall tension
    preferred_targets: list[CharacterId] = Field(default_factory=list)  # Characters hotel focuses on
    corrupted_echoes: dict[NPCId, str] = Field(default_factory=dict)  # npc_id -> belief_mode

    model_config = {"frozen": True}


# =============================================================================
# Clocks & Timeline
# =============================================================================


class ClockState(BaseModel):
    """Generic clock state."""

    name: str
    value: int
    max_value: int
    tick_rate: int = 1  # Per round
    is_active: bool = True

    model_config = {"frozen": True}


class StormTimeline(BaseModel):
    """Storm progression - one-way ratchet."""

    current_stage: int = 0  # 0 = clear, 1 = approaching, 2 = storm, 3 = severe, 4 = cutoff
    max_stage: int = 4
    stage_descriptions: dict[int, str] = Field(default_factory=dict)
    stage_effects: dict[int, list[str]] = Field(default_factory=dict)  # Effects at each stage
    rounds_at_stage: int = 0
    rounds_until_next_stage: int = 3  # Configurable

    # Stage effects (when they trigger)
    # Stage 1: Wind howls, pressure drops
    # Stage 2: Phone lines cut, visibility low
    # Stage 3: Road blocked, power flickers
    # Stage 4: Complete isolation, hotel power fails

    model_config = {"frozen": True}


# =============================================================================
# Knowledge System
# =============================================================================


class FalseBelief(BaseModel):
    """A false belief held by a character."""

    belief_id: str
    content: str  # What the character believes
    source: str  # How they acquired it
    formed_round: int
    strength: int = 100  # 0-100, how strongly they believe it
    related_lore_fact: Optional[LoreFactId] = None  # The truth it contradicts
    is_explicit: bool = True  # If false, it's a vague unease

    model_config = {"frozen": True}


class KnowledgeSet(BaseModel):
    """A character's knowledge - what they know/believe."""

    known_lore_facts: set[LoreFactId] = Field(default_factory=set)  # True knowledge
    false_beliefs: list[FalseBelief] = Field(default_factory=list)  # False beliefs
    hearsay: dict[LoreFactId, CharacterId] = Field(default_factory=dict)  # Fact -> who told them
    suspicions: list[str] = Field(default_factory=list)  # Vague suspicions not yet facts
    revealed_tiers: dict[int, bool] = Field(default_factory=dict)  # tier -> has_crossed

    model_config = {"frozen": True}


# =============================================================================
# Character Sheet
# =============================================================================


class InventoryItem(BaseModel):
    """Item in character's inventory."""

    prop_id: PropId
    quantity: int = 1
    equipped: bool = False

    model_config = {"frozen": True}


class JournalEntry(BaseModel):
    """A journal entry written by a character."""

    entry_id: JournalId
    author_id: CharacterId
    content: str
    round_written: int
    location: RoomId
    is_private: bool = True
    discovered_by: set[CharacterId] = Field(default_factory=set)
    lore_fact_ids: list[LoreFactId] = Field(default_factory=list)  # Facts referenced
    false_beliefs_referenced: list[str] = Field(default_factory=list)

    model_config = {"frozen": True}


class CharacterSheet(BaseModel):
    """Complete character state."""

    character_id: CharacterId
    player_id: Optional[PlayerId] = None  # None for NPCs
    name: str
    archetype: str  # "caretaker", "historian", "mechanic", "medium", etc.
    location: Location
    inventory: list[InventoryItem] = Field(default_factory=list)
    sanity: int = 100  # 0-100
    max_sanity: int = 100
    stress: int = 0  # 0-100, temporary modifier
    rift: dict[CharacterId, int] = Field(default_factory=dict)  # target -> rift level (0-100, higher = less trust)
    trust: dict[CharacterId, int] = Field(default_factory=dict)  # target -> trust level (0-100)
    knowledge: KnowledgeSet = Field(default_factory=KnowledgeSet)
    journal_entries: list[JournalEntry] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)  # "injured", "exhausted", "haunted", etc.
    custom_data: dict[str, Any] = Field(default_factory=dict)

    model_config = {"frozen": True}

    def get_sanity_level(self) -> SanityLevel:
        if self.sanity >= 80:
            return SanityLevel.STABLE
        elif self.sanity >= 60:
            return SanityLevel.SHAKEN
        elif self.sanity >= 40:
            return SanityLevel.FRAGILE
        elif self.sanity >= 20:
            return SanityLevel.BREAKING
        return SanityLevel.SHATTERED

    def get_rift_level(self, target_id: CharacterId) -> RiftLevel:
        rift_value = self.rift.get(target_id, 0)
        if rift_value <= 20:
            return RiftLevel.CLOSE
        elif rift_value <= 40:
            return RiftLevel.ALLIED
        elif rift_value <= 60:
            return RiftLevel.NEUTRAL
        elif rift_value <= 80:
            return RiftLevel.DISTANT
        return RiftLevel.HOSTILE

    def get_trust_level(self, target_id: CharacterId) -> TrustLevel:
        trust_value = self.trust.get(target_id, 50)
        if trust_value >= 90:
            return TrustLevel.IMPLICIT
        elif trust_value >= 70:
            return TrustLevel.STRONG
        elif trust_value >= 50:
            return TrustLevel.MODERATE
        elif trust_value >= 30:
            return TrustLevel.WEAK
        return TrustLevel.NONE


# =============================================================================
# Game State
# =============================================================================


class GameState(BaseModel):
    """Complete game state - fold of all events."""

    session_id: SessionId
    scenario_id: str
    round_number: int = 0
    night: int = 1
    max_nights: int = 7

    # World
    world_truth: WorldTruth
    zones: dict[ZoneId, Zone] = Field(default_factory=dict)
    rooms: dict[RoomId, Room] = Field(default_factory=dict)
    props: dict[PropId, Prop] = Field(default_factory=dict)

    # Characters
    characters: dict[CharacterId, CharacterSheet] = Field(default_factory=dict)
    player_character_map: dict[PlayerId, CharacterId] = Field(default_factory=dict)
    npcs: dict[NPCId, CharacterSheet] = Field(default_factory=dict)  # NPCs as characters

    # Hotel actor
    hotel: HotelActorState = Field(default_factory=HotelActorState)

    # Clocks
    storm: StormTimeline = Field(default_factory=StormTimeline)
    clocks: dict[str, ClockState] = Field(default_factory=dict)

    # Lore & Revelation
    lore_facts: dict[LoreFactId, LoreFact] = Field(default_factory=dict)
    revelation_dag: RevelationDAG = Field(default_factory=RevelationDAG)

    # Journal
    all_journal_entries: dict[JournalId, JournalEntry] = Field(default_factory=dict)

    # Event log (for persistence/replay)
    event_log: list[Any] = Field(default_factory=list)  # GameEvent objects

    # Session state
    is_active: bool = True
    outcome: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = {"frozen": True}

    @model_validator(mode='before')
    @classmethod
    def _reconstruct_complex_fields(cls, data: Any) -> Any:
        """Reconstruct LoreFact and RevelationDAG from dicts on deserialization."""
        if isinstance(data, dict):
            # Reconstruct lore_facts
            if 'lore_facts' in data and isinstance(data['lore_facts'], dict):
                reconstructed = {}
                for k, v in data['lore_facts'].items():
                    if isinstance(v, dict):
                        reconstructed[k] = LoreFact.model_validate(v)
                    else:
                        reconstructed[k] = v
                data['lore_facts'] = reconstructed
            
            # Reconstruct revelation_dag
            if 'revelation_dag' in data and isinstance(data['revelation_dag'], dict):
                data['revelation_dag'] = RevelationDAG.model_validate(data['revelation_dag'])
        return data

    def get_character(self, character_id: CharacterId) -> Optional[CharacterSheet]:
        """Get character by ID (PC or NPC)."""
        if character_id in self.characters:
            return self.characters[character_id]
        if character_id in self.npcs:
            return self.npcs[character_id]
        return next(
            (npc for npc in self.npcs.values() if npc.character_id == character_id),
            None,
        )

    def get_player_character(self, player_id: PlayerId) -> Optional[CharacterSheet]:
        """Get the character controlled by a player."""
        char_id = self.player_character_map.get(player_id)
        if char_id:
            return self.characters.get(char_id)
        return None

    def get_room(self, room_id: RoomId) -> Optional[Room]:
        return self.rooms.get(room_id)

    def get_zone(self, zone_id: ZoneId) -> Optional[Zone]:
        return self.zones.get(zone_id)

    def get_prop(self, prop_id: PropId) -> Optional[Prop]:
        return self.props.get(prop_id)

    def get_characters_in_room(self, room_id: RoomId) -> list[CharacterSheet]:
        """Get all characters (PCs + NPCs) in a room."""
        result = []
        for char in self.characters.values():
            if char.location.room_id == room_id:
                result.append(char)
        for npc in self.npcs.values():
            if npc.location.room_id == room_id:
                result.append(npc)
        return result

    def get_characters_in_zone(self, zone_id: ZoneId) -> list[CharacterSheet]:
        """Get all characters in a zone."""
        result = []
        zone = self.zones.get(zone_id)
        if not zone:
            return result
        for char in self.characters.values():
            if char.location.zone_id == zone_id:
                result.append(char)
        for npc in self.npcs.values():
            if npc.location.zone_id == zone_id:
                result.append(npc)
        return result

    def get_props_in_room(self, room_id: RoomId) -> list[Prop]:
        """Get all props in a room."""
        return [p for p in self.props.values() if p.room_id == room_id]

    def get_carried_props(self, character_id: CharacterId) -> list[Prop]:
        """Get props carried by a character."""
        return [p for p in self.props.values() if p.carrier_id == character_id]