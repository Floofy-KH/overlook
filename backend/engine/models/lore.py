"""Lore and revelation system models.

The revelation DAG controls how hidden truth is uncovered.
Each tier crossing has declared costs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Any, Callable, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_serializer, field_validator

from .ids import LoreFactId, KnowledgeSliceId, LoreTier, new_lore_fact_id, new_knowledge_slice_id


# =============================================================================
# Lore Fact
# =============================================================================


class LoreFact(BaseModel):
    """A single piece of lore - a fact about the world truth."""

    lore_fact_id: LoreFactId = Field(default_factory=new_lore_fact_id)
    tier: LoreTier  # 0-3
    title: str  # Short identifier
    content: str  # Full description of the fact
    category: str  # "hotel", "lake", "entity", "history", "mechanics", "weakness"

    # Revelation conditions (ALL must be met)
    prerequisites: list[LoreFactId] = Field(default_factory=list)  # Other facts that must be known first
    location_requirements: list[str] = Field(default_factory=list)  # Room/zone IDs where this can be revealed
    action_triggers: list[str] = Field(default_factory=list)  # Action types that can trigger this
    time_requirements: dict[str, Any] = Field(default_factory=dict)  # e.g., {"night": 3, "storm_stage": 2}
    hotel_activity_requirement: int = 0  # Minimum hotel activity in zone
    witness_requirements: list[str] = Field(default_factory=list)  # Specific NPCs or conditions

    # Costs of learning this fact
    sanity_cost: int = 0
    rift_cost: int = 0  # Rift with specific character or general
    npc_defection_risk: float = 0.0  # 0-1 chance an NPC turns
    safe_zone_loss: list[str] = Field(default_factory=list)  # Zones that become unsafe

    # Metadata
    is_hidden_truth: bool = False  # Core hidden truth (tier 3)
    is_red_herring: bool = False  # Deliberate misdirection
    related_facts: list[LoreFactId] = Field(default_factory=list)  # Related but not prerequisite

    model_config = {"frozen": True}


# =============================================================================
# Revelation Condition
# =============================================================================


class ConditionOperator(str, Enum):
    """Operators for condition evaluation."""

    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    GREATER_THAN = "greater_than"
    LESS_THAN = "less_than"
    GREATER_EQUAL = "greater_equal"
    LESS_EQUAL = "less_equal"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    IN = "in"
    NOT_IN = "not_in"
    ALL_OF = "all_of"  # All subconditions must be true
    ANY_OF = "any_of"  # Any subcondition true


class RevelationCondition(BaseModel):
    """A condition that must be met for a revelation to occur."""

    condition_id: str
    description: str
    operator: ConditionOperator
    fact_path: str  # Path in game state to evaluate (e.g., "storm.current_stage", "character.knowledge.known_lore_facts")
    value: Any  # Value to compare against
    subconditions: list["RevelationCondition"] = Field(default_factory=list)  # For ALL_OF/ANY_OF

    model_config = {"frozen": True}

    def evaluate(self, state: Any, character_id: str = None) -> bool:
        """Evaluate condition against game state. To be implemented in rules engine."""
        # This is a placeholder - actual evaluation happens in rules/revelation.py
        raise NotImplementedError("Evaluation happens in rules engine")


# =============================================================================
# Tier Crossing Cost
# =============================================================================


class TierCrossingCost(BaseModel):
    """Costs associated with crossing a revelation tier."""

    from_tier: LoreTier
    to_tier: LoreTier
    base_sanity_cost: int = 0
    base_rift_cost: int = 0
    npc_defection_chance: float = 0.0
    safe_zones_lost: list[str] = Field(default_factory=list)
    custom_effects: dict[str, Any] = Field(default_factory=dict)

    model_config = {"frozen": True}


# =============================================================================
# Specific Cost Types
# =============================================================================


class SanityCost(BaseModel):
    """Sanity cost with context."""

    amount: int
    cause: str
    lore_fact_id: Optional[LoreFactId] = None
    is_tier_crossing: bool = False

    model_config = {"frozen": True}


class RiftCost(BaseModel):
    """Rift/trust cost with context."""

    amount: int
    target_character_id: str
    cause: str
    lore_fact_id: Optional[LoreFactId] = None
    is_tier_crossing: bool = False

    model_config = {"frozen": True}


class NPCDetectionCost(BaseModel):
    """Risk of NPC detecting something / turning."""

    npc_id: str
    detection_chance: float  # 0-1
    trigger: str
    consequence: str  # "defect", "betray", "corrupt", "flee"

    model_config = {"frozen": True}


class SafeZoneLossCost(BaseModel):
    """Loss of a safe zone."""

    zone_id: str
    cause: str
    new_hazard: str
    permanence: str = "permanent"  # "permanent", "temporary", "until_condition"

    model_config = {"frozen": True}


# =============================================================================
# Revelation DAG
# =============================================================================


class RevelationDAG(BaseModel):
    """Directed Acyclic Graph of revelation dependencies.

    Validates topological ordering - nothing reveals before prerequisites.
    """

    nodes: dict[LoreFactId, LoreFact] = Field(default_factory=dict)
    edges: dict[LoreFactId, set[LoreFactId]] = Field(default_factory=dict)  # fact_id -> set of prerequisite fact_ids
    tier_crossing_costs: dict[str, TierCrossingCost] = Field(default_factory=dict)  # "from_tier,to_tier" -> cost

    model_config = {"frozen": False}

    @field_serializer("tier_crossing_costs")
    def serialize_tier_cost_keys(self, costs: dict[Any, TierCrossingCost]) -> dict[str, TierCrossingCost]:
        """Serialize legacy tuple keys as stable JSON-safe tier-pair keys."""
        return {
            f"{key[0].value},{key[1].value}" if isinstance(key, tuple) else key: cost
            for key, cost in costs.items()
        }

    def add_fact(self, fact: LoreFact) -> None:
        """Add a fact to the DAG."""
        self.nodes[fact.lore_fact_id] = fact
        self.edges[fact.lore_fact_id] = set(fact.prerequisites)

    def get_prerequisites(self, fact_id: LoreFactId) -> set[LoreFactId]:
        """Get direct prerequisites of a fact."""
        return self.edges.get(fact_id, set())

    def get_all_prerequisites(self, fact_id: LoreFactId) -> set[LoreFactId]:
        """Get all transitive prerequisites."""
        result = set()
        to_visit = list(self.get_prerequisites(fact_id))
        while to_visit:
            current = to_visit.pop()
            if current not in result:
                result.add(current)
                to_visit.extend(self.get_prerequisites(current))
        return result

    def validate_dag(self) -> list[str]:
        """Validate DAG has no cycles. Returns list of cycle descriptions if any."""
        # Kahn's algorithm for cycle detection
        # in_degree[node] = number of prerequisites node has
        in_degree = {node: len(self.edges.get(node, set())) for node in self.nodes}
        # Build adjacency list: prerequisite -> set of dependents
        dependents: dict[LoreFactId, set[LoreFactId]] = {}
        for node, prereqs in self.edges.items():
            for prereq in prereqs:
                dependents.setdefault(prereq, set()).add(node)

        queue = [node for node, deg in in_degree.items() if deg == 0]
        processed = 0

        while queue:
            node = queue.pop(0)
            processed += 1
            # Nodes that depend on this one can now have their in_degree reduced
            for dependent in dependents.get(node, set()):
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        if processed != len(self.nodes):
            # There's a cycle - find it
            remaining = [n for n, d in in_degree.items() if d > 0]
            return [f"Cycle detected involving: {', '.join(remaining)}"]

        return []

    def get_revealable_facts(self, known_facts: set[LoreFactId]) -> list[LoreFactId]:
        """Get facts that can be revealed given currently known facts."""
        revealable = []
        for fact_id, fact in self.nodes.items():
            if fact_id in known_facts:
                continue
            prereqs = self.get_prerequisites(fact_id)
            if prereqs.issubset(known_facts):
                revealable.append(fact_id)
        return revealable

    def get_tier_crossing_cost(self, from_tier: LoreTier, to_tier: LoreTier) -> Optional[TierCrossingCost]:
        """Get cost for crossing tiers."""
        # Try string key first (new format), then tuple key (old format)
        str_key = f"{from_tier.value},{to_tier.value}"
        if str_key in self.tier_crossing_costs:
            return self.tier_crossing_costs[str_key]
        # Fallback to tuple key for backwards compatibility
        return self.tier_crossing_costs.get((from_tier, to_tier))


# =============================================================================
# Knowledge Slice (for NPCs)
# =============================================================================


class KnowledgeSlice(BaseModel):
    """A slice of knowledge available to an NPC or echo."""

    slice_id: KnowledgeSliceId = Field(default_factory=new_knowledge_slice_id)
    name: str
    description: str
    lore_fact_ids: set[LoreFactId] = Field(default_factory=set)
    belief_mode: str = "correct"  # "correct", "lying", "broken", "folkloric"
    corruption_level: float = 0.0  # 0-1, how much hotel has corrupted this
    source: str = "residual"  # "residual", "hotel_direct", "player_shared"

    model_config = {"frozen": True}


# Forward reference resolution
RevelationCondition.model_rebuild()