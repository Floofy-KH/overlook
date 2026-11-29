"""Deterministic policy functions for the Scripted Keeper.

Pure Python logic - no LLM calls, no framework imports.
Same projection always yields same ActionDraft (deterministic tiebreaking via hash).
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.engine.models import (
    ActionDraft,
    ActionType,
    CharacterId,
    CharacterSheet,
    Prop,
    PropId,
    RiftLevel,
    Room,
    RoomId,
    SanityLevel,
)
from backend.engine.projections import CharacterProjection

# Priority constants (lower = higher priority)
PRIORITY_NPC_COMMUNICATION = 10
PRIORITY_SAFETY = 20
PRIORITY_RIFT_REDUCTION = 25
PRIORITY_INVESTIGATION = 30
PRIORITY_PC_COMMUNICATION = 35
PRIORITY_REST = 50


@dataclass(frozen=True, slots=True)
class ActionContext:
    """Context for policy decision making."""

    # Character state from projection
    character_id: CharacterId
    sanity_value: int
    sanity_level: SanityLevel
    activity_points: int
    rift_levels: dict[CharacterId, RiftLevel]
    trust_levels: dict[CharacterId, RiftLevel]

    # Environment
    current_room: Room
    current_room_id: RoomId
    visible_props: list[Prop]
    visible_characters: list[CharacterSheet]
    visible_npcs: list[CharacterSheet]
    adjacent_room_ids: list[RoomId]
    visited_room_ids: list[RoomId]
    room_visit_path: list[RoomId]

    # Knowledge
    known_facts: list[dict]
    pending_revelations: list[dict]

    # World state
    hotel_tension: int
    storm_stage: int
    night_phase: int

    # History
    action_history: list[dict]
    communication_log: list[dict]


def build_action_context(projection: CharacterProjection) -> ActionContext:
    """Build ActionContext from CharacterProjection for policy functions."""
    rift_dict = dict(projection.rift_levels)
    trust_dict = dict(projection.trust_levels)

    current_room = Room(
        room_id=projection.location["room_id"],
        zone_id=projection.location["zone_id"],
        name=projection.location["room_name"],
        description="",
        prop_ids=[],
        connected_room_ids={},
        lighting="electric",
    )

    return ActionContext(
        character_id=projection.character_id,
        sanity_value=projection.sanity["sanity_value"],
        sanity_level=projection.sanity["sanity_level"],
        activity_points=projection.activity_points_remaining,
        rift_levels=rift_dict,
        trust_levels=trust_dict,
        current_room=current_room,
        current_room_id=projection.location["room_id"],
        visible_props=projection.visible_props,
        visible_characters=projection.visible_characters,
        visible_npcs=projection.visible_npcs,
        adjacent_room_ids=projection.location.get("adjacent_room_ids", []),
        visited_room_ids=projection.location.get(
            "visited_room_ids", [projection.location["room_id"]]
        ),
        room_visit_path=projection.location.get(
            "room_visit_path", [projection.location["room_id"]]
        ),
        known_facts=projection.known_facts,
        pending_revelations=projection.pending_revelations,
        hotel_tension=projection.hotel_tension,
        storm_stage=projection.storm_stage,
        night_phase=projection.night_phase,
        action_history=projection.action_history,
        communication_log=projection.communication_log,
    )


def _deterministic_choice(options: list, seed: str) -> any:
    """Choose deterministically from a list using a hash of the seed."""
    if not options:
        return None
    if len(options) == 1:
        return options[0]
    hash_val = hash(seed)
    index = abs(hash_val) % len(options)
    return options[index]


def _get_projection_hash(projection: CharacterProjection) -> str:
    """Generate a deterministic hash from projection state for tiebreaking."""
    state_parts = [
        str(projection.character_id),
        str(projection.round_number),
        str(projection.sanity["sanity_value"]),
        str(projection.activity_points_remaining),
        str(projection.location["room_id"]),
        str(sorted(str(p.prop_id) for p in projection.visible_props)),
        str(sorted(str(c.character_id) for c in projection.visible_characters)),
        str(sorted(str(n.character_id) for n in projection.visible_npcs)),
        str(projection.sanity["stress"]),
        str(projection.hotel_tension),
    ]
    return "|".join(state_parts)


def _has_pending_revelation_in_room(context: ActionContext) -> bool:
    """Check if there are pending revelations for facts in props in current room."""
    for pending in context.pending_revelations:
        fact_id = pending["fact_id"]
        for prop in context.visible_props:
            if fact_id in prop.lore_fact_ids:
                return True
    return False


def _choose_room_for_pending_revelations(context: ActionContext, seed: str) -> RoomId | None:
    """Choose the best adjacent room to move toward pending revelations.

    Returns the adjacent room_id that leads toward a room containing props
    with pending revelation facts, or None if no such path exists.
    """
    if not context.pending_revelations:
        return None

    # Get the fact IDs we're looking for
    pending_fact_ids = {p["fact_id"] for p in context.pending_revelations}

    # Prefer rooms not yet visited by this character; room IDs come from the
    # sanitized location projection, not raw game state.
    visited = set(context.visited_room_ids)
    candidates = [room_id for room_id in context.adjacent_room_ids if room_id not in visited]
    if not candidates:
        previous_room = context.room_visit_path[-2] if len(context.room_visit_path) > 1 else None
        candidates = [room_id for room_id in context.adjacent_room_ids if room_id != previous_room]
    if not candidates:
        candidates = context.adjacent_room_ids

    # Stable ordering makes exploration/replay independent of process hash seeds.
    return sorted(candidates, key=str)[0] if candidates else None


def decide_action(projection: CharacterProjection) -> tuple[int, ActionDraft]:
    """
    Decide the best action for a character based on policy priorities.

    Returns (priority, ActionDraft) where lower priority = higher urgency.
    Policy priority order:
    1. Safety (if sanity < 30) - PRIORITY_SAFETY
    2. Rift Reduction (if rift with ally > 50) - PRIORITY_RIFT_REDUCTION
    3. Investigation for pending revelations in current room - PRIORITY_INVESTIGATION
    4. PC Communication (once between exploration actions) - PRIORITY_PC_COMMUNICATION
    5. Investigation for pending revelations (not in current room, so move) - PRIORITY_INVESTIGATION
    6. Move to adjacent unexplored room - PRIORITY_INVESTIGATION
    7. NPC Communication if no other priority
    8. Rest - PRIORITY_REST
    """
    context = build_action_context(projection)
    seed = _get_projection_hash(projection)

    # PRIORITY 1: Safety - if sanity < 30, prioritize moving to safe room
    if context.sanity_value < 30:
        safe_rooms = []
        for room_id in context.adjacent_room_ids:
            safe_rooms.append(room_id)
        if safe_rooms:
            target_room = _deterministic_choice(safe_rooms, f"{seed}:safety")
            return PRIORITY_SAFETY, ActionDraft(
                action_type=ActionType.MOVE,
                actor_id=context.character_id,
                target_id=target_room,
                elaboration="Seek safety in adjacent room",
                parameters={},
            )

    # PRIORITY 3: Rift Reduction - if rift with ally > 50 (HOSTILE/DISTANT), communicate
    for target_id, rift_level in context.rift_levels.items():
        if rift_level in (RiftLevel.DISTANT, RiftLevel.HOSTILE):
            for char in context.visible_characters:
                if char.character_id == target_id:
                    return PRIORITY_RIFT_REDUCTION, ActionDraft(
                        action_type=ActionType.TALK,
                        actor_id=context.character_id,
                        target_id=target_id,
                        elaboration=f"Mend rift with {char.name}",
                        parameters={"topic": "reconcile"},
                    )

    # PRIORITY 4: Investigation for pending revelations in current room
    if _has_pending_revelation_in_room(context):
        for pending in context.pending_revelations:
            fact_id = pending["fact_id"]
            for prop in context.visible_props:
                if fact_id in prop.lore_fact_ids:
                    return PRIORITY_INVESTIGATION, ActionDraft(
                        action_type=ActionType.EXAMINE,
                        actor_id=context.character_id,
                        target_id=prop.prop_id,
                        elaboration=f"Examine the {prop.name} for {pending['title']}",
                        parameters={"focus": "detail"},
                    )

    last_action = context.action_history[-1] if context.action_history else {}
    last_action_type = last_action.get("action_type")
    # NPC dialogue must be secondary to investigation and occur at most once
    # before the Keeper resumes moving through the map.
    npc_talked_recently = (
        last_action_type == "talk"
        and projection.round_number - last_action.get("round_number", projection.round_number) <= 1
    )
    if context.visible_npcs and not npc_talked_recently:
        npc = _deterministic_choice(context.visible_npcs, f"{seed}:npc")
        return PRIORITY_NPC_COMMUNICATION, ActionDraft(
            action_type=ActionType.TALK,
            actor_id=context.character_id,
            target_id=npc.character_id,
            elaboration=f"Talk to {npc.name}",
            parameters={"topic": "investigation"},
        )

    # PRIORITY 4: Communicate once with a nearby PC, then move on to exploration.
    pc_talked_recently = (
        last_action_type == "talk"
        and projection.round_number - last_action.get("round_number", projection.round_number) <= 1
    )
    if context.visible_characters and not pc_talked_recently:
        other_pc = _deterministic_choice(context.visible_characters, f"{seed}:pc_talk")
        return PRIORITY_PC_COMMUNICATION, ActionDraft(
            action_type=ActionType.TALK,
            actor_id=context.character_id,
            target_id=other_pc.character_id,
            elaboration=f"Talk to {other_pc.name}",
            parameters={"topic": "investigation"},
        )

    # PRIORITY 6: Investigation for pending revelations (not in current room, so move)
    # Try to move toward rooms that have props with pending revelations
    if context.pending_revelations and context.activity_points > 0 and context.adjacent_room_ids:
        target_room = _choose_room_for_pending_revelations(context, seed)
        if target_room:
            return PRIORITY_INVESTIGATION, ActionDraft(
                action_type=ActionType.MOVE,
                actor_id=context.character_id,
                target_id=target_room,
                elaboration="Move toward room with clues",
                parameters={},
            )
        # Fallback: random adjacent room
        target_room = _deterministic_choice(context.adjacent_room_ids, f"{seed}:move")
        return PRIORITY_INVESTIGATION, ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=context.character_id,
            target_id=target_room,
            elaboration="Explore adjacent room for clues",
            parameters={},
        )

    # PRIORITY 7: Move to adjacent unexplored room (if activity points > 0)
    # Also consider moving toward other PCs for potential communication
    if context.activity_points > 0 and context.adjacent_room_ids:
        # Prefer unvisited rooms so exploration eventually covers the map.
        unvisited = [
            room_id
            for room_id in context.adjacent_room_ids
            if room_id not in context.visited_room_ids
        ]
        previous_room = context.room_visit_path[-2] if len(context.room_visit_path) > 1 else None
        candidates = unvisited or [
            room_id for room_id in context.adjacent_room_ids if room_id != previous_room
        ]
        candidates = candidates or context.adjacent_room_ids
        target_room = sorted(candidates, key=str)[0]
        return PRIORITY_INVESTIGATION, ActionDraft(
            action_type=ActionType.MOVE,
            actor_id=context.character_id,
            target_id=target_room,
            elaboration="Explore adjacent room",
            parameters={},
        )

    # PRIORITY 8: Rest - if activity_points == 0 or no other actions available
    return PRIORITY_REST, ActionDraft(
        action_type=ActionType.EXAMINE,
        actor_id=context.character_id,
        target_id=context.current_room_id,
        elaboration="Rest and observe surroundings",
        parameters={"focus": "rest"},
    )


def resolve_intent(projection: CharacterProjection) -> ActionDraft:
    """
    Main entry point: resolve a CharacterProjection into an ActionDraft.

    Deterministic: same projection always yields same ActionDraft.
    Uses hash of projection state for tiebreaking when multiple options exist.
    """
    _, action = decide_action(projection)
    return action


# =============================================================================
# Alternative Action Creation (for completeness - handles all action types)
# =============================================================================


def create_move_action(
    actor_id: CharacterId,
    target_room_id: RoomId,
    elaboration: str = "",
) -> ActionDraft:
    """Create a MOVE action draft."""
    return ActionDraft(
        action_type=ActionType.MOVE,
        actor_id=actor_id,
        target_id=target_room_id,
        elaboration=elaboration or f"Move to {target_room_id}",
        parameters={},
    )


def create_examine_action(
    actor_id: CharacterId,
    target_id: PropId | RoomId,
    elaboration: str = "",
    focus: str = "general",
) -> ActionDraft:
    """Create an EXAMINE action draft."""
    return ActionDraft(
        action_type=ActionType.EXAMINE,
        actor_id=actor_id,
        target_id=target_id,
        elaboration=elaboration or f"Examine {target_id}",
        parameters={"focus": focus},
    )


def create_talk_action(
    actor_id: CharacterId,
    target_id: CharacterId,
    elaboration: str = "",
    topic: str = "general",
) -> ActionDraft:
    """Create a TALK action draft."""
    return ActionDraft(
        action_type=ActionType.TALK,
        actor_id=actor_id,
        target_id=target_id,
        elaboration=elaboration or f"Talk to {target_id}",
        parameters={"topic": topic},
    )


def create_use_action(
    actor_id: CharacterId,
    target_id: PropId,
    elaboration: str = "",
    method: str = "activate",
) -> ActionDraft:
    """Create a USE action draft."""
    return ActionDraft(
        action_type=ActionType.USE,
        actor_id=actor_id,
        target_id=target_id,
        elaboration=elaboration or f"Use {target_id}",
        parameters={"method": method},
    )


def create_shout_action(
    actor_id: CharacterId,
    message: str,
    elaboration: str = "",
) -> ActionDraft:
    """Create a SHOUT action draft."""
    return ActionDraft(
        action_type=ActionType.SHOUT,
        actor_id=actor_id,
        target_id=None,
        elaboration=elaboration or f"Shout: {message}",
        parameters={"message": message},
    )


def create_phone_action(
    actor_id: CharacterId,
    target_id: CharacterId,
    message: str,
    elaboration: str = "",
) -> ActionDraft:
    """Create a PHONE action draft."""
    return ActionDraft(
        action_type=ActionType.PHONE,
        actor_id=actor_id,
        target_id=target_id,
        elaboration=elaboration or f"Call {target_id}: {message}",
        parameters={"message": message},
    )


def create_share_action(
    actor_id: CharacterId,
    target_id: CharacterId,
    lore_fact_ids: list[str],
    elaboration: str = "",
    insist: bool = False,
) -> ActionDraft:
    """Create a SHARE action draft."""
    return ActionDraft(
        action_type=ActionType.SHARE,
        actor_id=actor_id,
        target_id=target_id,
        elaboration=elaboration or f"Share knowledge with {target_id}",
        parameters={"lore_fact_ids": lore_fact_ids, "insist": insist},
    )


def create_hotel_action(
    action_type: ActionType,
    actor_id: CharacterId,
    target_id: CharacterId | RoomId | str,
    elaboration: str = "",
    **parameters,
) -> ActionDraft:
    """Create a hotel action draft (WHISPER, SHOW_THING, LOCK_DOOR, CORRUPT_ECHO)."""
    return ActionDraft(
        action_type=action_type,
        actor_id=actor_id,
        target_id=target_id,
        elaboration=elaboration,
        parameters=parameters,
    )
