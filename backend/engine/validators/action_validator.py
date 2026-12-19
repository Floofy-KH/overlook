"""Action validation for the Nightshift engine.

Validates ActionDraft -> ValidatedAction | list[EngineError].
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from ..models import (
    ActionDraft,
    ActionType,
    CharacterId,
    EngineError,
    GameState,
    JournalId,
    LoreFactId,
    NPCId,
    PreconditionError,
    Prop,
    PropId,
    PropType,
    RoomId,
    ValidatedCorruptEchoAction,
    ValidatedExamineAction,
    ValidatedIntercomAction,
    ValidatedLockDoorAction,
    ValidatedMoveAction,
    ValidatedPhoneAction,
    ValidatedReadJournalAction,
    ValidatedShareAction,
    ValidatedShoutAction,
    ValidatedShowThingAction,
    ValidatedTalkAction,
    ValidatedUseAction,
    ValidatedWhisperAction,
    ValidationError,
    ZoneId,
)
from ..models.actions import AnyValidatedAction
from ..rules.communication import get_intercom_status, get_phone_line_status
from ..rules.hotel_economy import can_spend_activity_points
from .preconditions import (
    check_communication_preconditions,
    check_examine_preconditions,
    check_movement_preconditions,
    check_read_journal_preconditions,
    check_share_preconditions,
    check_use_preconditions,
)


def is_world_precondition_failure(errors: list[EngineError]) -> bool:
    """Return whether validation errors describe a blocked attempt, not bad references."""
    invalid_reference_codes = {
        "target_not_found",
        "zone_not_found",
        "invalid_target_room",
        "invalid_current_room",
        "prop_not_found",
        "entry_not_found",
    }
    return bool(errors) and all(
        isinstance(error, PreconditionError) and error.precondition not in invalid_reference_codes
        for error in errors
    )


def validate_action(draft: ActionDraft, state: GameState) -> AnyValidatedAction | list[EngineError]:
    """
    Validate an action draft against current game state.

    Returns a ValidatedAction if valid, or a list of EngineError if invalid.
    Dispatches to action-specific validators.
    """
    errors = _validate_basic_structure(draft, state)
    if errors:
        return errors

    actor = state.get_character(draft.actor_id)
    if not actor:
        return [ValidationError(f"Actor {draft.actor_id} not found", "actor_id", draft.actor_id)]

    # Gateway fallback represents an unresolvable proposal without changing state.
    if draft.action_type == ActionType.FAILED_ATTEMPT:
        return [ValidationError("Failed-attempt actions are gateway-only", "action_type")]

    # Dispatch to action-specific validator
    if draft.action_type == ActionType.MOVE:
        return _validate_move(draft, state, actor)
    elif draft.action_type == ActionType.EXAMINE:
        return _validate_examine(draft, state, actor)
    elif draft.action_type == ActionType.READ_JOURNAL:
        return _validate_read_journal(draft, state, actor)
    elif draft.action_type == ActionType.TALK:
        return _validate_talk(draft, state, actor)
    elif draft.action_type == ActionType.SHOUT:
        return _validate_shout(draft, state, actor)
    elif draft.action_type == ActionType.PHONE:
        return _validate_phone(draft, state, actor)
    elif draft.action_type == ActionType.INTERCOM:
        return _validate_intercom(draft, state, actor)
    elif draft.action_type == ActionType.SHARE:
        return _validate_share(draft, state, actor)
    elif draft.action_type == ActionType.USE:
        return _validate_use(draft, state, actor)
    elif draft.action_type == ActionType.WHISPER:
        return _validate_whisper(draft, state, actor)
    elif draft.action_type == ActionType.SHOW_THING:
        return _validate_show_thing(draft, state, actor)
    elif draft.action_type == ActionType.LOCK_DOOR:
        return _validate_lock_door(draft, state, actor)
    elif draft.action_type == ActionType.CORRUPT_ECHO:
        return _validate_corrupt_echo(draft, state, actor)

    return [
        ValidationError(
            f"Unknown action type: {draft.action_type}", "action_type", draft.action_type
        )
    ]


def _validate_basic_structure(draft: ActionDraft, state: GameState) -> list[EngineError]:
    """Basic structural validation."""
    errors = []

    if not draft.actor_id:
        errors.append(ValidationError("Actor ID is required", "actor_id", draft.actor_id))

    if draft.action_type in (
        ActionType.MOVE,
        ActionType.EXAMINE,
        ActionType.USE,
        ActionType.TALK,
        ActionType.PHONE,
        ActionType.INTERCOM,
        ActionType.SHARE,
        ActionType.READ_JOURNAL,
        ActionType.WHISPER,
        ActionType.SHOW_THING,
        ActionType.LOCK_DOOR,
        ActionType.CORRUPT_ECHO,
    ):
        if not draft.target_id:
            errors.append(
                ValidationError(
                    f"Target ID required for {draft.action_type}", "target_id", draft.target_id
                )
            )

    return errors


def _validate_move(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedMoveAction | list[EngineError]:
    """Validate move action."""
    target_room_id = draft.target_id
    if not isinstance(target_room_id, str):
        target_room_id = str(target_room_id)
    target_room_id = RoomId(target_room_id)

    # Check preconditions
    precond_errors = check_movement_preconditions(actor, target_room_id, state)
    if precond_errors:
        return precond_errors

    # Check if destination room exists
    dest_room = state.get_room(target_room_id)
    if not dest_room:
        return [
            ValidationError(
                f"Destination room {target_room_id} not found", "target_id", target_room_id
            )
        ]

    # Check if room is locked
    if dest_room.is_locked:
        return [
            PreconditionError(
                f"Room {dest_room.name} is locked: {dest_room.lock_description}",
                "room_locked",
                {"room_id": str(target_room_id), "description": dest_room.lock_description},
            )
        ]

    # Get source room
    source_room = state.get_room(actor.location.room_id)
    if not source_room:
        return [
            ValidationError("Actor not in a valid room", "actor_location", actor.location.room_id)
        ]

    # Determine if moving via zone
    via_zone = None
    if target_room_id not in source_room.connected_room_ids.values():
        # Check if connected via zone
        if actor.location.zone_id != dest_room.zone_id:
            # Need to check zone connectivity
            source_zone = state.get_zone(actor.location.zone_id)
            dest_zone = state.get_zone(dest_room.zone_id)
            if source_zone and dest_zone and dest_zone.zone_id in source_zone.connected_zone_ids:
                via_zone = dest_zone.zone_id
            else:
                return [
                    PreconditionError(
                        f"Cannot reach {dest_room.name} from current location",
                        "not_adjacent",
                        {"from_room": str(actor.location.room_id), "to_room": str(target_room_id)},
                    )
                ]
        else:
            # Same zone but not directly connected
            return [
                PreconditionError(
                    f"Room {dest_room.name} is not adjacent to current room",
                    "not_adjacent",
                    {"from_room": str(actor.location.room_id), "to_room": str(target_room_id)},
                )
            ]

    return ValidatedMoveAction(
        action_type=ActionType.MOVE,
        actor_id=draft.actor_id,
        target_id=target_room_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        from_room=actor.location.room_id,
        via_zone=via_zone,
        path_valid=True,
        validation_notes=[],
        estimated_costs={},
    )


def _validate_examine(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedExamineAction | list[EngineError]:
    """Validate examine action."""
    target_id = draft.target_id

    precond_errors = check_examine_preconditions(actor, target_id, state)
    if precond_errors:
        return precond_errors

    accessible = True
    lore_facts_revealed = []

    # Resolve scenario-defined props and rooms by ID, not by naming convention.
    target_id_str = str(target_id)
    prop_id = PropId(target_id_str)
    prop = state.get_prop(prop_id)
    if prop is not None:
        # Check if prop is in current room or carried
        if prop.room_id != actor.location.room_id and prop.carrier_id != actor.character_id:
            accessible = False
            return [
                PreconditionError(
                    f"Cannot examine {prop.name} - not in current room or inventory",
                    "prop_not_accessible",
                    {
                        "prop_id": str(prop_id),
                        "prop_location": str(prop.room_id) if prop.room_id else "carried",
                    },
                )
            ]

        lore_facts_revealed = prop.lore_fact_ids
    else:
        room_id = RoomId(target_id_str)
        room = state.get_room(room_id)
        if room is None:
            return [
                ValidationError(f"Examinable target {target_id} not found", "target_id", target_id)
            ]
        if room_id != actor.location.room_id:
            accessible = False
            return [
                PreconditionError(
                    f"Cannot examine room {room_id} - not in current room",
                    "room_not_accessible",
                    {"target_room": str(room_id), "current_room": str(actor.location.room_id)},
                )
            ]

    return ValidatedExamineAction(
        action_type=ActionType.EXAMINE,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        accessible=accessible,
        lore_facts_revealed=lore_facts_revealed,
        validation_notes=[],
        estimated_costs={},
    )


def _validate_read_journal(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedReadJournalAction | list[EngineError]:
    """Validate read journal action."""
    entry_id = str(draft.target_id)

    precond_errors = check_read_journal_preconditions(actor, entry_id, state)
    if precond_errors:
        return precond_errors

    entry = state.all_journal_entries.get(JournalId(entry_id))
    if not entry:
        return [ValidationError(f"Journal entry {entry_id} not found", "target_id", entry_id)]

    # Determine knowledge gained
    knowledge_gained = []
    false_beliefs_gained = []

    for fact_id in entry.lore_fact_ids:
        knowledge_gained.append(fact_id)

    for belief in entry.false_beliefs_referenced:
        false_beliefs_gained.append(belief)

    return ValidatedReadJournalAction(
        action_type=ActionType.READ_JOURNAL,
        actor_id=draft.actor_id,
        target_id=entry_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        entry_exists=True,
        author_id=entry.author_id,
        knowledge_gained=knowledge_gained,
        false_beliefs_gained=false_beliefs_gained,
        validation_notes=[],
        estimated_costs={"sanity": 0},  # Reading journals has no base sanity cost
    )


def _validate_talk(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedTalkAction | list[EngineError]:
    """Validate talk action."""
    target_id = draft.target_id
    if not isinstance(target_id, str):
        target_id = str(target_id)
    target_id = CharacterId(target_id)

    precond_errors = check_communication_preconditions(actor, target_id, state, "talk")
    if precond_errors:
        return precond_errors

    target = state.get_character(target_id)
    if not target:
        return [ValidationError(f"Target character {target_id} not found", "target_id", target_id)]

    # Check if in same room
    if target.location.room_id != actor.location.room_id:
        return [
            PreconditionError(
                f"Cannot talk to {target.name} - not in same room",
                "not_same_room",
                {
                    "actor_room": str(actor.location.room_id),
                    "target_room": str(target.location.room_id),
                },
            )
        ]

    # Determine what knowledge can be shared
    knowledge_shared = []
    for fact_id in actor.knowledge.known_lore_facts:
        if fact_id not in target.knowledge.known_lore_facts:
            knowledge_shared.append(fact_id)

    return ValidatedTalkAction(
        action_type=ActionType.TALK,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        same_room=True,
        knowledge_shared=knowledge_shared,
        validation_notes=[],
        estimated_costs={"sanity": 0, "rift": 0},
    )


def _validate_shout(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedShoutAction | list[EngineError]:
    """Validate shout action."""
    message = draft.parameters.get("message", draft.elaboration)
    if not message:
        return [ValidationError("Shout requires a message", "parameters.message", "")]

    # Determine who hears it (characters in adjacent rooms)
    current_room = state.get_room(actor.location.room_id)
    if not current_room:
        return [
            ValidationError("Actor not in a valid room", "actor_location", actor.location.room_id)
        ]

    heard_by = []
    line_degraded = state.storm.current_stage >= 2  # Storm stage 2+ degrades communication

    # Check current room
    for char in state.get_characters_in_room(actor.location.room_id):
        if char.character_id != actor.character_id:
            heard_by.append(char.character_id)

    # Check adjacent rooms
    for adj_room_id in current_room.connected_room_ids.values():
        adj_room = state.get_room(adj_room_id)
        if adj_room:
            for char in state.get_characters_in_room(adj_room_id):
                if char.character_id != actor.character_id:
                    heard_by.append(char.character_id)

    return ValidatedShoutAction(
        action_type=ActionType.SHOUT,
        actor_id=draft.actor_id,
        target_id=None,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        message=message,
        heard_by=heard_by,
        line_degraded=line_degraded,
        validation_notes=["Shout heard in current room and adjacent rooms"]
        if heard_by
        else ["No one heard the shout"],
        estimated_costs={"sanity": 0, "rift": 0},
    )


def _validate_phone(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedPhoneAction | list[EngineError]:
    """Validate phone action."""
    target_id = draft.target_id
    if not isinstance(target_id, str):
        target_id = str(target_id)
    target_id = CharacterId(target_id)

    message = draft.parameters.get("message", draft.elaboration)
    if not message:
        return [ValidationError("Phone call requires a message", "parameters.message", "")]

    precond_errors = check_communication_preconditions(actor, target_id, state, "phone")
    if precond_errors:
        return precond_errors

    target = state.get_character(target_id)
    if not target:
        return [ValidationError(f"Target character {target_id} not found", "target_id", target_id)]

    # Check phone line status
    line_status = get_phone_line_status(state)
    actor_room = state.get_room(actor.location.room_id)
    target_room = state.get_room(target.location.room_id)
    actor_has_phone = bool(
        actor_room
        and any(
            prop.prop_type == PropType.PHONE for prop in state.get_props_in_room(actor_room.room_id)
        )
    )
    target_has_phone = bool(
        target_room
        and any(
            prop.prop_type == PropType.PHONE
            for prop in state.get_props_in_room(target_room.room_id)
        )
    )
    failure_reason = None
    if not line_status["functional"]:
        failure_reason = "phone_lines_down"
    elif not actor_has_phone:
        failure_reason = "no_phone"
    elif not target_has_phone:
        failure_reason = "target_no_phone"
    line_cut = failure_reason is not None

    return ValidatedPhoneAction(
        action_type=ActionType.PHONE,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        message=message,
        line_cut=line_cut,
        failure_reason=failure_reason,
        system_functional=line_status["functional"],
        validation_notes=(
            [*line_status["notes"], f"Call could not connect: {failure_reason}"]
            if failure_reason
            else line_status["notes"]
        ),
        estimated_costs={"sanity": 0, "rift": 0},
    )


def _validate_intercom(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedIntercomAction | list[EngineError]:
    """Validate intercom action."""
    zone_id = draft.target_id
    if not isinstance(zone_id, str):
        zone_id = str(zone_id)
    zone_id = ZoneId(zone_id)

    message = draft.parameters.get("message", draft.elaboration)
    if not message:
        return [ValidationError("Intercom requires a message", "parameters.message", "")]

    # Check if intercom is available in current room
    current_room = state.get_room(actor.location.room_id)
    if not current_room:
        return [
            ValidationError("Actor not in a valid room", "actor_location", actor.location.room_id)
        ]

    # Find intercom prop in room
    has_intercom = False
    for prop in state.get_props_in_room(current_room.room_id):
        if prop.prop_type.value == "intercom":
            has_intercom = True
            break

    if not has_intercom:
        return [
            PreconditionError(
                "No intercom in current room", "no_intercom", {"room_id": str(current_room.room_id)}
            )
        ]

    # Check intercom system status
    intercom_status = get_intercom_status(state, zone_id)
    system_degraded = not intercom_status["functional"]

    # Determine who hears it
    heard_by = []
    if not system_degraded:
        zone = state.get_zone(zone_id)
        if zone:
            for char in state.get_characters_in_zone(zone_id):
                if char.character_id != actor.character_id:
                    heard_by.append(char.character_id)

    return ValidatedIntercomAction(
        action_type=ActionType.INTERCOM,
        actor_id=draft.actor_id,
        target_id=zone_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        message=message,
        heard_by=heard_by,
        system_degraded=system_degraded,
        validation_notes=intercom_status["notes"],
        estimated_costs={"sanity": 0, "rift": 0},
    )


def _validate_share(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedShareAction | list[EngineError]:
    """Validate share action."""
    target_id = draft.target_id
    if not isinstance(target_id, str):
        target_id = str(target_id)
    target_id = CharacterId(target_id)

    lore_fact_ids = draft.parameters.get("lore_fact_ids", [])
    if not lore_fact_ids:
        return [
            ValidationError(
                "Share requires lore_fact_ids parameter", "parameters.lore_fact_ids", lore_fact_ids
            )
        ]

    precond_errors = check_share_preconditions(actor, target_id, lore_fact_ids, state)
    if precond_errors:
        return precond_errors

    target = state.get_character(target_id)
    if not target:
        return [ValidationError(f"Target character {target_id} not found", "target_id", target_id)]

    # Check if in same room
    if target.location.room_id != actor.location.room_id:
        return [
            PreconditionError(
                f"Cannot share with {target.name} - not in same room",
                "not_same_room",
                {
                    "actor_room": str(actor.location.room_id),
                    "target_room": str(target.location.room_id),
                },
            )
        ]

    # Determine which facts actor actually knows
    known_facts = [fid for fid in lore_fact_ids if fid in actor.knowledge.known_lore_facts]

    # Target believes based on trust
    rift = actor.rift.get(target_id, 50)
    target_believes = rift < 60  # Trust threshold

    return ValidatedShareAction(
        action_type=ActionType.SHARE,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        lore_fact_ids=known_facts,
        target_believes=target_believes,
        validation_notes=[],
        estimated_costs={"sanity": 0, "rift": 0 if target_believes else 10},
    )


def _validate_use(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedUseAction | list[EngineError]:
    """Validate use action."""
    target_id = draft.target_id
    if not isinstance(target_id, str):
        target_id = str(target_id)
    target_id = PropId(target_id)

    precond_errors = check_use_preconditions(actor, target_id, state)
    if precond_errors:
        return precond_errors

    prop = state.get_prop(target_id)
    if not prop:
        return [ValidationError(f"Prop {target_id} not found", "target_id", target_id)]

    # Check if prop is accessible
    if prop.room_id != actor.location.room_id and prop.carrier_id != actor.character_id:
        return [
            PreconditionError(
                f"Cannot use {prop.name} - not accessible",
                "prop_not_accessible",
                {"prop_id": str(target_id)},
            )
        ]

    # Determine effect based on prop type
    effect = _get_prop_effect(prop)
    consumes_use = (
        prop.is_consumable and prop.uses_remaining is not None and prop.uses_remaining > 0
    )

    return ValidatedUseAction(
        action_type=ActionType.USE,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        prop_type=prop.prop_type,
        effect=effect,
        consumes_use=consumes_use,
        validation_notes=[],
        estimated_costs={"sanity": 0, "rift": 0},
    )


def _get_prop_effect(prop: Prop) -> str:
    """Get the effect description for using a prop."""
    effects = {
        "generator": "Restores power to the zone",
        "radio": "Allows communication with outside (if lines functional)",
        "phone": "Allows phone calls (if lines functional)",
        "intercom": "Allows zone-wide announcements",
        "flashlight": "Illuminates dark rooms",
        "candle": "Provides minimal light",
        "matches": "Lights candles or other flammable items",
        "rope": "Allows climbing or binding",
        "crowbar": "Forces open locked doors or damaged barriers",
        "key": "Unlocks specific doors",
        "alcohol": "Temporarily reduces stress, may impair judgment",
        "pills": "Restores sanity or causes side effects",
        "food": "Reduces exhaustion",
        "tobacco": "Reduces stress slightly",
        "boiler": "Controls heating system",
        "furnace": "Controls heating system",
        "water_pump": "Controls water supply",
        "rowboat": "Allows lake travel (if accessible)",
        "door": "Opens/closes passage",
        "window": "Opens for view or escape",
        "mirror": "Reflects... things",
        "painting": "May reveal hidden details",
        "statue": "May be moved or hide something",
    }
    return effects.get(prop.prop_type.value, f"Uses {prop.name}")


def _validate_whisper(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedWhisperAction | list[EngineError]:
    """Validate hotel whisper action."""
    target_id = draft.target_id
    if not isinstance(target_id, str):
        target_id = str(target_id)
    target_id = CharacterId(target_id)

    content = draft.parameters.get("content", draft.elaboration)
    if not content:
        return [ValidationError("Whisper requires content", "parameters.content", "")]

    is_true = draft.parameters.get("is_true", False)
    related_lore_fact = draft.parameters.get("related_lore_fact")
    if related_lore_fact is not None:
        related_lore_fact = LoreFactId(str(related_lore_fact))

    # Check hotel activity points
    if not can_spend_activity_points(state, 1):
        return [
            PreconditionError(
                "Insufficient hotel activity points for whisper",
                "insufficient_activity_points",
                {"required": 1, "available": state.hotel.activity_points},
            )
        ]

    target = state.get_character(target_id)
    if not target:
        return [ValidationError(f"Target character {target_id} not found", "target_id", target_id)]

    return ValidatedWhisperAction(
        action_type=ActionType.WHISPER,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        content=content,
        is_true=is_true,
        related_lore_fact=related_lore_fact,
        activity_points_spent=1,
        validation_notes=[],
        estimated_costs={"activity_points": 1},
    )


def _validate_show_thing(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedShowThingAction | list[EngineError]:
    """Validate hotel show thing action."""
    target_id = draft.target_id
    if not isinstance(target_id, str):
        target_id = str(target_id)
    target_id = CharacterId(target_id)

    description = draft.parameters.get("description", draft.elaboration)
    if not description:
        return [ValidationError("Show thing requires description", "parameters.description", "")]

    is_real = draft.parameters.get("is_real", False)
    sanity_impact = draft.parameters.get("sanity_impact", 0)

    # Check hotel activity points
    if not can_spend_activity_points(state, 2):
        return [
            PreconditionError(
                "Insufficient hotel activity points for show thing",
                "insufficient_activity_points",
                {"required": 2, "available": state.hotel.activity_points},
            )
        ]

    target = state.get_character(target_id)
    if not target:
        return [ValidationError(f"Target character {target_id} not found", "target_id", target_id)]

    return ValidatedShowThingAction(
        action_type=ActionType.SHOW_THING,
        actor_id=draft.actor_id,
        target_id=target_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        description=description,
        is_real=is_real,
        sanity_impact=sanity_impact,
        activity_points_spent=2,
        validation_notes=[],
        estimated_costs={"activity_points": 2, "sanity": abs(sanity_impact)},
    )


def _validate_lock_door(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedLockDoorAction | list[EngineError]:
    """Validate hotel lock door action."""
    room_id = draft.target_id
    if not isinstance(room_id, str):
        room_id = str(room_id)
    room_id = RoomId(room_id)

    locked = draft.parameters.get("locked", True)
    door_description = draft.parameters.get("door_description", "")

    # Check hotel activity points
    if not can_spend_activity_points(state, 1):
        return [
            PreconditionError(
                "Insufficient hotel activity points for lock door",
                "insufficient_activity_points",
                {"required": 1, "available": state.hotel.activity_points},
            )
        ]

    room = state.get_room(room_id)
    if not room:
        return [ValidationError(f"Room {room_id} not found", "target_id", room_id)]

    return ValidatedLockDoorAction(
        action_type=ActionType.LOCK_DOOR,
        actor_id=draft.actor_id,
        target_id=room_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        locked=locked,
        door_description=door_description,
        activity_points_spent=1,
        validation_notes=[],
        estimated_costs={"activity_points": 1},
    )


def _validate_corrupt_echo(
    draft: ActionDraft, state: GameState, actor
) -> ValidatedCorruptEchoAction | list[EngineError]:
    """Validate hotel corrupt echo action."""
    npc_id = draft.target_id
    if not isinstance(npc_id, str):
        npc_id = str(npc_id)
    npc_id = NPCId(npc_id)

    new_mode = draft.parameters.get("new_mode")
    if not new_mode:
        return [
            ValidationError(
                "Corrupt echo requires new_mode parameter", "parameters.new_mode", new_mode
            )
        ]

    trigger = draft.parameters.get("trigger", "hotel_influence")

    # Check hotel activity points
    if not can_spend_activity_points(state, 3):
        return [
            PreconditionError(
                "Insufficient hotel activity points for corrupt echo",
                "insufficient_activity_points",
                {"required": 3, "available": state.hotel.activity_points},
            )
        ]

    # Validate NPC exists and is corruptible
    npc_sheet = state.npcs.get(npc_id)
    if not npc_sheet:
        return [ValidationError(f"NPC {npc_id} not found", "target_id", npc_id)]

    # Get old mode from hotel state
    old_mode = state.hotel.corrupted_echoes.get(npc_id, "residual")

    return ValidatedCorruptEchoAction(
        action_type=ActionType.CORRUPT_ECHO,
        actor_id=draft.actor_id,
        target_id=npc_id,
        elaboration=draft.elaboration,
        parameters=draft.parameters,
        old_mode=old_mode,
        new_mode=new_mode,
        trigger=trigger,
        activity_points_spent=3,
        validation_notes=[],
        estimated_costs={"activity_points": 3},
    )
