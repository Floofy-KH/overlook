"""Rules package for the Nightshift engine.

Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from .revelation import (
    evaluate_revelations,
    get_revealable_facts,
    check_tier_crossing,
    apply_tier_crossing_cost,
)
from .sanity_rift import (
    apply_sanity_cost,
    apply_rift_change,
    inject_false_belief,
    check_sanity_thresholds,
    get_sanity_level,
)
from .hotel_economy import (
    spend_activity_points,
    reset_hotel_activity,
    get_hotel_activity_for_zone,
    can_spend_activity_points,
    calculate_action_cost,
)
from .clocks import (
    tick_clocks,
    advance_storm,
    advance_night,
    get_storm_effects,
    get_night_effects,
)
from .communication import (
    resolve_communication,
    get_phone_line_status,
    get_intercom_status,
    calculate_degradation,
    determine_witnesses,
)

__all__ = [
    # Revelation
    "evaluate_revelations",
    "get_revealable_facts",
    "check_tier_crossing",
    "apply_tier_crossing_cost",
    # Sanity & Rift
    "apply_sanity_cost",
    "apply_rift_change",
    "inject_false_belief",
    "check_sanity_thresholds",
    "get_sanity_level",
    # Hotel Economy
    "spend_activity_points",
    "reset_hotel_activity",
    "get_hotel_activity_for_zone",
    "can_spend_activity_points",
    "calculate_action_cost",
    # Clocks
    "tick_clocks",
    "advance_storm",
    "advance_night",
    "get_storm_effects",
    "get_night_effects",
    # Communication
    "resolve_communication",
    "get_phone_line_status",
    "get_intercom_status",
    "calculate_degradation",
    "determine_witnesses",
]