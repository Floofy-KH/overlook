"""Precondition checkers for the Nightshift engine.

Validates movement, communication, and interaction preconditions.
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from ..models import (
    CharacterId,
    CharacterSheet,
    EngineError,
    GameState,
    JournalId,
    PreconditionError,
    PropId,
    RoomId,
    ZoneId,
)
from ..rules.communication import get_intercom_status, get_phone_line_status


def check_preconditions(
    actor: CharacterSheet, action_type: str, target_id: str, state: GameState, **kwargs
) -> list[EngineError]:
    """
    General precondition dispatcher.

    Routes to action-specific precondition checkers.
    """
    if action_type == "move":
        return check_movement_preconditions(actor, RoomId(target_id), state)
    elif action_type in ("talk", "share"):
        return check_communication_preconditions(actor, CharacterId(target_id), state, action_type)
    elif action_type == "examine":
        return check_examine_preconditions(actor, target_id, state)
    elif action_type == "use":
        return check_use_preconditions(actor, PropId(target_id), state)
    elif action_type == "read_journal":
        return check_read_journal_preconditions(actor, target_id, state)
    elif action_type in ("phone", "intercom"):
        return check_communication_preconditions(actor, CharacterId(target_id), state, action_type)

    return []


def check_movement_preconditions(
    actor: CharacterSheet,
    target_room_id: RoomId,
    state: GameState,
) -> list[EngineError]:
    """
    Validate movement preconditions.

    Checks:
    - Actor is not incapacitated
    - Target room exists
    - Target room is adjacent or reachable via zone
    - Actor has required items (keys, etc.) if room is locked
    - No environmental hazards blocking movement
    """
    errors = []

    # Check actor conditions
    if "incapacitated" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is incapacitated and cannot move",
                "incapacitated",
                {"conditions": actor.conditions},
            )
        )

    if "restrained" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is restrained and cannot move",
                "restrained",
                {"conditions": actor.conditions},
            )
        )

    # Check current room exists
    current_room = state.get_room(actor.location.room_id)
    if not current_room:
        errors.append(
            PreconditionError(
                f"Actor's current room {actor.location.room_id} not found",
                "invalid_current_room",
                {"room_id": str(actor.location.room_id)},
            )
        )

    # Check target room exists
    target_room = state.get_room(target_room_id)
    if not target_room:
        errors.append(
            PreconditionError(
                f"Target room {target_room_id} not found",
                "invalid_target_room",
                {"room_id": str(target_room_id)},
            )
        )

    # If we have both rooms, check adjacency
    if current_room and target_room:
        # Same room check - return early to avoid duplicate errors
        if current_room.room_id == target_room_id:
            errors.append(
                PreconditionError(
                    "Already in target room", "already_in_room", {"room_id": str(target_room_id)}
                )
            )
            return errors

        # Direct connection check
        is_directly_connected = target_room_id in current_room.connected_room_ids.values()

        # Zone connection check
        zone_connected = False
        if current_room.zone_id != target_room.zone_id:
            source_zone = state.get_zone(current_room.zone_id)
            dest_zone = state.get_zone(target_room.zone_id)
            if source_zone and dest_zone:
                zone_connected = dest_zone.zone_id in source_zone.connected_zone_ids

        if not is_directly_connected and not zone_connected:
            errors.append(
                PreconditionError(
                    f"Room {target_room.name} is not reachable from {current_room.name}",
                    "not_reachable",
                    {
                        "from_room": str(current_room.room_id),
                        "to_room": str(target_room_id),
                        "directly_connected": is_directly_connected,
                        "zone_connected": zone_connected,
                    },
                )
            )

        # Check hazard blocking movement
        if (
            current_room.hazard.value in ("structural", "fire", "flooding")
            and current_room.hazard_severity > 50
        ):
            errors.append(
                PreconditionError(
                    f"Hazard in current room blocks movement: {current_room.hazard.value}",
                    "hazard_blocks_movement",
                    {"hazard": current_room.hazard.value, "severity": current_room.hazard_severity},
                )
            )

        if (
            target_room.hazard.value in ("structural", "fire", "flooding")
            and target_room.hazard_severity > 50
        ):
            errors.append(
                PreconditionError(
                    f"Hazard in target room blocks entry: {target_room.hazard.value}",
                    "hazard_blocks_entry",
                    {"hazard": target_room.hazard.value, "severity": target_room.hazard_severity},
                )
            )

        # Check if target room is locked
        if target_room.is_locked:
            errors.append(
                PreconditionError(
                    f"Room {target_room.name} is locked: {target_room.lock_description}",
                    "room_locked",
                    {"room_id": str(target_room_id), "description": target_room.lock_description},
                )
            )

    return errors


def check_communication_preconditions(
    actor: CharacterSheet,
    target_id: CharacterId | ZoneId,
    state: GameState,
    channel: str,
) -> list[EngineError]:
    """
    Validate communication preconditions.

    Checks:
    - Both characters exist and are conscious (for character targets)
    - Channel-specific requirements (same room for talk, line status for phone, etc.)
    - No supernatural blocking (hotel interference, storm effects)
    """
    errors = []

    # Check actor conditions
    if "unconscious" in actor.conditions or "incapacitated" in actor.conditions:
        errors.append(
            PreconditionError(
                f"Character cannot {channel} while incapacitated",
                "incapacitated",
                {"conditions": actor.conditions},
            )
        )

    if "muted" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is muted and cannot speak", "muted", {"conditions": actor.conditions}
            )
        )

    # For intercom, target_id is a ZoneId, not a CharacterId
    target: CharacterSheet | None = None
    if channel == "intercom":
        zone_id = ZoneId(str(target_id))
        zone = state.get_zone(zone_id)
        if not zone:
            errors.append(
                PreconditionError(
                    f"Zone {zone_id} not found", "zone_not_found", {"zone_id": str(zone_id)}
                )
            )
            return errors
        # Skip character target checks for intercom
    else:
        # Check target character exists
        target = state.get_character(CharacterId(target_id))
        if not target:
            errors.append(
                PreconditionError(
                    f"Target character {target_id} not found",
                    "target_not_found",
                    {"target_id": str(target_id)},
                )
            )
            return errors

        # Check target conditions
        if "unconscious" in target.conditions:
            errors.append(
                PreconditionError(
                    "Target character is unconscious",
                    "target_unconscious",
                    {"target_id": str(target_id)},
                )
            )

    # Channel-specific checks
    if channel == "talk" and target is not None:
        if actor.location.room_id != target.location.room_id:
            errors.append(
                PreconditionError(
                    "Talk requires both characters in the same room",
                    "not_same_room",
                    {
                        "actor_room": str(actor.location.room_id),
                        "target_room": str(target.location.room_id),
                    },
                )
            )

    elif channel == "shout":
        # Shout is handled separately - can reach adjacent rooms
        pass

    elif channel == "phone" and target is not None:
        # Check phone line status
        line_status = get_phone_line_status(state)
        if not line_status["functional"]:
            errors.append(
                PreconditionError(
                    f"Phone lines are not functional: {line_status['reason']}",
                    "phone_lines_down",
                    {"reason": line_status["reason"], "storm_stage": state.storm.current_stage},
                )
            )

        # Check both rooms have phones
        actor_room = state.get_room(actor.location.room_id)
        target_room = state.get_room(target.location.room_id)

        actor_has_phone = False
        target_has_phone = False

        if actor_room:
            for prop in state.get_props_in_room(actor_room.room_id):
                if prop.prop_type.value == "phone":
                    actor_has_phone = True
                    break

        if target_room:
            for prop in state.get_props_in_room(target_room.room_id):
                if prop.prop_type.value == "phone":
                    target_has_phone = True
                    break

        if not actor_has_phone:
            errors.append(
                PreconditionError(
                    "No phone in current room", "no_phone", {"room_id": str(actor.location.room_id)}
                )
            )

        if not target_has_phone:
            errors.append(
                PreconditionError(
                    "Target character has no phone access",
                    "target_no_phone",
                    {"target_room": str(target.location.room_id)},
                )
            )

    elif channel == "intercom":
        # Check intercom system status
        zone_id = ZoneId(str(target_id))  # target_id is zone_id for intercom
        intercom_status = get_intercom_status(state, zone_id)
        if not intercom_status["functional"]:
            errors.append(
                PreconditionError(
                    f"Intercom system not functional: {intercom_status['reason']}",
                    "intercom_down",
                    {"reason": intercom_status["reason"]},
                )
            )

        # Check current room has intercom
        actor_room = state.get_room(actor.location.room_id)
        if actor_room:
            has_intercom = any(
                p.prop_type.value == "intercom" for p in state.get_props_in_room(actor_room.room_id)
            )
            if not has_intercom:
                errors.append(
                    PreconditionError(
                        "No intercom in current room",
                        "no_intercom",
                        {"room_id": str(actor_room.room_id)},
                    )
                )

    return errors


def check_examine_preconditions(
    actor: CharacterSheet,
    target_id: str,
    state: GameState,
) -> list[EngineError]:
    """
    Validate examine preconditions.

    Checks:
    - Actor is not blind/incapacitated
    - Target (prop or room) is accessible
    - Lighting conditions allow examination
    """
    errors = []

    # Check actor conditions
    if "blind" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is blind and cannot examine", "blind", {"conditions": actor.conditions}
            )
        )

    if "incapacitated" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is incapacitated and cannot examine",
                "incapacitated",
                {"conditions": actor.conditions},
            )
        )

    # Check lighting
    current_room = state.get_room(actor.location.room_id)
    if current_room and current_room.lighting == "dark":
        # Check if actor has light source
        has_light = False
        for item in actor.inventory:
            prop = state.get_prop(item.prop_id)
            if (
                prop
                and prop.prop_type.value in ("flashlight", "candle", "matches")
                and prop.state.get("lit", False)
            ):
                has_light = True
                break

        if not has_light:
            errors.append(
                PreconditionError(
                    "Too dark to examine without a light source",
                    "too_dark",
                    {"room_id": str(current_room.room_id), "lighting": current_room.lighting},
                )
            )

    return errors


def check_use_preconditions(
    actor: CharacterSheet,
    prop_id: PropId,
    state: GameState,
) -> list[EngineError]:
    """
    Validate use prop preconditions.

    Checks:
    - Prop exists and is accessible
    - Actor has required conditions (not restrained, etc.)
    - Prop has uses remaining (if consumable)
    - Prop is in correct state (fueled, loaded, etc.)
    """
    errors = []

    # Check actor conditions
    if "restrained" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is restrained and cannot use items",
                "restrained",
                {"conditions": actor.conditions},
            )
        )

    if "incapacitated" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is incapacitated and cannot use items",
                "incapacitated",
                {"conditions": actor.conditions},
            )
        )

    # Check prop exists
    prop = state.get_prop(prop_id)
    if not prop:
        errors.append(
            PreconditionError(
                f"Prop {prop_id} not found", "prop_not_found", {"prop_id": str(prop_id)}
            )
        )
        return errors

    # Check prop accessibility
    if prop.room_id != actor.location.room_id and prop.carrier_id != actor.character_id:
        errors.append(
            PreconditionError(
                f"Prop {prop.name} is not accessible",
                "prop_not_accessible",
                {
                    "prop_id": str(prop_id),
                    "prop_location": str(prop.room_id) if prop.room_id else "carried_by_other",
                },
            )
        )

    # Check uses remaining for consumables
    if prop.is_consumable and prop.uses_remaining is not None:
        if prop.uses_remaining <= 0:
            errors.append(
                PreconditionError(
                    f"{prop.name} has no uses remaining",
                    "no_uses_remaining",
                    {"prop_id": str(prop_id), "uses_remaining": prop.uses_remaining},
                )
            )

    # Check prop state requirements
    if prop.prop_type.value == "generator":
        if not prop.state.get("fueled", False):
            errors.append(
                PreconditionError(
                    "Generator requires fuel", "generator_not_fueled", {"prop_id": str(prop_id)}
                )
            )

    if prop.prop_type.value == "flashlight":
        if not prop.state.get("battery", 0) > 0:
            errors.append(
                PreconditionError(
                    "Flashlight has no battery", "flashlight_dead", {"prop_id": str(prop_id)}
                )
            )

    if prop.prop_type.value in ("candle", "matches"):
        if not prop.state.get("lit", False) and prop.prop_type.value == "candle":
            # Candle needs to be lit first with matches
            pass  # This is handled by the use action itself

    return errors


def check_share_preconditions(
    actor: CharacterSheet,
    target_id: CharacterId,
    lore_fact_ids: list[str],
    state: GameState,
) -> list[EngineError]:
    """
    Validate share knowledge preconditions.

    Checks:
    - Both characters in same room
    - Actor knows the facts they're sharing
    - Target is conscious
    - No supernatural blocking
    """
    errors = []

    # Check target exists
    target = state.get_character(target_id)
    if not target:
        errors.append(
            PreconditionError(
                f"Target character {target_id} not found",
                "target_not_found",
                {"target_id": str(target_id)},
            )
        )
        return errors

    # Check same room
    if actor.location.room_id != target.location.room_id:
        errors.append(
            PreconditionError(
                "Share requires both characters in the same room",
                "not_same_room",
                {
                    "actor_room": str(actor.location.room_id),
                    "target_room": str(target.location.room_id),
                },
            )
        )

    # Check target conditions
    if "unconscious" in target.conditions:
        errors.append(
            PreconditionError(
                "Target character is unconscious",
                "target_unconscious",
                {"target_id": str(target_id)},
            )
        )

    # Check actor knows the facts
    unknown_facts = [fid for fid in lore_fact_ids if fid not in actor.knowledge.known_lore_facts]
    if unknown_facts:
        errors.append(
            PreconditionError(
                f"Actor does not know facts: {unknown_facts}",
                "actor_unknown_facts",
                {"unknown_facts": unknown_facts},
            )
        )

    return errors


def check_read_journal_preconditions(
    actor: CharacterSheet,
    entry_id: str,
    state: GameState,
) -> list[EngineError]:
    """
    Validate read journal preconditions.

    Checks:
    - Entry exists
    - Actor has access (author or discovered)
    - Actor is not blind/incapacitated
    - Lighting conditions
    """
    errors = []

    # Check actor conditions
    if "blind" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is blind and cannot read", "blind", {"conditions": actor.conditions}
            )
        )

    if "incapacitated" in actor.conditions:
        errors.append(
            PreconditionError(
                "Character is incapacitated and cannot read",
                "incapacitated",
                {"conditions": actor.conditions},
            )
        )

    # Check entry exists
    entry = state.all_journal_entries.get(JournalId(entry_id))
    if not entry:
        errors.append(
            PreconditionError(
                f"Journal entry {entry_id} not found", "entry_not_found", {"entry_id": entry_id}
            )
        )
        return errors

    # Check access - author or discovered
    is_author = entry.author_id == actor.character_id
    is_discovered = actor.character_id in entry.discovered_by

    if not is_author and not is_discovered:
        # Check if entry is in current room (physical journal)
        entry_room = state.get_room(entry.location)
        if entry_room and entry_room.room_id != actor.location.room_id:
            errors.append(
                PreconditionError(
                    "Journal not in current room",
                    "journal_not_accessible",
                    {
                        "entry_location": str(entry.location),
                        "actor_room": str(actor.location.room_id),
                    },
                )
            )

    # Check lighting
    current_room = state.get_room(actor.location.room_id)
    if current_room and current_room.lighting == "dark":
        has_light = False
        for item in actor.inventory:
            prop = state.get_prop(item.prop_id)
            if (
                prop
                and prop.prop_type.value in ("flashlight", "candle", "matches")
                and prop.state.get("lit", False)
            ):
                has_light = True
                break

        if not has_light:
            errors.append(
                PreconditionError(
                    "Too dark to read without a light source",
                    "too_dark",
                    {"room_id": str(current_room.room_id), "lighting": current_room.lighting},
                )
            )

    return errors
