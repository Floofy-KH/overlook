"""Hotel activity points and action costs for the Nightshift engine.

Manages the hotel's resource pool, action costs, and tension pacing.
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..models import (
    GameState,
    HotelActorState,
    ZoneId,
    CharacterSheet,
    CharacterId,
    ActionType,
    EngineError,
    PreconditionError,
)
from ..models.events import (
    HotelActivityChangeEvent,
    HotelActionEvent,
    SessionId,
    TraceId,
    new_trace_id,
    EventType,
)


@dataclass(frozen=True, slots=True)
class ActivitySpendResult:
    """Result of spending activity points."""
    success: bool
    remaining_points: int
    event: Optional[HotelActivityChangeEvent] = None


# Base action costs for hotel
HOTEL_ACTION_COSTS = {
    "whisper": 1,
    "show_thing": 2,
    "lock_door": 1,
    "corrupt_echo": 3,
    "move_prop": 1,
    "change_lighting": 1,
    "trigger_hazard": 2,
    "manifest_phenomenon": 3,
}

# Player action costs (in activity points they generate for hotel)
PLAYER_ACTION_HOTEL_GAIN = {
    ActionType.MOVE: 0,
    ActionType.EXAMINE: 1,
    ActionType.READ_JOURNAL: 1,
    ActionType.TALK: 0,
    ActionType.SHOUT: 1,  # Noise attracts hotel attention
    ActionType.PHONE: 1,  # Using phone system
    ActionType.INTERCOM: 2,  # Using hotel systems
    ActionType.SHARE: 0,
    ActionType.USE: 1,
}


def spend_activity_points(
    state: GameState,
    amount: int,
    cause: str,
    zone_id: Optional[ZoneId] = None,
    round_number: int = 0,
) -> ActivitySpendResult:
    """
    Spend hotel activity points.
    
    Returns ActivitySpendResult with success status and generated event.
    """
    hotel = state.hotel
    
    if hotel.activity_points < amount:
        return ActivitySpendResult(
            success=False,
            remaining_points=hotel.activity_points,
        )

    new_points = hotel.activity_points - amount
    new_total_spent = hotel.total_activity_spent + amount
    
    # Update zone activity if specified
    new_zone_activity = dict(hotel.activity_level_by_zone)
    if zone_id:
        current_zone_activity = new_zone_activity.get(zone_id, 0)
        # Spending points in a zone increases its activity level
        new_zone_activity[zone_id] = min(100, current_zone_activity + amount * 5)

    # Create event
    event = HotelActivityChangeEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        zone_id=zone_id or ZoneId("global"),
        old_level=hotel.activity_points,
        new_level=new_points,
        cause=cause,
    )

    return ActivitySpendResult(
        success=True,
        remaining_points=new_points,
        event=event,
    )


def can_spend_activity_points(state: GameState, amount: int) -> bool:
    """Check if hotel can spend activity points."""
    return state.hotel.activity_points >= amount


def reset_hotel_activity(
    state: GameState,
    night: int,
    round_number: int = 0,
) -> tuple[int, HotelActivityChangeEvent]:
    """
    Reset hotel activity points for a new night.
    
    Returns (new_activity_points, event).
    """
    hotel = state.hotel
    
    # Base activity points scale with night
    base_points = 10 + (night - 1) * 2  # 10, 12, 14, 16, 18, 20, 22
    max_points = min(30, base_points)  # Cap at 30
    
    # Add tension-based bonus
    tension_bonus = hotel.tension_level // 10
    new_points = min(max_points, base_points + tension_bonus)
    
    # Reset zone activity levels (they decay overnight)
    new_zone_activity = {}
    for zone_id, level in hotel.activity_level_by_zone.items():
        # Decay by 30% overnight, minimum 0
        new_zone_activity[zone_id] = max(0, int(level * 0.7))

    event = HotelActivityChangeEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        zone_id=ZoneId("global"),
        old_level=hotel.activity_points,
        new_level=new_points,
        cause=f"night_advance_night_{night}",
    )

    return new_points, event


def get_hotel_activity_for_zone(state: GameState, zone_id: ZoneId) -> int:
    """Get hotel activity level for a specific zone."""
    return state.hotel.activity_level_by_zone.get(zone_id, 0)


def calculate_action_cost(
    action_type: ActionType,
    state: GameState,
    actor: CharacterSheet,
    target_zone: Optional[ZoneId] = None,
) -> int:
    """
    Calculate the hotel activity cost (or gain) for an action.
    
    For hotel actions: returns cost (positive).
    For player actions: returns hotel activity gain (positive = hotel gains points).
    """
    # Hotel actions
    if action_type in (ActionType.WHISPER, ActionType.SHOW_THING, ActionType.LOCK_DOOR, ActionType.CORRUPT_ECHO):
        return HOTEL_ACTION_COSTS.get(action_type.value, 1)

    # Player actions generate hotel activity
    return PLAYER_ACTION_HOTEL_GAIN.get(action_type, 0)


def apply_hotel_action_cost(
    state: GameState,
    action_type: ActionType,
    zone_id: Optional[ZoneId],
    round_number: int,
) -> Optional[HotelActivityChangeEvent]:
    """Apply hotel action cost and return event if successful."""
    cost = calculate_action_cost(action_type, state, None, zone_id)
    if cost > 0:
        result = spend_activity_points(state, cost, f"hotel_{action_type.value}", zone_id, round_number)
        return result.event
    return None


def apply_player_action_hotel_gain(
    state: GameState,
    action_type: ActionType,
    actor: CharacterSheet,
    round_number: int,
) -> Optional[HotelActivityChangeEvent]:
    """Apply hotel activity gain from player action and return event."""
    gain = calculate_action_cost(action_type, state, actor)
    if gain > 0:
        zone_id = actor.location.zone_id
        current_zone_activity = state.hotel.activity_level_by_zone.get(zone_id, 0)
        new_zone_activity = min(100, current_zone_activity + gain * 5)
        
        event = HotelActivityChangeEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            zone_id=zone_id,
            old_level=current_zone_activity,
            new_level=new_zone_activity,
            cause=f"player_action_{action_type.value}",
        )
        return event
    return None


def get_tension_pacing(state: GameState) -> dict:
    """
    Get tension pacing info for hotel behavior.
    
    Returns dict with tension level, preferred targets, and action history.
    """
    hotel = state.hotel
    return {
        "tension_level": hotel.tension_level,
        "preferred_targets": hotel.preferred_targets,
        "action_history": hotel.action_history[-10:],  # Last 10 actions
        "activity_points": hotel.activity_points,
        "max_activity_points": hotel.max_activity_points,
        "total_spent": hotel.total_activity_spent,
    }


def update_tension(
    state: GameState,
    delta: int,
    cause: str,
) -> HotelActorState:
    """Update hotel tension level."""
    new_tension = max(0, min(100, state.hotel.tension_level + delta))
    
    return state.hotel.model_copy(
        update={
            "tension_level": new_tension,
            "action_history": state.hotel.action_history + [f"tension_{cause}_{delta}"],
        }
    )


def select_hotel_target(
    state: GameState,
    exclude_ids: list[CharacterId] = None,
) -> Optional[CharacterId]:
    """
    Select a target for hotel action based on tension pacing.
    
    Prefers characters with:
    - High hotel interest (low sanity, high rift, in active zones)
    - Not recently targeted
    - Not in exclude list
    """
    exclude = set(exclude_ids or [])
    candidates = []
    
    for char in state.characters.values():
        if char.character_id in exclude:
            continue
        
        # Calculate target priority
        priority = 0
        
        # Low sanity = higher priority
        if char.sanity < 40:
            priority += 30
        elif char.sanity < 60:
            priority += 15
        
        # High rift with others = higher priority
        avg_rift = sum(char.rift.values()) / max(1, len(char.rift))
        if avg_rift > 60:
            priority += 20
        elif avg_rift > 40:
            priority += 10
        
        # In high activity zone = higher priority
        zone_activity = state.hotel.activity_level_by_zone.get(char.location.zone_id, 0)
        priority += zone_activity // 5
        
        # Not recently targeted
        recent_targets = state.hotel.preferred_targets[-3:] if state.hotel.preferred_targets else []
        if char.character_id not in recent_targets:
            priority += 10
        
        candidates.append((priority, char.character_id))
    
    if not candidates:
        return None
    
    # Sort by priority (highest first) and pick top
    candidates.sort(reverse=True, key=lambda x: x[0])
    return candidates[0][1]


def get_available_hotel_actions(state: GameState) -> list[dict]:
    """
    Get list of hotel actions that can be afforded.
    
    Returns list of action dicts with cost and requirements.
    """
    available = []
    points = state.hotel.activity_points
    
    for action, cost in HOTEL_ACTION_COSTS.items():
        if points >= cost:
            available.append({
                "action": action,
                "cost": cost,
                "affordable": True,
            })
        else:
            available.append({
                "action": action,
                "cost": cost,
                "affordable": False,
            })
    
    return available


def calculate_night_activity_pool(night: int, tension_level: int, scenario_difficulty: str = "normal") -> int:
    """
    Calculate the hotel's activity point pool for a given night.
    
    Base progression: Night 1=10, Night 2=12, Night 3=14, etc.
    Difficulty modifiers: easy=-2, normal=0, hard=+2, nightmare=+4
    Tension bonus: tension_level // 10
    """
    base = 10 + (night - 1) * 2
    
    difficulty_mod = {
        "easy": -2,
        "normal": 0,
        "hard": 2,
        "nightmare": 4,
    }.get(scenario_difficulty, 0)
    
    tension_bonus = tension_level // 10
    
    return min(30, base + difficulty_mod + tension_bonus)