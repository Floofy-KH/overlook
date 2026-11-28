"""NPC models for the Nightshift engine.

NPCs have knowledge slices and belief modes that determine how they respond.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from .ids import NPCId, KnowledgeSliceId, CharacterId, new_npc_id, new_knowledge_slice_id
from .lore import KnowledgeSlice
from .state import CharacterSheet, Location


class BeliefMode(str, Enum):
    """How an NPC relates to their knowledge."""

    CORRECT = "correct"  # Knows the truth, tells it straight
    LYING = "lying"  # Knows the truth, deliberately misleads
    BROKEN = "broken"  # Mind fractured, mixes truth and delusion
    FOLKLORIC = "folkloric"  # Speaks in metaphors, legends, half-truths
    RESIDUAL = "residual"  # Echo/repetition, no agency
    HOTEL_DIRECT = "hotel_direct"  # The hotel speaking through them


class NPCRole(str, Enum):
    """NPC roles in the scenario."""

    STAFF = "staff"  # Hotel staff (caretaker, cook, groundskeeper)
    GUEST = "guest"  # Previous guests, trapped souls
    ECHO = "echo"  # Psychic impressions, not real people
    EXTERNAL = "external"  # People outside (radio, phone, letters)
    ENTITY = "entity"  # The entity itself


class NPC(BaseModel):
    """Non-player character with knowledge slice and belief mode."""

    npc_id: NPCId = Field(default_factory=new_npc_id)
    character_id: CharacterId  # Link to character sheet for location, stats
    name: str
    role: NPCRole
    description: str
    knowledge_slice_id: KnowledgeSliceId
    belief_mode: BeliefMode = BeliefMode.RESIDUAL
    is_corruptible: bool = True  # Can hotel corrupt this NPC?
    corruption_threshold: float = 0.5  # Hotel activity level needed to corrupt
    current_corruption: float = 0.0  # 0-1
    dialogue_style: str = ""  # Prompt hint for Voices agent
    motivation: str = ""  # What they want
    fear: str = ""  # What they fear
    location_override: Optional[Location] = None  # If different from character sheet
    is_active: bool = True
    met_characters: set[CharacterId] = Field(default_factory=set)  # Characters they've met

    model_config = {"frozen": True}


class NPCRoster(BaseModel):
    """Collection of all NPCs in a scenario."""

    npcs: dict[NPCId, NPC] = Field(default_factory=dict)
    knowledge_slices: dict[KnowledgeSliceId, KnowledgeSlice] = Field(default_factory=dict)

    model_config = {"frozen": True}

    def add_npc(self, npc: NPC) -> None:
        self.npcs[npc.npc_id] = npc

    def add_knowledge_slice(self, slice: KnowledgeSlice) -> None:
        self.knowledge_slices[slice.slice_id] = slice

    def get_npc(self, npc_id: NPCId) -> Optional[NPC]:
        return self.npcs.get(npc_id)

    def get_knowledge_slice(self, slice_id: KnowledgeSliceId) -> Optional[KnowledgeSlice]:
        return self.knowledge_slices.get(slice_id)

    def get_npcs_by_role(self, role: NPCRole) -> list[NPC]:
        return [npc for npc in self.npcs.values() if npc.role == role]

    def get_active_npcs(self) -> list[NPC]:
        return [npc for npc in self.npcs.values() if npc.is_active]

    def get_npcs_in_room(self, room_id: str, characters: dict[CharacterId, CharacterSheet]) -> list[NPC]:
        """Get NPCs currently in a room."""
        result = []
        for npc in self.npcs.values():
            if not npc.is_active:
                continue
            char = characters.get(npc.character_id)
            if char and char.location.room_id == room_id:
                result.append(npc)
        return result