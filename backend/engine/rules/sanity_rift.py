"""Sanity and Rift mechanics for the Nightshift engine.

Handles sanity damage, rift/trust changes, false belief injection, and threshold effects.
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..models import (
    GameState,
    CharacterSheet,
    CharacterId,
    LoreFactId,
    SanityLevel,
    RiftLevel,
    TrustLevel,
    FalseBelief,
    KnowledgeSet,
    EngineError,
    PreconditionError,
)
from ..models.events import (
    SanityEvent,
    RiftEvent,
    TrustChangeEvent,
    FalseBeliefFormedEvent,
    KnowledgeGainedEvent,
    EventType,
    SessionId,
    TraceId,
    new_trace_id,
)
from .revelation import check_tier_crossing, apply_tier_crossing_cost


@dataclass(frozen=True, slots=True)
class SanityResult:
    """Result of applying sanity cost."""
    new_sanity: int
    old_level: SanityLevel
    new_level: SanityLevel
    level_changed: bool
    triggered_revelation: Optional[LoreFactId] = None
    events: list = None  # List of generated events


@dataclass(frozen=True, slots=True)
class RiftResult:
    """Result of applying rift change."""
    new_rift: int
    old_level: RiftLevel
    new_level: RiftLevel
    level_changed: bool
    events: list = None


def apply_sanity_cost(
    character: CharacterSheet,
    delta: int,
    cause: str,
    state: GameState,
    round_number: int,
    triggered_revelation: Optional[LoreFactId] = None,
) -> SanityResult:
    """
    Apply sanity damage/recovery to a character.
    
    Returns SanityResult with new sanity, level changes, and any triggered effects.
    Negative delta = sanity loss, positive = recovery (rare).
    """
    old_sanity = character.sanity
    old_level = character.get_sanity_level()
    
    # Apply delta with clamping
    new_sanity = max(0, min(character.max_sanity, old_sanity + delta))
    new_level = _get_sanity_level_from_value(new_sanity)
    
    # Check for level change
    level_changed = new_level != old_level
    
    # Check for revelation trigger at thresholds
    revelation_triggered = None
    if level_changed and new_level.value > old_level.value:  # Level worsened (higher enum value = worse)
        # Sanity thresholds that can trigger revelations/false beliefs
        if new_level in (SanityLevel.FRAGILE, SanityLevel.BREAKING, SanityLevel.SHATTERED):
            revelation_triggered = _check_sanity_revelation_trigger(character, new_level, state)

    # Create events
    events = []
    
    sanity_event = SanityEvent(
        session_id=state.session_id,
        character_id=character.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        delta=delta,
        current_sanity=new_sanity,
        cause=cause,
        triggered_revelation=revelation_triggered,
    )
    events.append(sanity_event)

    # If level changed to worse, add false belief chance
    if level_changed and new_level.value > old_level.value:
        # Check if we should inject a false belief
        if new_level in (SanityLevel.FRAGILE, SanityLevel.BREAKING, SanityLevel.SHATTERED):
            # This will be handled by inject_false_belief if called separately
            pass

    return SanityResult(
        new_sanity=new_sanity,
        old_level=old_level,
        new_level=new_level,
        level_changed=level_changed,
        triggered_revelation=revelation_triggered,
        events=events,
    )


def apply_rift_change(
    character: CharacterSheet,
    target_id: CharacterId,
    delta: int,
    cause: str,
    state: GameState,
    round_number: int,
) -> RiftResult:
    """
    Apply rift/trust change between two characters.
    
    Rift is 0-100 (higher = more rift = less trust).
    Trust is 100-rift (higher = more trust).
    Negative delta = trust gained (rift reduced), positive = trust lost (rift increased).
    """
    old_rift = character.rift.get(target_id, 0)
    old_level = _get_rift_level_from_value(old_rift)
    
    # Apply delta with clamping
    new_rift = max(0, min(100, old_rift + delta))
    new_level = _get_rift_level_from_value(new_rift)
    level_changed = new_level != old_level
    
    # Trust is inverse
    old_trust = 100 - old_rift
    new_trust = 100 - new_rift
    
    # Create events
    events = []
    
    rift_event = RiftEvent(
        session_id=state.session_id,
        character_id=character.character_id,
        target_id=target_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        delta=delta,
        current_rift=new_rift,
        cause=cause,
    )
    events.append(rift_event)
    
    trust_event = TrustChangeEvent(
        session_id=state.session_id,
        character_id=character.character_id,
        target_id=target_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        delta=-delta,  # Trust change is inverse
        current_trust=new_trust,
        cause=cause,
    )
    events.append(trust_event)
    
    return RiftResult(
        new_rift=new_rift,
        old_level=old_level,
        new_level=new_level,
        level_changed=level_changed,
        events=events,
    )


def inject_false_belief(
    character: CharacterSheet,
    belief_content: str,
    source: str,
    state: GameState,
    round_number: int,
    related_lore_fact: Optional[LoreFactId] = None,
    strength: int = 100,
    is_explicit: bool = True,
) -> FalseBeliefFormedEvent:
    """
    Inject a false belief into a character's knowledge.
    
    Returns the FalseBeliefFormedEvent for the event log.
    """
    belief = FalseBelief(
        belief_id=f"belief_{len(character.knowledge.false_beliefs)}_{round_number}",
        content=belief_content,
        source=source,
        formed_round=round_number,
        strength=strength,
        related_lore_fact=related_lore_fact,
        is_explicit=is_explicit,
    )
    
    event = FalseBeliefFormedEvent(
        session_id=state.session_id,
        character_id=character.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        belief_content=belief_content,
        source=source,
        related_lore_fact=related_lore_fact,
    )
    
    return event


def check_sanity_thresholds(
    character: CharacterSheet,
    state: GameState,
) -> list[str]:
    """
    Check sanity thresholds for special effects.
    
    Returns list of triggered effects.
    """
    effects = []
    sanity = character.sanity
    level = character.get_sanity_level()
    
    if level == SanityLevel.SHATTERED:
        effects.append("identity_fragmentation")
        effects.append("reality_dissociation")
    elif level == SanityLevel.BREAKING:
        effects.append("hallucination_vulnerability")
        effects.append("false_belief_susceptibility")
    elif level == SanityLevel.FRAGILE:
        effects.append("increased_suggestibility")
        effects.append("memory_gaps")
    elif level == SanityLevel.SHAKEN:
        effects.append("heightened_anxiety")
        effects.append("perceptual_distortions")
    
    return effects


def get_sanity_level(sanity: int) -> SanityLevel:
    """Get sanity level from numeric value."""
    return _get_sanity_level_from_value(sanity)


def _get_sanity_level_from_value(sanity: int) -> SanityLevel:
    """Convert numeric sanity to SanityLevel enum."""
    if sanity >= 80:
        return SanityLevel.STABLE
    elif sanity >= 60:
        return SanityLevel.SHAKEN
    elif sanity >= 40:
        return SanityLevel.FRAGILE
    elif sanity >= 20:
        return SanityLevel.BREAKING
    return SanityLevel.SHATTERED


def _get_rift_level_from_value(rift: int) -> RiftLevel:
    """Convert numeric rift to RiftLevel enum."""
    if rift <= 20:
        return RiftLevel.CLOSE
    elif rift <= 40:
        return RiftLevel.ALLIED
    elif rift <= 60:
        return RiftLevel.NEUTRAL
    elif rift <= 80:
        return RiftLevel.DISTANT
    return RiftLevel.HOSTILE


def _get_trust_level_from_value(trust: int) -> TrustLevel:
    """Convert numeric trust to TrustLevel enum."""
    if trust >= 90:
        return TrustLevel.IMPLICIT
    elif trust >= 70:
        return TrustLevel.STRONG
    elif trust >= 50:
        return TrustLevel.MODERATE
    elif trust >= 30:
        return TrustLevel.WEAK
    return TrustLevel.NONE


def _check_sanity_revelation_trigger(
    character: CharacterSheet,
    new_level: SanityLevel,
    state: GameState,
) -> Optional[LoreFactId]:
    """Check if sanity level change triggers a revelation."""
    # This would check the revelation DAG for facts with sanity_cost
    # that become revealable when sanity drops below threshold
    # For now, return None - this is scenario-specific
    return None


def calculate_sanity_cost_for_revelation(
    fact: any,  # LoreFact
    character: CharacterSheet,
    dag: any,  # RevelationDAG
) -> int:
    """Calculate sanity cost for learning a fact, including tier crossing."""
    base_cost = fact.sanity_cost if hasattr(fact, 'sanity_cost') else 0
    
    # Check tier crossing costs
    if hasattr(fact, 'tier'):
        crossings = check_tier_crossing(character, fact.tier)
        for from_tier, to_tier in crossings:
            sanity_cross, _ = apply_tier_crossing_cost(character, from_tier, to_tier, dag)
            base_cost += sanity_cross
    
    # Modifier based on current sanity level
    level = character.get_sanity_level()
    if level == SanityLevel.FRAGILE:
        base_cost = int(base_cost * 1.5)
    elif level == SanityLevel.BREAKING:
        base_cost = int(base_cost * 2)
    elif level == SanityLevel.SHATTERED:
        base_cost = int(base_cost * 3)
    
    return base_cost


def calculate_rift_cost_for_betrayal(
    actor: CharacterSheet,
    target: CharacterSheet,
    severity: str,  # "minor", "major", "ultimate"
) -> int:
    """Calculate rift cost for betrayal actions."""
    base_costs = {
        "minor": 10,
        "major": 30,
        "ultimate": 60,
    }
    base = base_costs.get(severity, 10)
    
    # Modifier based on current trust
    current_trust = actor.trust.get(target.character_id, 50)
    if current_trust >= 70:  # High trust = bigger betrayal impact
        base = int(base * 1.5)
    elif current_trust <= 30:  # Low trust = smaller impact
        base = int(base * 0.5)
    
    return base


def apply_mutual_rift_change(
    char1: CharacterSheet,
    char2: CharacterSheet,
    delta: int,
    cause: str,
    state: GameState,
    round_number: int,
) -> tuple[RiftResult, RiftResult]:
    """Apply symmetric rift change between two characters."""
    result1 = apply_rift_change(char1, char2.character_id, delta, cause, state, round_number)
    result2 = apply_rift_change(char2, char1.character_id, delta, cause, state, round_number)
    return (result1, result2)


def get_rift_description(rift: int) -> str:
    """Get narrative description of rift level."""
    if rift <= 20:
        return "You trust them implicitly."
    elif rift <= 40:
        return "You're close allies."
    elif rift <= 60:
        return "You're on neutral terms."
    elif rift <= 80:
        return "You're wary of them."
    return "You deeply distrust them."


def get_trust_description(trust: int) -> str:
    """Get narrative description of trust level."""
    if trust >= 90:
        return "Implicit trust - you'd trust them with your life."
    elif trust >= 70:
        return "Strong trust - reliable partner."
    elif trust >= 50:
        return "Moderate trust - cautious cooperation."
    elif trust >= 30:
        return "Weak trust - suspicious of motives."
    return "No trust - expect betrayal."