"""Clock and timeline mechanics for the Nightshift engine.

Handles storm progression, night advancement, hotel activity clocks, and generic clocks.
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..models import (
    GameState,
    StormTimeline,
    ClockState,
    ZoneId,
    SessionId,
    TraceId,
    CharacterId,
    EngineError,
    PreconditionError,
)
from ..models.events import (
    ClockTickEvent,
    StormAdvanceEvent,
    NightAdvanceEvent,
    HotelActivityChangeEvent,
    EventType,
    new_trace_id,
)
from .hotel_economy import reset_hotel_activity, get_hotel_activity_for_zone


@dataclass(frozen=True, slots=True)
class ClockTickResult:
    """Result of ticking clocks."""
    events: list
    storm_advanced: bool
    night_advanced: bool


@dataclass(frozen=True, slots=True)
class StormAdvanceResult:
    """Result of storm advancement."""
    old_stage: int
    new_stage: int
    effects: list[str]
    event: StormAdvanceEvent


@dataclass(frozen=True, slots=True)
class NightAdvanceResult:
    """Result of night advancement."""
    old_night: int
    new_night: int
    hotel_activity_reset: int
    event: NightAdvanceEvent


def tick_clocks(
    state: GameState,
    round_number: int,
) -> ClockTickResult:
    """
    Advance all active clocks by one round.
    
    Returns ClockTickResult with all generated events.
    """
    events = []
    storm_advanced = False
    night_advanced = False

    # Tick storm clock (advances based on rounds at stage)
    storm_events = _tick_storm_clock(state, round_number)
    events.extend(storm_events)
    storm_advanced = any(event.event_type == EventType.STORM_ADVANCE for event in storm_events)

    # Tick generic clocks
    for clock_name, clock in state.clocks.items():
        if clock.is_active and clock.value < clock.max_value:
            old_value = clock.value
            new_value = min(clock.max_value, clock.value + clock.tick_rate)
            
            if new_value != old_value:
                event = ClockTickEvent(
                    session_id=state.session_id,
                    trace_id=new_trace_id(),
                    round_number=round_number,
                    clock_name=clock_name,
                    old_value=old_value,
                    new_value=new_value,
                )
                events.append(event)

    # Check for night advance (when all players have acted, or round limit reached)
    # This is typically triggered by the round loop, not automatically here
    # But we can check if a night clock exists and tick it
    if "night" in state.clocks:
        night_clock = state.clocks["night"]
        if night_clock.is_active and night_clock.value >= night_clock.max_value:
            night_result = advance_night(state, round_number)
            events.append(night_result.event)
            night_advanced = True

    return ClockTickResult(
        events=events,
        storm_advanced=storm_advanced,
        night_advanced=night_advanced,
    )


def _tick_storm_clock(
    state: GameState,
    round_number: int,
) -> list[ClockTickEvent | StormAdvanceEvent]:
    """Return event-sourced progress for the storm timeline clock.

    Every round emits a tick. The threshold round emits the final tick followed
    by the stage advance, which resets the per-stage counter during event folding.
    """
    storm = state.storm
    
    if storm.current_stage >= storm.max_stage:
        return []  # Already at max stage

    new_rounds_at_stage = storm.rounds_at_stage + 1
    tick_event = ClockTickEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        clock_name="storm",
        old_value=storm.rounds_at_stage,
        new_value=new_rounds_at_stage,
    )

    if new_rounds_at_stage < storm.rounds_until_next_stage:
        return [tick_event]

    storm_event = advance_storm(state, round_number).event
    return [tick_event, storm_event] if storm_event else [tick_event]


def advance_storm(
    state: GameState,
    round_number: int,
) -> StormAdvanceResult:
    """
    Advance storm by one stage.
    
    Storm stages:
    0 = Clear
    1 = Approaching (wind howls, pressure drops)
    2 = Storm (phone lines cut, visibility low)
    3 = Severe (road blocked, power flickers)
    4 = Cutoff (complete isolation, hotel power fails)
    """
    old_stage = state.storm.current_stage
    new_stage = min(state.storm.max_stage, old_stage + 1)
    
    if new_stage == old_stage:
        return StormAdvanceResult(old_stage, new_stage, [], None)

    # Get stage effects
    effects = get_storm_effects(new_stage)
    
    # Create event
    event = StormAdvanceEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        old_stage=old_stage,
        new_stage=new_stage,
        effects=effects,
    )

    return StormAdvanceResult(old_stage, new_stage, effects, event)


def get_storm_effects(stage: int) -> list[str]:
    """Get effects for a storm stage."""
    effects = {
        0: [],  # Clear
        1: ["wind_howls", "pressure_drops", "uneasy_feeling"],  # Approaching
        2: ["phone_lines_cut", "visibility_low", "radio_static", "intermittent_power"],  # Storm
        3: ["road_blocked", "power_flickers", "generator_strains", "cellar_flooding"],  # Severe
        4: ["complete_isolation", "hotel_power_fails", "landlines_dead", "no_escape"],  # Cutoff
    }
    return effects.get(stage, [])


def get_storm_stage_description(stage: int) -> str:
    """Get narrative description for storm stage."""
    descriptions = {
        0: "The night is clear and cold. Stars glitter over the lake.",
        1: "Wind moans through the eaves. Barometric pressure drops. Something approaches.",
        2: "The storm breaks. Rain hammers the roof. Phone lines go dead. Visibility is near zero.",
        3: "The storm rages. The access road is buried. Power flickers and dies. The generator groans.",
        4: "Total isolation. The hotel runs on emergency power only. Nothing comes in. Nothing goes out.",
    }
    return descriptions.get(stage, "The storm rages.")


def advance_night(
    state: GameState,
    round_number: int,
) -> NightAdvanceResult:
    """
    Advance to the next night.
    
    Resets round counter, hotel activity pool, and applies night effects.
    """
    old_night = state.night
    new_night = min(state.max_nights, old_night + 1)
    
    if new_night == old_night:
        return NightAdvanceResult(old_night, new_night, 0, None)

    # Calculate new hotel activity pool
    hotel_activity_reset, activity_event = reset_hotel_activity(state, new_night, round_number)
    
    # Create night advance event
    event = NightAdvanceEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        old_night=old_night,
        new_night=new_night,
        hotel_activity_reset=hotel_activity_reset,
    )

    return NightAdvanceResult(
        old_night=old_night,
        new_night=new_night,
        hotel_activity_reset=hotel_activity_reset,
        event=event,
    )


def get_night_effects(night: int) -> dict:
    """Get effects for a specific night."""
    # Nights 1-7 progression
    effects = {
        1: {
            "description": "First night. The hotel watches. The lake is calm.",
            "hotel_activity_base": 10,
            "sanity_recovery": 5,  # Small recovery at dawn
            "special": "orientation",
        },
        2: {
            "description": "Second night. Whispers in the walls. Guests from the past stir.",
            "hotel_activity_base": 12,
            "sanity_recovery": 3,
            "special": "first_whispers",
        },
        3: {
            "description": "Third night. The entity takes notice. Dreams bleed into waking.",
            "hotel_activity_base": 14,
            "sanity_recovery": 2,
            "special": "dreams_bleed",
        },
        4: {
            "description": "Fourth night. The hotel hungers. Safe places become unsafe.",
            "hotel_activity_base": 16,
            "sanity_recovery": 1,
            "special": "safe_zones_lost",
        },
        5: {
            "description": "Fifth night. The succession begins. One of you will be chosen.",
            "hotel_activity_base": 18,
            "sanity_recovery": 0,
            "special": "succession_starts",
        },
        6: {
            "description": "Sixth night. The lake demands its due. The water rises.",
            "hotel_activity_base": 20,
            "sanity_recovery": 0,
            "special": "lake_rises",
        },
        7: {
            "description": "Seventh night. The final reckoning. Leave or become part of the hotel.",
            "hotel_activity_base": 22,
            "sanity_recovery": 0,
            "special": "final_night",
        },
    }
    return effects.get(night, effects[7])


def create_clock(
    name: str,
    max_value: int,
    tick_rate: int = 1,
    initial_value: int = 0,
) -> ClockState:
    """Create a new clock."""
    return ClockState(
        name=name,
        value=initial_value,
        max_value=max_value,
        tick_rate=tick_rate,
        is_active=True,
    )


def set_clock_value(
    state: GameState,
    clock_name: str,
    value: int,
    round_number: int,
) -> Optional[ClockTickEvent]:
    """Set a clock to a specific value, generating a tick event if changed."""
    if clock_name not in state.clocks:
        return None
    
    clock = state.clocks[clock_name]
    if clock.value == value:
        return None
    
    old_value = clock.value
    new_value = max(0, min(clock.max_value, value))
    
    return ClockTickEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        clock_name=clock_name,
        old_value=old_value,
        new_value=new_value,
    )


def get_clock_progress(clock: ClockState) -> float:
    """Get clock progress as 0.0-1.0."""
    if clock.max_value <= 0:
        return 1.0
    return clock.value / clock.max_value


def is_clock_expired(clock: ClockState) -> bool:
    """Check if clock has reached max value."""
    return clock.value >= clock.max_value


def get_all_clock_states(state: GameState) -> dict[str, dict]:
    """Get status of all clocks for keeper projection."""
    result = {}
    for name, clock in state.clocks.items():
        result[name] = {
            "value": clock.value,
            "max_value": clock.max_value,
            "progress": get_clock_progress(clock),
            "is_active": clock.is_active,
            "expired": is_clock_expired(clock),
        }
    # Add storm
    result["storm"] = {
        "stage": state.storm.current_stage,
        "max_stage": state.storm.max_stage,
        "progress": state.storm.current_stage / state.storm.max_stage if state.storm.max_stage > 0 else 0,
        "description": get_storm_stage_description(state.storm.current_stage),
        "effects": get_storm_effects(state.storm.current_stage),
    }
    # Add night
    result["night"] = {
        "current": state.night,
        "max": state.max_nights,
        "progress": state.night / state.max_nights if state.max_nights > 0 else 0,
        "effects": get_night_effects(state.night),
    }
    return result