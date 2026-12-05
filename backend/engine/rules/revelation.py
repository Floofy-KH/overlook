"""Revelation DAG evaluation for the Nightshift engine.

Handles revelation tier crossing, costs, and DAG evaluation.
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..models import (
    CharacterId,
    CharacterSheet,
    GameState,
    LoreFact,
    LoreFactId,
    LoreTier,
    RevelationDAG,
)
from ..models.lore import RevelationCondition


@dataclass(frozen=True, slots=True)
class RevelationResult:
    """Result of revelation evaluation."""

    newly_revealable: list[LoreFactId]
    tier_crossings: list[tuple[LoreTier, LoreTier]]  # (from_tier, to_tier)
    costs: dict[str, int]  # sanity, rift, etc.


def evaluate_revelations(
    character: CharacterSheet,
    state: GameState,
    trigger: str = "action",
    trigger_context: dict[str, Any] | None = None,
) -> RevelationResult:
    """
    Evaluate revelation DAG for a character given current state.

    Returns newly revealable facts and any tier crossings with costs.
    """
    if not state.revelation_dag:
        return RevelationResult([], [], {})

    known_facts = character.knowledge.known_lore_facts
    revealable = state.revelation_dag.get_revealable_facts(known_facts)

    # Filter by conditions
    newly_revealable = []
    for fact_id in revealable:
        fact = state.revelation_dag.nodes.get(fact_id)
        if fact and _check_revelation_conditions(fact, character, state, trigger, trigger_context):
            newly_revealable.append(fact_id)

    # Check for tier crossings
    tier_crossings = []
    for fact_id in newly_revealable:
        fact = state.revelation_dag.nodes[fact_id]
        current_max_tier = _get_max_revealed_tier(character)
        if fact.tier > current_max_tier:
            for t in range(current_max_tier + 1, fact.tier + 1):
                if t > 0:  # Skip TIER_-1 to TIER_0 transition
                    tier_crossings.append((LoreTier(t - 1), LoreTier(t)))

    # Calculate costs
    costs = _calculate_revelation_costs(newly_revealable, tier_crossings, state.revelation_dag)

    return RevelationResult(newly_revealable, tier_crossings, costs)


def _check_revelation_conditions(
    fact: LoreFact,
    character: CharacterSheet,
    state: GameState,
    trigger: str,
    trigger_context: dict | None,
) -> bool:
    """Check if all revelation conditions are met for a fact."""

    # Check location requirements
    if fact.location_requirements:
        current_room = state.get_room(character.location.room_id)
        if not current_room or current_room.room_id not in fact.location_requirements:
            current_zone = state.get_zone(character.location.zone_id)
            if not current_zone or current_zone.zone_id not in fact.location_requirements:
                return False

    # Check action triggers
    if fact.action_triggers and trigger not in fact.action_triggers:
        # Allow if trigger is "auto" or no specific trigger required
        if "auto" not in fact.action_triggers:
            return False

    # Check time requirements
    if fact.time_requirements:
        if "night" in fact.time_requirements:
            if state.night < fact.time_requirements["night"]:
                return False
        if "storm_stage" in fact.time_requirements:
            if state.storm.current_stage < fact.time_requirements["storm_stage"]:
                return False

    # Check hotel activity requirement
    if fact.hotel_activity_requirement > 0:
        zone = state.get_zone(character.location.zone_id)
        if zone:
            activity = state.hotel.activity_level_by_zone.get(zone.zone_id, 0)
            if activity < fact.hotel_activity_requirement:
                return False

    # Check witness requirements
    if fact.witness_requirements:
        # Check if required NPCs/characters are present
        current_room = state.get_room(character.location.room_id)
        if current_room:
            chars_in_room = state.get_characters_in_room(current_room.room_id)
            char_names = {c.name for c in chars_in_room}
            for witness in fact.witness_requirements:
                if witness not in char_names:
                    return False

    # Custom condition evaluation (for complex conditions)
    # This would integrate with RevelationCondition objects
    return True


def _get_max_revealed_tier(character: CharacterSheet) -> int:
    """Get the highest tier the character has crossed."""
    max_tier = -1
    for tier_str, crossed in character.knowledge.revealed_tiers.items():
        if crossed:
            tier_val = int(tier_str) if isinstance(tier_str, str) else tier_str
            max_tier = max(max_tier, tier_val)
    return max_tier


def _get_next_tier_to_cross(character: CharacterSheet) -> int:
    """Get the next tier index the character would cross (0-3)."""
    max_tier = _get_max_revealed_tier(character)
    return max_tier + 1


def _calculate_revelation_costs(
    fact_ids: list[LoreFactId],
    tier_crossings: list[tuple[LoreTier, LoreTier]],
    dag: RevelationDAG,
) -> dict[str, int]:
    """Calculate total costs for revelations and tier crossings."""
    costs = {"sanity": 0, "rift": 0}

    # Sanity and rift costs from facts
    for fact_id in fact_ids:
        fact = dag.nodes.get(fact_id)
        if fact:
            costs["sanity"] += fact.sanity_cost
            costs["rift"] += fact.rift_cost

    # Tier crossing costs
    for from_tier, to_tier in tier_crossings:
        crossing_cost = dag.get_tier_crossing_cost(from_tier, to_tier)
        if crossing_cost:
            costs["sanity"] += crossing_cost.base_sanity_cost
            costs["rift"] += crossing_cost.base_rift_cost

    return costs


def get_revealable_facts(
    character: CharacterSheet,
    state: GameState,
) -> list[LoreFactId]:
    """Get facts that can be revealed to a character right now."""
    if not state.revelation_dag:
        return []

    known_facts = character.knowledge.known_lore_facts
    revealable = state.revelation_dag.get_revealable_facts(known_facts)

    # Filter by conditions - check both "auto" and "examine" triggers since
    # most investigation facts are triggered by examine action
    result = []
    for fact_id in revealable:
        fact = state.revelation_dag.nodes.get(fact_id)
        if fact:
            # Check if conditions met for "auto" or "examine" trigger
            if _check_revelation_conditions(
                fact, character, state, "auto", None
            ) or _check_revelation_conditions(fact, character, state, "examine", None):
                result.append(fact_id)

    return result


def check_tier_crossing(
    character: CharacterSheet,
    new_fact_tier: LoreTier,
) -> list[tuple[LoreTier, LoreTier]]:
    """Check if learning a fact of a given tier triggers tier crossings."""
    current_max = _get_max_revealed_tier(character)
    crossings = []

    if new_fact_tier > current_max:
        for t in range(current_max + 1, new_fact_tier + 1):
            if t > 0:
                crossings.append((LoreTier(t - 1), LoreTier(t)))

    return crossings


def apply_tier_crossing_cost(
    character: CharacterSheet,
    from_tier: LoreTier,
    to_tier: LoreTier,
    dag: RevelationDAG,
) -> tuple[int, int]:
    """
    Apply tier crossing costs to a character.

    Returns (sanity_cost, rift_cost).
    """
    crossing_cost = dag.get_tier_crossing_cost(from_tier, to_tier)
    if not crossing_cost:
        return (0, 0)

    return (crossing_cost.base_sanity_cost, crossing_cost.base_rift_cost)


def evaluate_custom_conditions(
    conditions: list[RevelationCondition],
    state: GameState,
    character_id: str,
) -> bool:
    """Evaluate a list of custom revelation conditions."""
    for condition in conditions:
        if not _evaluate_condition(condition, state, character_id):
            return False
    return True


def _evaluate_condition(
    condition: RevelationCondition,
    state: GameState,
    character_id: str,
) -> bool:
    """Evaluate a single revelation condition."""
    # Navigate to the value in state using fact_path
    # fact_path format: "storm.current_stage", "character.knowledge.known_lore_facts", etc.
    value = _get_state_value(state, condition.fact_path, character_id)

    if value is None:
        return False

    op = condition.operator
    target = condition.value

    if op == "equals":
        return value == target
    elif op == "not_equals":
        return value != target
    elif op == "greater_than":
        return value > target
    elif op == "less_than":
        return value < target
    elif op == "greater_equal":
        return value >= target
    elif op == "less_equal":
        return value <= target
    elif op == "contains":
        return target in value if isinstance(value, (str, list, tuple, set, dict)) else False
    elif op == "not_contains":
        return target not in value if isinstance(value, (str, list, tuple, set, dict)) else True
    elif op == "in":
        return value in target if isinstance(target, (str, list, tuple, set, dict)) else False
    elif op == "not_in":
        return value not in target if isinstance(target, (str, list, tuple, set, dict)) else True
    elif op == "all_of":
        return all(_evaluate_condition(sub, state, character_id) for sub in condition.subconditions)
    elif op == "any_of":
        return any(_evaluate_condition(sub, state, character_id) for sub in condition.subconditions)

    return False


def _get_state_value(state: GameState, path: str, character_id: str) -> Any:
    """Extract a value from game state using a dot-separated path."""
    parts = path.split(".")
    current = state

    for part in parts:
        if part == "character":
            current = state.get_character(CharacterId(character_id))
        elif part == "storm":
            current = state.storm
        elif part == "hotel":
            current = state.hotel
        elif hasattr(current, part):
            current = getattr(current, part)
        elif isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None

    return current
