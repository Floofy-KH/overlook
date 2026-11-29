"""Rules package for the Nightshift engine.

Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from .clocks import (
    advance_night,
    advance_storm,
    get_night_effects,
    get_storm_effects,
    tick_clocks,
)
from .communication import (
    calculate_degradation,
    determine_witnesses,
    get_intercom_status,
    get_phone_line_status,
    resolve_communication,
)
from .hotel_economy import (
    calculate_action_cost,
    can_spend_activity_points,
    get_hotel_activity_for_zone,
    reset_hotel_activity,
    spend_activity_points,
)
from .revelation import (
    apply_tier_crossing_cost,
    check_tier_crossing,
    evaluate_revelations,
    get_revealable_facts,
)
from .sanity_rift import (
    apply_rift_change,
    apply_sanity_cost,
    check_sanity_thresholds,
    get_sanity_level,
    inject_false_belief,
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
