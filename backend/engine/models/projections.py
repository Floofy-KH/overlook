"""Projection models for the Nightshift engine.

Projections are sanitized views of game state for specific recipients
(players, agents). Critical for preventing knowledge leaks.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from .events import GameEvent
from .ids import (
    CharacterId,
    KnowledgeSliceId,
    NPCId,
    PlayerId,
    RoomId,
    SessionId,
    ZoneId,
)
from .lore import KnowledgeSlice, LoreFact
from .npc import NPC, BeliefMode
from .state import (
    CharacterSheet,
    GameState,
    Location,
    Prop,
    Room,
    SanityLevel,
    Zone,
)


class ProjectionType(StrEnum):
    """Types of projections."""

    PLAYER = "player"  # What a player sees
    KEEPER = "keeper"  # What the Keeper agent sees (orchestrator view)
    NPC = "npc"  # What an NPC agent sees
    NARRATOR = "narrator"  # What the Narrator agent sees


class ProjectionContext(BaseModel):
    """Context for building a projection."""

    projection_type: ProjectionType
    recipient_id: str  # PlayerId, CharacterId, NPCId, or "keeper"/"narrator"
    session_id: SessionId
    round_number: int
    include_private_thoughts: bool = False
    include_hidden_truth: bool = False
    max_events: int = 50  # Limit event history


# =============================================================================
# Base Projection
# =============================================================================


class Projection(BaseModel):
    """Base projection - sanitized game state view."""

    projection_type: Any
    recipient_id: str
    session_id: SessionId
    round_number: int
    timestamp: str  # ISO format

    # What the recipient knows about the world
    current_location: Location | None = None
    current_room: Room | None = None
    current_zone: Zone | None = None
    visible_props: list[Prop] = Field(default_factory=list)
    visible_characters: list[CharacterSheet] = Field(
        default_factory=list
    )  # Other characters in same room
    visible_npcs: list[NPC] = Field(default_factory=list)

    # Character's own state (always visible to self)
    own_character: CharacterSheet | None = None

    # Knowledge (filtered)
    known_lore_facts: list[LoreFact] = Field(default_factory=list)
    false_beliefs: list[Any] = Field(default_factory=list)  # FalseBelief objects
    hearsay: dict[str, str] = Field(default_factory=dict)  # fact_title -> source_name

    # Public world state
    storm_stage: int = 0
    storm_description: str = ""
    night: int = 1
    hotel_activity_level: int = 0

    # Recent events (witnessed or public)
    recent_events: list[GameEvent] = Field(default_factory=list)

    # Available actions (hints for player/agent)
    suggested_actions: list[str] = Field(default_factory=list)

    model_config = {"frozen": True}


# =============================================================================
# Player Projection
# =============================================================================


class PlayerProjection(Projection):
    """Projection for a human player - what their character perceives."""

    projection_type: Literal[ProjectionType.PLAYER] = ProjectionType.PLAYER
    player_id: PlayerId
    character_id: CharacterId

    # Sanitized character sheet (no hidden mechanics)
    sanity_level: SanityLevel = SanityLevel.STABLE
    sanity_description: str = "Your mind feels stable."
    stress_level: int = 0

    # Relationships (subjective, not numeric)
    relationships: dict[str, str] = Field(
        default_factory=dict
    )  # character_name -> "trust", "wary", "hostile", etc.

    # Journal (own entries + discovered)
    journal_entries: list[Any] = Field(default_factory=list)  # JournalEntry objects

    # Inventory (simplified)
    inventory: list[str] = Field(default_factory=list)  # Item names

    # Environmental cues
    environmental_cues: list[str] = Field(
        default_factory=list
    )  # "cold draft", "whispering pipes", etc.


# =============================================================================
# Keeper Projection
# =============================================================================


class KeeperProjection(Projection):
    """Projection for the Keeper agent - orchestration view."""

    projection_type: Literal[ProjectionType.KEEPER] = ProjectionType.KEEPER

    # All characters (PCs + NPCs)
    all_characters: dict[CharacterId, CharacterSheet] = Field(default_factory=dict)
    all_npcs: dict[NPCId, CharacterSheet] = Field(default_factory=dict)

    # All locations
    all_zones: dict[ZoneId, Zone] = Field(default_factory=dict)
    all_rooms: dict[RoomId, Room] = Field(default_factory=dict)

    # Pending intents (from players this round)
    pending_intents: dict[PlayerId, dict] = Field(default_factory=dict)

    # Clocks & timeline
    storm: Any = None  # StormTimeline
    clocks: dict[str, Any] = Field(default_factory=dict)

    # Hotel actor state
    hotel_state: Any = None  # HotelActorState

    # Revelation DAG status
    revelation_dag_status: dict[str, Any] = Field(default_factory=dict)

    # Recent events (all)
    recent_events: list[GameEvent] = Field(default_factory=list)

    # Validation context
    last_validation_errors: list[str] = Field(default_factory=list)


# =============================================================================
# NPC Projection
# =============================================================================


class NPCProjection(Projection):
    """Projection for an NPC/Voices agent."""

    projection_type: Literal[ProjectionType.NPC] = ProjectionType.NPC
    npc_id: NPCId
    belief_mode: BeliefMode
    knowledge_slice: Any = None  # KnowledgeSlice object

    # NPC's own character sheet
    own_character: CharacterSheet | None = None

    # Characters in same room (perceived through belief mode)
    perceived_characters: list[CharacterSheet] = Field(default_factory=list)

    # Recent events relevant to this NPC
    recent_events: list[GameEvent] = Field(default_factory=list)

    # Motivation & fear (for roleplay)
    motivation: str = ""
    fear: str = ""


# =============================================================================
# Narrator Projection
# =============================================================================


class NarratorProjection(Projection):
    """Projection for the Narrator agent - prose generation view."""

    projection_type: Literal[ProjectionType.NARRATOR] = ProjectionType.NARRATOR

    # Events to narrate (already filtered by witness)
    events_to_narrate: list[GameEvent] = Field(default_factory=list)

    # Target character (for personalized narration)
    target_character_id: CharacterId
    target_character: CharacterSheet | None

    # Location context
    room: Room | None
    zone: Zone | None

    # Atmosphere cues
    atmosphere: list[str] = Field(default_factory=list)  # "oppressive silence", "flickering lights"
    sensory_details: dict[str, list[str]] = Field(default_factory=dict)  # sense -> details

    # Style guidance
    narrative_style: str = "1970s cosmic horror, slow dread, period-accurate"
    period_details: list[str] = Field(default_factory=list)  # "rotary phone", "guest ledger", etc.


# =============================================================================
# Projection Builders (Pure Functions)
# =============================================================================


def build_player_projection(
    state: GameState,
    player_id: PlayerId,
    context: ProjectionContext,
) -> PlayerProjection:
    """Build a projection for a human player.

    CRITICAL: Only includes what the character can legitimately perceive.
    No knowledge leaks between players.
    """
    character = state.get_player_character(player_id)
    if not character:
        raise ValueError(f"Player {player_id} has no character")

    room = state.get_room(character.location.room_id)
    zone = state.get_zone(character.location.zone_id) if room else None

    # Visible props in current room
    visible_props = state.get_props_in_room(character.location.room_id) if room else []

    # Visible characters in same room (excluding self)
    visible_chars = []
    for other_char in state.get_characters_in_room(character.location.room_id):
        if other_char.character_id != character.character_id:
            # Sanitize other character - only visible info
            visible_chars.append(_sanitize_character_for_player(other_char, character))

    # Visible NPCs in same room
    visible_npcs = []
    # NPCs are stored in state.npcs, need to check their location via character sheet
    for npc_sheet in state.npcs.values():
        if npc_sheet.location.room_id == character.location.room_id:
            # Find NPC definition
            # This would need a proper NPC lookup - simplified for now
            pass

    # Known lore facts (only what this character knows)
    known_lore = []
    for fact_id in character.knowledge.known_lore_facts:
        fact = state.lore_facts.get(fact_id)
        if fact:
            known_lore.append(fact)

    # False beliefs
    false_beliefs = character.knowledge.false_beliefs

    # Hearsay
    hearsay = {}
    for fact_id, source_id in character.knowledge.hearsay.items():
        fact = state.lore_facts.get(fact_id)
        source_char = state.get_character(source_id)
        if fact and source_char:
            hearsay[fact.title] = source_char.name

    # Recent events witnessed by this character
    recent_events = []
    for event in state.event_log[-context.max_events :]:
        if character.character_id in getattr(event, "witness_ids", []):
            recent_events.append(event)

    # Environmental cues based on room/hotel state
    env_cues = _generate_environmental_cues(room, zone, state.hotel, character)

    # Relationships (subjective descriptions)
    relationships = {}
    for target_id, rift_value in character.rift.items():
        target = state.get_character(target_id)
        if target:
            if rift_value <= 20:
                relationships[target.name] = "trust deeply"
            elif rift_value <= 40:
                relationships[target.name] = "trust"
            elif rift_value <= 60:
                relationships[target.name] = "neutral"
            elif rift_value <= 80:
                relationships[target.name] = "wary of"
            else:
                relationships[target.name] = "distrust deeply"

    # Sanity description
    sanity_desc = _get_sanity_description(character.sanity, character.get_sanity_level())

    # Journal entries (own + discovered)
    journal_entries = []
    for entry in character.journal_entries:
        journal_entries.append(entry)
    # Add discovered entries from other journals
    for entry in state.all_journal_entries.values():
        if (
            character.character_id in entry.discovered_by
            and entry.author_id != character.character_id
        ):
            journal_entries.append(entry)

    # Inventory names
    inventory = []
    for item in character.inventory:
        prop = state.get_prop(item.prop_id)
        if prop:
            inventory.append(prop.name)

    return PlayerProjection(
        projection_type=ProjectionType.PLAYER,
        recipient_id=player_id,
        player_id=player_id,
        character_id=character.character_id,
        session_id=state.session_id,
        round_number=state.round_number,
        timestamp="",  # Filled by caller
        current_location=character.location,
        current_room=room,
        current_zone=zone,
        visible_props=visible_props,
        visible_characters=visible_chars,
        visible_npcs=visible_npcs,
        own_character=character,
        known_lore_facts=known_lore,
        false_beliefs=false_beliefs,
        hearsay=hearsay,
        storm_stage=state.storm.current_stage,
        storm_description=state.storm.stage_descriptions.get(state.storm.current_stage, ""),
        night=state.night,
        hotel_activity_level=state.hotel.activity_points,
        recent_events=recent_events,
        suggested_actions=_get_suggested_actions(character, room, zone, state),
        sanity_level=character.get_sanity_level(),
        sanity_description=sanity_desc,
        stress_level=character.stress,
        relationships=relationships,
        journal_entries=journal_entries,
        inventory=inventory,
        environmental_cues=env_cues,
    )


def build_keeper_projection(
    state: GameState,
    context: ProjectionContext,
) -> KeeperProjection:
    """Build projection for Keeper agent - full state visibility for orchestration."""
    return KeeperProjection(
        projection_type=ProjectionType.KEEPER,
        recipient_id="keeper",
        session_id=state.session_id,
        round_number=state.round_number,
        timestamp="",
        all_characters=state.characters,
        all_npcs=state.npcs,
        all_zones=state.zones,
        all_rooms=state.rooms,
        pending_intents={},  # Filled by gateway
        storm=state.storm,
        clocks=state.clocks,
        hotel_state=state.hotel,
        revelation_dag_status=_get_dag_status(state),
        recent_events=state.event_log[-context.max_events :],
        last_validation_errors=[],
    )


def build_npc_projection(
    state: GameState,
    npc: NPC,
    context: ProjectionContext,
) -> NPCProjection:
    """Build projection for NPC/Voices agent."""
    char_sheet = state.get_character(npc.character_id)
    if not char_sheet:
        raise ValueError(f"NPC {npc.npc_id} has no character sheet")

    # Scenario loading stores the NPC's assigned slice metadata on custom_data.
    custom_data = char_sheet.custom_data or {}
    slice_id = custom_data.get("knowledge_slice")
    knowledge_slice = None
    if slice_id:
        knowledge_slice = KnowledgeSlice(
            slice_id=KnowledgeSliceId(slice_id),
            name=custom_data.get("knowledge_slice_name", ""),
            description=custom_data.get("knowledge_slice_description", ""),
            lore_fact_ids=(
                set(char_sheet.knowledge.known_lore_facts) if char_sheet.knowledge else set()
            ),
            belief_mode=custom_data.get("belief_mode", npc.belief_mode.value),
            corruption_level=npc.current_corruption,
            source="residual",
        )

    room_characters = state.get_characters_in_room(char_sheet.location.room_id)
    perceived_characters = [
        _perceive_character(character, npc.belief_mode)
        for character in room_characters
        if character.character_id != char_sheet.character_id
    ]
    return NPCProjection(
        projection_type=ProjectionType.NPC,
        recipient_id=str(npc.npc_id),
        session_id=state.session_id,
        round_number=state.round_number,
        timestamp="",
        npc_id=npc.npc_id,
        belief_mode=npc.belief_mode,
        knowledge_slice=knowledge_slice,
        own_character=char_sheet,
        perceived_characters=perceived_characters,
        recent_events=[],
        motivation=npc.motivation or custom_data.get("motivation", ""),
        fear=npc.fear or custom_data.get("fear", ""),
    )


def build_narrator_projection(
    state: GameState,
    character_id: CharacterId,
    events: list[GameEvent],
    context: ProjectionContext,
) -> NarratorProjection:
    """Build projection for Narrator agent - personalized narration."""
    character = state.get_character(character_id)
    if not character:
        raise ValueError(f"Character {character_id} not found")

    room = state.get_room(character.location.room_id)
    zone = state.get_zone(character.location.zone_id) if room else None

    # Atmosphere based on hotel activity, storm, sanity
    atmosphere = _generate_atmosphere(room, zone, state.hotel, state.storm, character)
    sensory = _generate_sensory_details(room, zone, state.hotel, character)

    return NarratorProjection(
        projection_type=ProjectionType.NARRATOR,
        recipient_id="narrator",
        session_id=state.session_id,
        round_number=state.round_number,
        timestamp="",
        events_to_narrate=events,
        target_character_id=character_id,
        target_character=character,
        room=room
        or Room(
            room_id=character.location.room_id,
            zone_id=character.location.zone_id,
            name="Unknown",
            description="",
        ),
        zone=zone
        or Zone(
            zone_id=character.location.zone_id,
            name="Unknown",
            description="",
        ),
        atmosphere=atmosphere,
        sensory_details=sensory,
        narrative_style="1970s cosmic horror, slow dread, period-accurate",
        period_details=_get_period_details(room, zone),
    )


# =============================================================================
# Helper Functions (Private)
# =============================================================================


def _sanitize_character_for_player(other: CharacterSheet, viewer: CharacterSheet) -> CharacterSheet:
    """Return a sanitized version of another character for player view."""
    # Create a copy with only publicly visible info
    # For now, return the original - in production, strip private fields
    return other


def _perceive_character(other: CharacterSheet, belief_mode: BeliefMode) -> CharacterSheet:
    """How an NPC perceives another character based on belief mode."""
    if belief_mode == BeliefMode.HOTEL_DIRECT:
        # Hotel sees everything
        return other
    elif belief_mode in (BeliefMode.BROKEN, BeliefMode.FOLKLORIC):
        # Distorted perception
        return other
    # Default: normal perception
    return other


def _generate_environmental_cues(
    room: Room | None,
    zone: Zone | None,
    hotel: Any,
    character: CharacterSheet,
) -> list[str]:
    """Generate environmental cues for player."""
    cues = []
    if not room:
        return cues

    if room.condition.value in ("damaged", "corrupted", "hazardous"):
        cues.append(f"The {room.name} feels {room.condition.value}.")
    if room.hazard != "none":
        cues.append(f"You sense {room.hazard.value} here.")
    if room.lighting == "dark":
        cues.append("It's pitch black.")
    elif room.lighting == "candle":
        cues.append("Flickering candlelight casts long shadows.")
    elif room.lighting == "emergency":
        cues.append("Red emergency lights pulse dimly.")

    zone_activity = hotel.activity_level_by_zone.get(zone.zone_id, 0) if zone else 0
    if zone_activity > 70:
        cues.append("The walls seem to breathe.")
    elif zone_activity > 40:
        cues.append("A low hum vibrates through the floor.")
    elif zone_activity > 20:
        cues.append("You feel watched.")

    if character.sanity < 40:
        cues.append("Your vision swims at the edges.")
    if character.sanity < 20:
        cues.append("Whispers tickle the edge of hearing.")

    return cues


def _generate_atmosphere(
    room: Room | None,
    zone: Zone | None,
    hotel: Any,
    storm: Any,
    character: CharacterSheet,
) -> list[str]:
    """Generate atmosphere descriptors for narration."""
    atmo = []
    if storm.current_stage >= 3:
        atmo.append("The storm hammers the hotel like a fist.")
    elif storm.current_stage >= 2:
        atmo.append("Wind howls through the eaves.")
    elif storm.current_stage >= 1:
        atmo.append("Pressure builds in the air.")

    if hotel.activity_points > 7:
        atmo.append("The hotel stirs with malevolent purpose.")
    elif hotel.activity_points > 4:
        atmo.append("Something shifts in the periphery.")

    if character.sanity < 40:
        atmo.append("Reality frays at the edges.")

    return atmo


def _generate_sensory_details(
    room: Room | None,
    zone: Zone | None,
    hotel: Any,
    character: CharacterSheet,
) -> dict[str, list[str]]:
    """Generate sensory details for narration."""
    sensory = {
        "sight": [],
        "sound": [],
        "smell": [],
        "touch": [],
        "taste": [],
    }
    if not room:
        return sensory

    sensory["sight"].append(f"The {room.name}: {room.description}")
    if room.lighting == "dark":
        sensory["sight"].append("Darkness presses against the eyes.")
    elif room.lighting == "candle":
        sensory["sight"].append("Candle flames dance, casting monstrous shadows.")

    sensory["sound"].append("The building settles with creaks and groans.")
    if hotel.activity_points > 3:
        sensory["sound"].append("A distant sound like pages turning in an empty room.")

    sensory["smell"].append("Dust, old paper, and something faintly chemical.")
    if room.hazard == "gas_leak":
        sensory["smell"].append("Rotten eggs - gas.")

    sensory["touch"].append("Cold seeps through the walls.")

    return sensory


def _get_period_details(room: Room | None, zone: Zone | None) -> list[str]:
    """Get period-accurate details for narration."""
    details = [
        "rotary dial telephone",
        "guest ledger with fountain pen entries",
        "key cubby with brass tags",
        "polaroid photographs on corkboard",
        "reel-to-reel tape recorder",
        "vinyl records in sleeve",
        "brass key on weighted fob",
        "crank flashlight",
        "wool blankets with hotel stitching",
    ]
    return details


def _get_sanity_description(sanity: int, level: SanityLevel) -> str:
    """Get narrative description of sanity level."""
    descriptions = {
        SanityLevel.STABLE: "Your mind feels clear, though the situation is unsettling.",
        SanityLevel.SHAKEN: "A persistent unease gnaws at you. Shadows seem to move.",
        SanityLevel.FRAGILE: (
            "Thoughts slip sideways. You catch yourself believing things you know aren't true."
        ),
        SanityLevel.BREAKING: (
            "Reality and memory blur. The hotel's voice sounds almost reasonable."
        ),
        SanityLevel.SHATTERED: "You are not who you were. The hotel welcomes you home.",
    }
    return descriptions.get(level, "Your mind holds.")


def _get_suggested_actions(
    character: CharacterSheet,
    room: Room | None,
    zone: Zone | None,
    state: GameState,
) -> list[str]:
    """Generate suggested actions for player."""
    actions = ["examine room", "check inventory", "write journal"]

    if room:
        for prop in state.get_props_in_room(room.room_id):
            actions.append(f"examine {prop.name.lower()}")
        for direction in room.connected_room_ids:
            actions.append(f"go {direction}")

    chars_in_room = state.get_characters_in_room(character.location.room_id)
    for other in chars_in_room:
        if other.character_id != character.character_id:
            actions.append(f"talk to {other.name}")

    if room and room.hazard != "none":
        actions.append("investigate hazard")

    return actions


def _get_dag_status(state: GameState) -> dict[str, Any]:
    """Get revelation DAG status for keeper."""
    if not state.revelation_dag:
        return {}
    return {
        "total_facts": len(state.revelation_dag.nodes),
        "revealed_by_character": {
            char_id: len(char.knowledge.known_lore_facts)
            for char_id, char in state.characters.items()
        },
        "cycles": state.revelation_dag.validate_dag(),
    }
