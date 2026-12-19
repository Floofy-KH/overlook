"""Projection builder helper functions for the Nightshift engine.

Pure domain functions - no framework imports, no I/O, no LLM calls.
These functions build individual components of a CharacterProjection.
"""

from __future__ import annotations

from backend.engine.models import (
    CharacterId,
    CharacterSheet,
    GameState,
    Prop,
    RiftLevel,
    RoomId,
    TrustLevel,
    ZoneId,
)
from backend.engine.rules.revelation import get_revealable_facts


def build_location_projection(state: GameState, character: CharacterSheet) -> dict:
    """Build location component of projection."""
    room = state.get_room(character.location.room_id)
    zone = state.get_zone(character.location.zone_id) if room else None

    adjacent_room_ids = []
    if room:
        adjacent_room_ids = list(room.connected_room_ids.values())

    visited_room_ids = {character.location.room_id}
    room_visit_path = []
    for event in state.event_log:
        if (
            getattr(event, "actor_id", None) != character.character_id
            or event.event_type.value != "move"
        ):
            continue
        from_room = getattr(event, "from_room", None)
        to_room = getattr(event, "to_room", None)
        if from_room is not None:
            visited_room_ids.add(from_room)
        if to_room is not None:
            visited_room_ids.add(to_room)
        if from_room is None or to_room is None:
            continue
        if not room_visit_path:
            room_visit_path.append(from_room)
        if room_visit_path[-1] == from_room:
            room_visit_path.append(to_room)
        elif len(room_visit_path) > 1 and room_visit_path[-2] == to_room:
            room_visit_path.pop()
        else:
            room_visit_path = [from_room, to_room]
    if not room_visit_path:
        room_visit_path = [character.location.room_id]
    elif room_visit_path[-1] != character.location.room_id:
        room_visit_path.append(character.location.room_id)

    return {
        "room_id": character.location.room_id,
        "zone_id": character.location.zone_id,
        "adjacent_room_ids": adjacent_room_ids,
        "visited_room_ids": sorted(visited_room_ids, key=str),
        "room_visit_path": room_visit_path,
        "room_name": room.name if room else "Unknown",
        "room_description": room.description if room else "",
        "zone_name": zone.name if zone else "Unknown",
    }


def build_visible_props(state: GameState, character: CharacterSheet) -> list[Prop]:
    """Get props visible to character (in same room + carried)."""
    room_props = state.get_props_in_room(character.location.room_id)
    carried_props = state.get_carried_props(character.character_id)
    return room_props + carried_props


def build_visible_characters(state: GameState, character: CharacterSheet) -> list[CharacterSheet]:
    """Get other characters visible to character (in same room only)."""
    visible = []
    for other in state.get_characters_in_room(character.location.room_id):
        if other.character_id != character.character_id:
            visible.append(other)
    return visible


def build_visible_npcs(state: GameState, character: CharacterSheet) -> list[CharacterSheet]:
    """Get NPCs visible to character (in same room only).

    NPCs are stored in state.npcs as CharacterSheets.
    """
    visible = []
    for npc_sheet in state.npcs.values():
        if npc_sheet.location.room_id == character.location.room_id:
            visible.append(npc_sheet)
    return visible


def build_known_facts(state: GameState, character: CharacterSheet) -> list[dict]:
    """Build known facts including false beliefs.

    Returns list of dicts with: fact_id, title, content, tier, category,
    is_false_belief (bool), source.
    """
    facts = []

    # True known lore facts
    for fact_id in character.knowledge.known_lore_facts:
        fact = state.lore_facts.get(fact_id)
        if fact:
            facts.append(
                {
                    "fact_id": fact_id,
                    "title": fact.title,
                    "content": fact.content,
                    "tier": fact.tier,
                    "category": fact.category,
                    "is_false_belief": False,
                    "source": "direct",
                }
            )

    # False beliefs
    for fb in character.knowledge.false_beliefs:
        facts.append(
            {
                "fact_id": fb.belief_id,
                "title": "False Belief",
                "content": fb.content,
                "tier": 0,
                "category": "false_belief",
                "is_false_belief": True,
                "source": fb.source,
            }
        )

    # Hearsay
    for fact_id, source_id in character.knowledge.hearsay.items():
        fact = state.lore_facts.get(fact_id)
        source_char = state.get_character(source_id)
        if fact and fact_id not in character.knowledge.known_lore_facts:
            facts.append(
                {
                    "fact_id": fact_id,
                    "title": fact.title,
                    "content": fact.content,
                    "tier": fact.tier,
                    "category": fact.category,
                    "is_false_belief": False,
                    "source": f"hearsay from {source_char.name if source_char else 'unknown'}",
                }
            )

    return facts


def build_known_entities(state: GameState, character: CharacterSheet) -> list[dict]:
    """Build world truth facts revealed to this character.

    Only includes facts that are marked as revealed to this character.
    Never includes hidden world_truth directly.
    """
    entities = []

    # Check for revealed entity-related lore facts (tier 3 / hidden truth)
    for fact_id in character.knowledge.known_lore_facts:
        fact = state.lore_facts.get(fact_id)
        if fact and fact.is_hidden_truth:
            entities.append(
                {
                    "fact_id": fact_id,
                    "title": fact.title,
                    "content": fact.content,
                    "category": fact.category,
                }
            )

    return entities


def build_sanity_projection(character: CharacterSheet) -> dict:
    """Build sanity component of projection."""
    return {
        "sanity_level": character.get_sanity_level(),
        "sanity_value": character.sanity,
        "max_sanity": character.max_sanity,
        "stress": character.stress,
    }


def build_rift_levels(character: CharacterSheet) -> dict[CharacterId, RiftLevel]:
    """Build rift levels (character's view of relationships)."""
    rift_levels = {}
    for target_id, rift_value in character.rift.items():
        if rift_value <= 20:
            rift_levels[target_id] = RiftLevel.CLOSE
        elif rift_value <= 40:
            rift_levels[target_id] = RiftLevel.ALLIED
        elif rift_value <= 60:
            rift_levels[target_id] = RiftLevel.NEUTRAL
        elif rift_value <= 80:
            rift_levels[target_id] = RiftLevel.DISTANT
        else:
            rift_levels[target_id] = RiftLevel.HOSTILE
    return rift_levels


def build_trust_levels(character: CharacterSheet) -> dict[CharacterId, TrustLevel]:
    """Build trust levels (character's view of trust)."""
    trust_levels = {}
    for target_id, trust_value in character.trust.items():
        if trust_value >= 90:
            trust_levels[target_id] = TrustLevel.IMPLICIT
        elif trust_value >= 70:
            trust_levels[target_id] = TrustLevel.STRONG
        elif trust_value >= 50:
            trust_levels[target_id] = TrustLevel.MODERATE
        elif trust_value >= 30:
            trust_levels[target_id] = TrustLevel.WEAK
        else:
            trust_levels[target_id] = TrustLevel.NONE
    return trust_levels


def build_activity_points_remaining(state: GameState) -> int:
    """Get hotel activity points remaining (public knowledge)."""
    return state.hotel.activity_points


def build_hotel_tension(state: GameState) -> int:
    """Get hotel tension level (public knowledge)."""
    return state.hotel.tension_level


def build_storm_stage(state: GameState) -> int:
    """Get current storm stage."""
    return state.storm.current_stage


def build_night_phase(state: GameState) -> int:
    """Get current night number."""
    return state.night


def build_action_history(state: GameState, character: CharacterSheet, limit: int = 5) -> list[dict]:
    """Get last N actions by this character from event log."""
    actions = []
    for event in reversed(state.event_log):
        if len(actions) >= limit:
            break
        if getattr(event, "actor_id", None) != character.character_id:
            continue
        action_type = getattr(event, "action_type", None)
        if not action_type and getattr(event.event_type, "value", None) == "talk":
            action_type = "talk"
        if not action_type:
            continue
        actions.append(
            {
                "event_type": event.event_type.value,
                "action_type": action_type,
                "round_number": event.round_number,
                "elaboration": getattr(event, "elaboration", ""),
                "target_id": getattr(event, "target_id", None),
            }
        )
    return list(reversed(actions))  # Chronological order


def build_communication_log(
    state: GameState, character: CharacterSheet, round_number: int
) -> list[dict]:
    """Get communication messages this character sent/received/witnessed this round."""
    comm_log = []
    for event in state.event_log:
        if event.round_number != round_number:
            continue
        if event.event_type.value != "communication":
            continue

        comm_event = event
        from_id = comm_event.from_id
        to_ids = comm_event.to_ids

        # Character sent this
        if from_id == character.character_id:
            comm_log.append(
                {
                    "direction": "sent",
                    "channel": comm_event.channel,
                    "content": comm_event.content,
                    "to_ids": [str(tid) for tid in to_ids],
                    "delivered": comm_event.delivered,
                    "degraded": comm_event.degraded,
                }
            )
        # Undelivered phone attempts are visible only to the sender.
        elif character.character_id in to_ids and not (
            comm_event.channel == "phone" and not comm_event.delivered
        ):
            comm_log.append(
                {
                    "direction": "received",
                    "channel": comm_event.channel,
                    "content": comm_event.content,
                    "from_id": str(from_id),
                    "delivered": comm_event.delivered,
                    "degraded": comm_event.degraded,
                }
            )
        # Character witnessed this (in same room for talk/shout)
        elif (
            comm_event.channel in ("talk", "shout")
            and character.character_id in comm_event.witness_ids
        ):
            comm_log.append(
                {
                    "direction": "witnessed",
                    "channel": comm_event.channel,
                    "content": comm_event.content,
                    "from_id": str(from_id),
                    "to_ids": [str(tid) for tid in to_ids],
                    "delivered": comm_event.delivered,
                    "degraded": comm_event.degraded,
                }
            )

    return comm_log


def build_pending_revelations(state: GameState, character: CharacterSheet) -> list[dict]:
    """Get facts whose prerequisites are met but not yet revealed to this character."""
    revealable = get_revealable_facts(character, state)

    pending = []
    for fact_id in revealable:
        fact = state.lore_facts.get(fact_id)
        if fact:
            pending.append(
                {
                    "fact_id": fact_id,
                    "title": fact.title,
                    "tier": fact.tier,
                    "category": fact.category,
                    "prerequisites_met": True,
                }
            )

    return pending


def build_adjacent_room_ids(state: GameState, character: CharacterSheet) -> list[RoomId]:
    """Get adjacent room IDs from current room."""
    room = state.get_room(character.location.room_id)
    if not room:
        return []
    return list(room.connected_room_ids.values())


def build_room_details(state: GameState, room_id: RoomId) -> dict | None:
    """Get room details for projection."""
    room = state.get_room(room_id)
    if not room:
        return None
    return {
        "room_id": room.room_id,
        "name": room.name,
        "description": room.description,
        "condition": room.condition.value,
        "hazard": room.hazard.value,
        "lighting": room.lighting,
    }


def build_zone_details(state: GameState, zone_id: ZoneId) -> dict | None:
    """Get zone details for projection."""
    zone = state.get_zone(zone_id)
    if not zone:
        return None
    return {
        "zone_id": zone.zone_id,
        "name": zone.name,
        "description": zone.description,
        "hotel_activity_level": zone.hotel_activity_level,
    }
