"""Projection system for the Nightshift engine.

Builds sanitized CharacterProjection views of game state for specific characters.
Critical for preventing knowledge leaks between players.

Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Optional

from backend.engine.models import (
    GameState,
    CharacterSheet,
    CharacterId,
    RoomId,
    ZoneId,
    Prop,
    LoreFact,
    FalseBelief,
    SanityLevel,
    RiftLevel,
    TrustLevel,
    Room,
    Zone,
)
from backend.engine.projection_builders import (
    build_location_projection,
    build_visible_props,
    build_visible_characters,
    build_visible_npcs,
    build_known_facts,
    build_known_entities,
    build_sanity_projection,
    build_rift_levels,
    build_trust_levels,
    build_activity_points_remaining,
    build_hotel_tension,
    build_storm_stage,
    build_night_phase,
    build_action_history,
    build_communication_log,
    build_pending_revelations,
    build_adjacent_room_ids,
    build_room_details,
    build_zone_details,
)


@dataclass(frozen=True, slots=True)
class CharacterProjection:
    """Sanitized view of game state for a specific character.
    
    CRITICAL: Only includes what the character can legitimately perceive.
    No knowledge leaks between characters.
    """
    
    # Identity
    character_id: CharacterId
    round_number: int
    timestamp: str
    
    # Location
    location: dict  # room_id, zone_id, adjacent_room_ids, room_name, zone_name
    
    # Visible entities (same room only)
    visible_props: list[Prop]
    visible_characters: list[CharacterSheet]
    visible_npcs: list[CharacterSheet]
    
    # Knowledge (filtered)
    known_facts: list[dict]  # Includes false beliefs marked with is_false_belief=True
    known_entities: list[dict]  # World truth facts revealed to this character
    
    # Character's own state
    sanity: dict  # sanity_level, sanity_value, max_sanity, stress
    rift_levels: dict[CharacterId, RiftLevel]
    trust_levels: dict[CharacterId, TrustLevel]
    activity_points_remaining: int
    
    # World state (public)
    hotel_tension: int
    storm_stage: int
    night_phase: int
    
    # History
    action_history: list[dict]  # Last 5 actions by this character
    communication_log: list[dict]  # Messages sent/received/witnessed this round
    
    # Pending
    pending_revelations: list[dict]  # Facts with prerequisites met but not yet revealed


def build_projection(
    state: GameState,
    character_id: CharacterId,
) -> CharacterProjection:
    """Build a CharacterProjection for a specific character.
    
    This is the main entry point for getting a sanitized view of game state.
    The projection contains ONLY what this character can legitimately know/perceive.
    
    Knowledge leak prevention:
    - Props/characters/NPCs only from same room
    - Lore facts only from character's knowledge_slices or revealed via DAG
    - Never sees other characters' private knowledge
    - Never sees hidden entity_facts (world_truth)
    - Never sees unrevealed lore
    - False beliefs appear in known_facts marked as is_false_belief=True
    - Sanity/rift/trust are character's own view
    - Communication log only includes messages this character sent/received/witnessed
    """
    character = state.get_character(character_id)
    if not character:
        raise ValueError(f"Character {character_id} not found in game state")
    
    # Build location projection
    location = build_location_projection(state, character)
    
    # Visible entities (same room only - critical for leak prevention)
    visible_props = build_visible_props(state, character)
    visible_characters = build_visible_characters(state, character)
    visible_npcs = build_visible_npcs(state, character)
    
    # Knowledge (filtered through character's knowledge set and revelation DAG)
    known_facts = build_known_facts(state, character)
    known_entities = build_known_entities(state, character)
    
    # Character's own state
    sanity = build_sanity_projection(character)
    rift_levels = build_rift_levels(character)
    trust_levels = build_trust_levels(character)
    activity_points_remaining = build_activity_points_remaining(state)
    
    # World state (public)
    hotel_tension = build_hotel_tension(state)
    storm_stage = build_storm_stage(state)
    night_phase = build_night_phase(state)
    
    # History
    action_history = build_action_history(state, character, limit=5)
    communication_log = build_communication_log(state, character, state.round_number)
    
    # Pending revelations (prerequisites met but not yet revealed)
    pending_revelations = build_pending_revelations(state, character)
    
    return CharacterProjection(
        character_id=character_id,
        round_number=state.round_number,
        timestamp=datetime.now(UTC).isoformat(),
        location=location,
        visible_props=visible_props,
        visible_characters=visible_characters,
        visible_npcs=visible_npcs,
        known_facts=known_facts,
        known_entities=known_entities,
        sanity=sanity,
        rift_levels=rift_levels,
        trust_levels=trust_levels,
        activity_points_remaining=activity_points_remaining,
        hotel_tension=hotel_tension,
        storm_stage=storm_stage,
        night_phase=night_phase,
        action_history=action_history,
        communication_log=communication_log,
        pending_revelations=pending_revelations,
    )


def build_projections_for_all_characters(state: GameState) -> dict[CharacterId, CharacterProjection]:
    """Build projections for all characters (PCs + NPCs) in the game state."""
    projections = {}
    
    # Player characters
    for char in state.characters.values():
        projections[char.character_id] = build_projection(state, char.character_id)
    
    # NPCs
    for npc in state.npcs.values():
        projections[npc.character_id] = build_projection(state, npc.character_id)
    
    return projections


def validate_projection_no_leaks(
    projection: CharacterProjection,
    state: GameState,
    character_id: CharacterId,
) -> list[str]:
    """Validate that a projection contains no knowledge leaks.
    
    Returns list of leak descriptions if any found, empty list if clean.
    """
    leaks = []
    character = state.get_character(character_id)
    if not character:
        return ["Character not found"]
    
    current_room_id = character.location.room_id
    
    # Check visible props are only in same room
    for prop in projection.visible_props:
        if prop.room_id != current_room_id and prop.carrier_id != character_id:
            leaks.append(f"Prop {prop.name} ({prop.prop_id}) visible but not in same room (room: {prop.room_id}, carrier: {prop.carrier_id})")
    
    # Check visible characters are only in same room
    for other_char in projection.visible_characters:
        if other_char.location.room_id != current_room_id:
            leaks.append(f"Character {other_char.name} ({other_char.character_id}) visible but not in same room")
    
    # Check visible NPCs are only in same room
    for npc in projection.visible_npcs:
        if npc.location.room_id != current_room_id:
            leaks.append(f"NPC {npc.name} ({npc.character_id}) visible but not in same room")
    
    # Check known_facts don't include unrevealed lore
    known_fact_ids = {f["fact_id"] for f in projection.known_facts if not f.get("is_false_belief", False)}
    for fact_id in known_fact_ids:
        if fact_id not in character.knowledge.known_lore_facts and fact_id not in character.knowledge.hearsay:
            fact = state.lore_facts.get(fact_id)
            if fact:
                # Check if it's a false belief
                is_fb = any(fb.belief_id == fact_id for fb in character.knowledge.false_beliefs)
                if not is_fb:
                    leaks.append(f"Known fact {fact_id} ({fact.title}) not in character's knowledge")
    
    # Check known_entities don't include hidden world_truth
    for entity in projection.known_entities:
        fact_id = entity.get("fact_id")
        if fact_id:
            fact = state.lore_facts.get(fact_id)
            if fact and fact.is_hidden_truth and fact_id not in character.knowledge.known_lore_facts:
                leaks.append(f"Hidden world truth {fact_id} leaked in known_entities")
    
    # Check rift_levels only for character's own view
    for target_id in projection.rift_levels:
        if target_id not in character.rift:
            leaks.append(f"Rift level for unknown target {target_id}")
    
    # Check trust_levels only for character's own view
    for target_id in projection.trust_levels:
        if target_id not in character.trust:
            leaks.append(f"Trust level for unknown target {target_id}")
    
    # Check communication log only includes relevant messages
    for comm in projection.communication_log:
        direction = comm.get("direction")
        if direction == "sent":
            # Sent messages have to_ids but not from_id (implied to be this character)
            # Just verify it has the expected structure
            if "to_ids" not in comm:
                leaks.append(f"Communication log sent message missing to_ids")
        elif direction == "received":
            # Received messages have from_id but not to_ids
            if "from_id" not in comm:
                leaks.append(f"Communication log received message missing from_id")
        elif direction == "witnessed":
            # Witnessed messages have both from_id and to_ids
            if "from_id" not in comm or "to_ids" not in comm:
                leaks.append(f"Communication log witnessed message missing from_id or to_ids")
    
    return leaks