"""Engine package - pure domain logic."""

from .projections import (
    build_projection,
    build_projections_for_all_characters,
    validate_projection_no_leaks,
    CharacterProjection,
)
from .projection_builders import (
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
)

__all__ = [
    # Projections
    "build_projection",
    "build_projections_for_all_characters",
    "validate_projection_no_leaks",
    "CharacterProjection",
    # Projection Builders
    "build_location_projection",
    "build_visible_props",
    "build_visible_characters",
    "build_visible_npcs",
    "build_known_facts",
    "build_known_entities",
    "build_sanity_projection",
    "build_rift_levels",
    "build_trust_levels",
    "build_activity_points_remaining",
    "build_hotel_tension",
    "build_storm_stage",
    "build_night_phase",
    "build_action_history",
    "build_communication_log",
    "build_pending_revelations",
]