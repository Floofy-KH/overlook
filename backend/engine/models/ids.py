"""Identifier types for the game engine.

Using NewType for type safety while keeping runtime representation as strings.
"""

from enum import Enum
from typing import NewType
from uuid import uuid4

# Core identifier types
SessionId = NewType("SessionId", str)
CharacterId = NewType("CharacterId", str)
PlayerId = NewType("PlayerId", str)
NPCId = NewType("NPCId", str)
ZoneId = NewType("ZoneId", str)
RoomId = NewType("RoomId", str)
PropId = NewType("PropId", str)
LoreFactId = NewType("LoreFactId", str)
KnowledgeSliceId = NewType("KnowledgeSliceId", str)
EventId = NewType("EventId", str)
TraceId = NewType("TraceId", str)
JournalId = NewType("JournalId", str)


class LoreTier(int, Enum):
    """Lore revelation tiers (0-3)."""

    TIER_0 = 0  # Surface oddities
    TIER_1 = 1  # Pattern recognition
    TIER_2 = 2  # Hidden truth
    TIER_3 = 3  # Core reality


def new_session_id() -> SessionId:
    return SessionId(str(uuid4()))


def new_character_id() -> CharacterId:
    return CharacterId(str(uuid4()))


def new_player_id() -> PlayerId:
    return PlayerId(str(uuid4()))


def new_npc_id() -> NPCId:
    return NPCId(str(uuid4()))


def new_zone_id() -> ZoneId:
    return ZoneId(str(uuid4()))


def new_room_id() -> RoomId:
    return RoomId(str(uuid4()))


def new_prop_id() -> PropId:
    return PropId(str(uuid4()))


def new_lore_fact_id() -> LoreFactId:
    return LoreFactId(str(uuid4()))


def new_knowledge_slice_id() -> KnowledgeSliceId:
    return KnowledgeSliceId(str(uuid4()))


def new_event_id() -> EventId:
    return EventId(str(uuid4()))


def new_trace_id() -> TraceId:
    return TraceId(str(uuid4()))


def new_journal_id() -> JournalId:
    return JournalId(str(uuid4()))
