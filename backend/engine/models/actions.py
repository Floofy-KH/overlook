"""Action models for the Nightshift engine.

Actions are the only way state changes. LLMs propose ActionDrafts,
engine validates to ValidatedActions, then applies to produce Events.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Union

from pydantic import BaseModel, Field

from .ids import (
    CharacterId,
    LoreFactId,
    NPCId,
    PropId,
    RoomId,
    ZoneId,
)
from .state import PropType

# =============================================================================
# Error Types
# =============================================================================


class EngineError(Exception):
    """Base class for engine errors."""

    def __init__(self, message: str, code: str, details: dict = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class ValidationError(EngineError):
    """Action validation failed."""

    def __init__(self, message: str, field: str = "", value: Any = None):
        super().__init__(message, "VALIDATION_ERROR", {"field": field, "value": value})
        self.field = field
        self.value = value


class PreconditionError(EngineError):
    """Action precondition not met."""

    def __init__(self, message: str, precondition: str, context: dict = None):
        super().__init__(
            message, "PRECONDITION_FAILED", {"precondition": precondition, "context": context or {}}
        )
        self.precondition = precondition
        self.context = context or {}


class KnowledgeLeakError(EngineError):
    """Attempt to access knowledge character shouldn't have."""

    def __init__(self, message: str, character_id: CharacterId, forbidden_knowledge: str):
        super().__init__(
            message,
            "KNOWLEDGE_LEAK",
            {"character_id": character_id, "forbidden_knowledge": forbidden_knowledge},
        )
        self.character_id = character_id
        self.forbidden_knowledge = forbidden_knowledge


# =============================================================================
# Action Type Enum
# =============================================================================


class ActionType(str, Enum):
    """Types of actions characters can take."""

    # Movement
    MOVE = "move"

    # Investigation
    EXAMINE = "examine"
    READ_JOURNAL = "read_journal"

    # Communication
    TALK = "talk"
    SHOUT = "shout"
    PHONE = "phone"
    INTERCOM = "intercom"
    SHARE = "share"

    # Interaction
    USE = "use"

    # Hotel actions (performed by hotel actor)
    WHISPER = "whisper"
    SHOW_THING = "show_thing"
    LOCK_DOOR = "lock_door"
    CORRUPT_ECHO = "corrupt_echo"


# =============================================================================
# Action Draft (LLM Proposal)
# =============================================================================


class ActionDraft(BaseModel):
    """Draft action proposed by an agent (LLM). Not yet validated."""

    action_type: ActionType
    actor_id: CharacterId  # Who is acting
    target_id: str | None = None  # Room, Prop, Character, NPC, etc.
    elaboration: str = ""  # Free-text description
    parameters: dict[str, Any] = Field(default_factory=dict)  # Action-specific params

    model_config = {"frozen": True}


# =============================================================================
# Validated Actions (Post-Validation)
# =============================================================================


class ValidatedAction(BaseModel):
    """Validated action ready for application. Immutable."""

    action_type: ActionType
    actor_id: CharacterId
    target_id: str | None = None
    elaboration: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    validation_notes: list[str] = Field(default_factory=list)  # Warnings, info
    estimated_costs: dict[str, int] = Field(default_factory=dict)  # Estimated sanity/rift costs

    model_config = {"frozen": True}


# =============================================================================
# Specific Action Drafts (for structured proposals)
# =============================================================================


class MoveActionDraft(ActionDraft):
    """Move to adjacent room."""

    action_type: Literal[ActionType.MOVE] = ActionType.MOVE
    target_id: RoomId  # Destination room
    parameters: dict[str, Any] = Field(default_factory=dict)  # May include "via_zone"


class ExamineActionDraft(ActionDraft):
    """Examine a prop or room."""

    action_type: Literal[ActionType.EXAMINE] = ActionType.EXAMINE
    target_id: PropId | RoomId
    parameters: dict[str, Any] = Field(default_factory=dict)  # May include "focus"


class ReadJournalActionDraft(ActionDraft):
    """Read a journal entry."""

    action_type: Literal[ActionType.READ_JOURNAL] = ActionType.READ_JOURNAL
    target_id: str  # Journal entry ID
    parameters: dict[str, Any] = Field(default_factory=dict)


class TalkActionDraft(ActionDraft):
    """Talk to character in same room."""

    action_type: Literal[ActionType.TALK] = ActionType.TALK
    target_id: CharacterId  # Target character
    parameters: dict[str, Any] = Field(default_factory=dict)  # May include "topic", "lore_fact_ids"


class ShoutActionDraft(ActionDraft):
    """Shout to adjacent rooms."""

    action_type: Literal[ActionType.SHOUT] = ActionType.SHOUT
    target_id: str | None = None  # Not used for shout
    parameters: dict[str, Any] = Field(default_factory=dict)  # "message", "direction"


class PhoneActionDraft(ActionDraft):
    """Use phone to contact character."""

    action_type: Literal[ActionType.PHONE] = ActionType.PHONE
    target_id: CharacterId
    parameters: dict[str, Any] = Field(default_factory=dict)  # "message"


class IntercomActionDraft(ActionDraft):
    """Use intercom in a zone."""

    action_type: Literal[ActionType.INTERCOM] = ActionType.INTERCOM
    target_id: ZoneId
    parameters: dict[str, Any] = Field(default_factory=dict)  # "message"


class ShareActionDraft(ActionDraft):
    """Share knowledge with another character."""

    action_type: Literal[ActionType.SHARE] = ActionType.SHARE
    target_id: CharacterId
    parameters: dict[str, Any] = Field(default_factory=dict)  # "lore_fact_ids", "insist"


class UseActionDraft(ActionDraft):
    """Use a prop."""

    action_type: Literal[ActionType.USE] = ActionType.USE
    target_id: PropId
    parameters: dict[str, Any] = Field(default_factory=dict)  # "method", "target"


# =============================================================================
# Hotel Action Drafts
# =============================================================================


class WhisperActionDraft(ActionDraft):
    """Hotel whispers to character."""

    action_type: Literal[ActionType.WHISPER] = ActionType.WHISPER
    actor_id: CharacterId  # Hotel uses a special ID or None
    target_id: CharacterId
    parameters: dict[str, Any] = Field(
        default_factory=dict
    )  # "content", "is_true", "related_lore_fact"


class ShowThingActionDraft(ActionDraft):
    """Hotel shows vision/hallucination."""

    action_type: Literal[ActionType.SHOW_THING] = ActionType.SHOW_THING
    actor_id: CharacterId
    target_id: CharacterId
    parameters: dict[str, Any] = Field(
        default_factory=dict
    )  # "description", "is_real", "sanity_impact"


class LockDoorActionDraft(ActionDraft):
    """Hotel locks/unlocks door."""

    action_type: Literal[ActionType.LOCK_DOOR] = ActionType.LOCK_DOOR
    actor_id: CharacterId
    target_id: RoomId
    parameters: dict[str, Any] = Field(default_factory=dict)  # "locked", "door_description"


class CorruptEchoActionDraft(ActionDraft):
    """Hotel corrupts NPC echo."""

    action_type: Literal[ActionType.CORRUPT_ECHO] = ActionType.CORRUPT_ECHO
    actor_id: CharacterId
    target_id: NPCId
    parameters: dict[str, Any] = Field(default_factory=dict)  # "new_mode", "trigger"


# =============================================================================
# Union Types
# =============================================================================

PlayerActionDraft = Union[
    MoveActionDraft,
    ExamineActionDraft,
    ReadJournalActionDraft,
    TalkActionDraft,
    ShoutActionDraft,
    PhoneActionDraft,
    IntercomActionDraft,
    ShareActionDraft,
    UseActionDraft,
]

HotelActionDraft = Union[
    WhisperActionDraft,
    ShowThingActionDraft,
    LockDoorActionDraft,
    CorruptEchoActionDraft,
]

AnyActionDraft = Union[PlayerActionDraft, HotelActionDraft]


# =============================================================================
# Validated Action Variants
# =============================================================================


class ValidatedMoveAction(ValidatedAction):
    action_type: Literal[ActionType.MOVE] = ActionType.MOVE
    target_id: RoomId
    from_room: RoomId
    via_zone: ZoneId | None = None
    path_valid: bool = True


class ValidatedExamineAction(ValidatedAction):
    action_type: Literal[ActionType.EXAMINE] = ActionType.EXAMINE
    target_id: PropId | RoomId
    accessible: bool = True
    lore_facts_revealed: list[LoreFactId] = Field(default_factory=list)


class ValidatedReadJournalAction(ValidatedAction):
    action_type: Literal[ActionType.READ_JOURNAL] = ActionType.READ_JOURNAL
    target_id: str
    entry_exists: bool = True
    author_id: CharacterId
    knowledge_gained: list[LoreFactId] = Field(default_factory=list)
    false_beliefs_gained: list[str] = Field(default_factory=list)


class ValidatedTalkAction(ValidatedAction):
    action_type: Literal[ActionType.TALK] = ActionType.TALK
    target_id: CharacterId
    same_room: bool = True
    knowledge_shared: list[LoreFactId] = Field(default_factory=list)


class ValidatedShoutAction(ValidatedAction):
    action_type: Literal[ActionType.SHOUT] = ActionType.SHOUT
    message: str
    heard_by: list[CharacterId] = Field(default_factory=list)
    line_degraded: bool = False


class ValidatedPhoneAction(ValidatedAction):
    action_type: Literal[ActionType.PHONE] = ActionType.PHONE
    target_id: CharacterId
    message: str
    line_cut: bool = False
    system_functional: bool = True


class ValidatedIntercomAction(ValidatedAction):
    action_type: Literal[ActionType.INTERCOM] = ActionType.INTERCOM
    target_id: ZoneId
    message: str
    heard_by: list[CharacterId] = Field(default_factory=list)
    system_degraded: bool = False


class ValidatedShareAction(ValidatedAction):
    action_type: Literal[ActionType.SHARE] = ActionType.SHARE
    target_id: CharacterId
    lore_fact_ids: list[LoreFactId] = Field(default_factory=list)
    target_believes: bool = True


class ValidatedUseAction(ValidatedAction):
    action_type: Literal[ActionType.USE] = ActionType.USE
    target_id: PropId
    prop_type: PropType
    effect: str = ""
    consumes_use: bool = False


# Hotel validated actions
class ValidatedWhisperAction(ValidatedAction):
    action_type: Literal[ActionType.WHISPER] = ActionType.WHISPER
    target_id: CharacterId
    content: str
    is_true: bool
    related_lore_fact: LoreFactId | None = None
    activity_points_spent: int = 1


class ValidatedShowThingAction(ValidatedAction):
    action_type: Literal[ActionType.SHOW_THING] = ActionType.SHOW_THING
    target_id: CharacterId
    description: str
    is_real: bool
    sanity_impact: int = 0
    activity_points_spent: int = 2


class ValidatedLockDoorAction(ValidatedAction):
    action_type: Literal[ActionType.LOCK_DOOR] = ActionType.LOCK_DOOR
    target_id: RoomId
    locked: bool
    door_description: str = ""
    activity_points_spent: int = 1


class ValidatedCorruptEchoAction(ValidatedAction):
    action_type: Literal[ActionType.CORRUPT_ECHO] = ActionType.CORRUPT_ECHO
    target_id: NPCId
    old_mode: str
    new_mode: str
    trigger: str
    activity_points_spent: int = 3


ValidatedPlayerAction = Union[
    ValidatedMoveAction,
    ValidatedExamineAction,
    ValidatedReadJournalAction,
    ValidatedTalkAction,
    ValidatedShoutAction,
    ValidatedPhoneAction,
    ValidatedIntercomAction,
    ValidatedShareAction,
    ValidatedUseAction,
]

ValidatedHotelAction = Union[
    ValidatedWhisperAction,
    ValidatedShowThingAction,
    ValidatedLockDoorAction,
    ValidatedCorruptEchoAction,
]

AnyValidatedAction = Union[ValidatedPlayerAction, ValidatedHotelAction]


# =============================================================================
# Helper Functions
# =============================================================================


def create_action_draft(action_type: ActionType, actor_id: CharacterId, **kwargs) -> ActionDraft:
    """Factory for creating action drafts."""
    return ActionDraft(action_type=action_type, actor_id=actor_id, **kwargs)


def validate_action_draft(draft: ActionDraft) -> list[ValidationError]:
    """Basic structural validation of an action draft."""
    errors = []

    if not draft.actor_id:
        errors.append(ValidationError("Actor ID is required", "actor_id", draft.actor_id))

    if draft.action_type in (
        ActionType.MOVE,
        ActionType.EXAMINE,
        ActionType.USE,
        ActionType.TALK,
        ActionType.PHONE,
        ActionType.INTERCOM,
        ActionType.SHARE,
        ActionType.READ_JOURNAL,
        ActionType.WHISPER,
        ActionType.SHOW_THING,
        ActionType.LOCK_DOOR,
        ActionType.CORRUPT_ECHO,
    ):
        if not draft.target_id:
            errors.append(
                ValidationError(
                    f"Target ID required for {draft.action_type}", "target_id", draft.target_id
                )
            )

    return errors
