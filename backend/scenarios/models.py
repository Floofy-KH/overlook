"""Scenario definition models for Nightshift.

Pure Pydantic models - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field, field_validator

from backend.engine.models.ids import (
    CharacterId,
    KnowledgeSliceId,
    LoreFactId,
    NPCId,
    PlayerId,
    PropId,
    RoomId,
    ZoneId,
)
from backend.engine.models.lore import LoreTier
from backend.engine.models.state import (
    Hazard,
    PropType,
    RoomCondition,
)


# =============================================================================
# World Truth
# =============================================================================


class WorldTruth(BaseModel):
    """Canonical hidden facts about the scenario."""

    entity_nature: str
    entity_goal: str
    lake_role: str
    hotel_name: str = "Grandview Hotel"
    hotel_history: str = ""
    hotel_hunger: str = ""
    win_conditions: list[str] = Field(default_factory=list)
    loss_conditions: list[str] = Field(default_factory=list)
    tier_definitions: dict[int, str] = Field(default_factory=dict)

    model_config = {"frozen": True}


# =============================================================================
# Zones & Rooms
# =============================================================================


class ZoneDef(BaseModel):
    """Zone definition from scenario."""

    zone_id: ZoneId
    name: str
    description: str
    room_ids: list[RoomId] = Field(default_factory=list)
    hotel_activity_level: int = 0
    connected_zone_ids: list[ZoneId] = Field(default_factory=list)
    is_accessible: bool = True
    special_properties: dict[str, Any] = Field(default_factory=dict)

    model_config = {"frozen": True}


class RoomDef(BaseModel):
    """Room definition from scenario."""

    room_id: RoomId
    zone_id: ZoneId
    name: str
    description: str
    condition: RoomCondition = RoomCondition.PRISTINE
    prop_ids: list[PropId] = Field(default_factory=list)
    hazard: Hazard = Hazard.NONE
    hazard_severity: int = 0
    is_locked: bool = False
    lock_description: str = ""
    connected_room_ids: dict[str, RoomId] = Field(default_factory=dict)
    hotel_activity_modifier: int = 0
    secrets: list[str] = Field(default_factory=list)
    temperature: int = 70
    lighting: str = "electric"

    model_config = {"frozen": True}


# =============================================================================
# Props
# =============================================================================


class PropDef(BaseModel):
    """Prop definition from scenario."""

    prop_id: PropId
    prop_type: PropType
    name: str
    description: str
    room_id: Optional[RoomId] = None
    is_portable: bool = True
    is_consumable: bool = False
    uses_remaining: Optional[int] = None
    state: dict[str, Any] = Field(default_factory=dict)
    lore_fact_ids: list[LoreFactId] = Field(default_factory=list)
    custom_data: dict[str, Any] = Field(default_factory=dict)

    model_config = {"frozen": True}


# =============================================================================
# Lore Facts
# =============================================================================


class LoreFactDef(BaseModel):
    """Lore fact definition from scenario."""

    lore_fact_id: LoreFactId
    tier: LoreTier
    title: str
    content: str
    category: str
    prerequisites: list[LoreFactId] = Field(default_factory=list)
    location_requirements: list[str] = Field(default_factory=list)
    action_triggers: list[str] = Field(default_factory=list)
    time_requirements: dict[str, Any] = Field(default_factory=dict)
    hotel_activity_requirement: int = 0
    witness_requirements: list[str] = Field(default_factory=list)
    sanity_cost: int = 0
    rift_cost: int = 0
    npc_defection_risk: float = 0.0
    safe_zone_loss: list[str] = Field(default_factory=list)
    is_hidden_truth: bool = False
    is_red_herring: bool = False
    related_facts: list[LoreFactId] = Field(default_factory=list)

    model_config = {"frozen": True}


# =============================================================================
# Revelation DAG
# =============================================================================


class RevelationDAGDef(BaseModel):
    """Revelation DAG definition from scenario."""

    edges: dict[LoreFactId, list[LoreFactId]] = Field(default_factory=dict)
    tier_crossing_costs: dict[str, dict[str, Any]] = Field(default_factory=dict)

    model_config = {"frozen": True}


# =============================================================================
# Characters (PCs)
# =============================================================================


class CharacterDef(BaseModel):
    """PC character definition from scenario."""

    character_id: CharacterId
    name: str
    archetype: str
    player_id: PlayerId
    location: dict[str, str]  # zone_id, room_id
    sanity: int = 100
    inventory: list[str] = Field(default_factory=list)

    model_config = {"frozen": True}


# =============================================================================
# NPCs
# =============================================================================


class NPCDef(BaseModel):
    """NPC definition from scenario."""

    npc_id: NPCId
    name: str
    role: str  # STAFF, ECHO, etc.
    character_id: CharacterId
    belief_mode: str  # CORRECT, LYING, BROKEN, FOLKLORIC
    knowledge_slice: KnowledgeSliceId
    location: dict[str, str]  # zone_id, room_id
    motivation: str = ""
    fear: str = ""

    model_config = {"frozen": True}


# =============================================================================
# Knowledge Slices
# =============================================================================


class KnowledgeSliceDef(BaseModel):
    """Knowledge slice definition from scenario."""

    slice_id: KnowledgeSliceId
    name: str
    description: str = ""
    lore_fact_ids: list[LoreFactId] = Field(default_factory=list)
    belief_mode: str = "correct"
    corruption_level: float = 0.0
    source: str = "residual"

    model_config = {"frozen": True}


# =============================================================================
# Hotel Economy
# =============================================================================


class HotelEconomyDef(BaseModel):
    """Hotel economy configuration from scenario."""

    max_activity_points_per_night: int = 8
    action_costs: dict[str, int] = Field(default_factory=dict)

    model_config = {"frozen": True}


# =============================================================================
# Storm Timeline
# =============================================================================


class StormStageDef(BaseModel):
    """Single storm stage definition."""

    description: str
    effects: list[str] = Field(default_factory=list)


class StormTimelineDef(BaseModel):
    """Storm timeline definition from scenario."""

    stages: dict[int, StormStageDef] = Field(default_factory=dict)
    rounds_per_stage: int = 3

    model_config = {"frozen": True}


# =============================================================================
# Endings
# =============================================================================


class EndingDef(BaseModel):
    """Win/loss ending definition."""

    ending_id: str
    condition: str
    description: str

    model_config = {"frozen": True}


# =============================================================================
# Scenario
# =============================================================================


class Scenario(BaseModel):
    """Complete scenario definition."""

    scenario_id: str
    name: str
    version: str
    max_nights: int = 7
    world_truth: WorldTruth
    zones: list[ZoneDef] = Field(default_factory=list)
    rooms: list[RoomDef] = Field(default_factory=list)
    props: list[PropDef] = Field(default_factory=list)
    lore_facts: list[LoreFactDef] = Field(default_factory=list)
    revelation_dag: RevelationDAGDef = Field(default_factory=RevelationDAGDef)
    characters: list[CharacterDef] = Field(default_factory=list)
    npcs: list[NPCDef] = Field(default_factory=list)
    knowledge_slices: list[KnowledgeSliceDef] = Field(default_factory=list)
    hotel_economy: HotelEconomyDef = Field(default_factory=HotelEconomyDef)
    storm_timeline: StormTimelineDef = Field(default_factory=StormTimelineDef)
    endings: list[EndingDef] = Field(default_factory=list)

    model_config = {"frozen": True}