"""Communication resolution for the Nightshift engine.

Handles talk, shout, phone, intercom, journal communication with degradation and witness determination.
Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..models import (
    GameState,
    CharacterSheet,
    CharacterId,
    ZoneId,
    RoomId,
    PropId,
    SessionId,
    TraceId,
    PropType,
    Room,
    Hazard,
)
from ..models.events import (
    CommunicationEvent,
    TalkEvent,
    ShoutEvent,
    PhoneEvent,
    IntercomEvent,
    JournalReadEvent,
    JournalWriteEvent,
    KnowledgeGainedEvent,
    KnowledgeSharedEvent,
    FalseBeliefFormedEvent,
    EventType,
    new_trace_id,
)
from ..rules.sanity_rift import apply_rift_change, inject_false_belief


@dataclass(frozen=True, slots=True)
class CommunicationResult:
    """Result of resolving a communication action."""
    events: list
    witnesses: list[CharacterId]
    knowledge_transferred: list[str]
    degraded: bool
    degraded_reason: Optional[str] = None


def resolve_communication(
    state: GameState,
    actor: CharacterSheet,
    channel: str,
    target_id: str,
    message: str,
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """
    Resolve a communication action.
    
    Channels: talk, shout, phone, intercom, journal
    Returns CommunicationResult with events, witnesses, and knowledge transfer.
    """
    if channel == "talk":
        return _resolve_talk(state, actor, CharacterId(target_id), message, round_number, **kwargs)
    elif channel == "shout":
        return _resolve_shout(state, actor, message, round_number, **kwargs)
    elif channel == "phone":
        return _resolve_phone(state, actor, CharacterId(target_id), message, round_number, **kwargs)
    elif channel == "intercom":
        return _resolve_intercom(state, actor, ZoneId(target_id), message, round_number, **kwargs)
    elif channel == "journal":
        return _resolve_journal_read(state, actor, target_id, round_number, **kwargs)
    elif channel == "share":
        return _resolve_share(state, actor, CharacterId(target_id), kwargs.get("lore_fact_ids", []), round_number, **kwargs)
    
    return CommunicationResult(
        events=[],
        witnesses=[],
        knowledge_transferred=[],
        degraded=False,
        degraded_reason="unknown_channel",
    )


def _resolve_talk(
    state: GameState,
    actor: CharacterSheet,
    target_id: CharacterId,
    message: str,
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """Resolve talk action (same room, direct communication)."""
    target = state.get_character(target_id)
    if not target:
        return CommunicationResult([], [], [], False, "target_not_found")

    # Determine knowledge transfer
    knowledge_transferred = []
    for fact_id in actor.knowledge.known_lore_facts:
        if fact_id not in target.knowledge.known_lore_facts:
            knowledge_transferred.append(fact_id)

    # Create events
    events = []

    # Talk event
    talk_event = TalkEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=target_id,
        topic=message,
        knowledge_shared=knowledge_transferred,
        elaboration=message,
        action_type="talk",
    )
    events.append(talk_event)

    # Communication event (generic)
    comm_event = CommunicationEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=[target_id],
        channel="talk",
        content=message,
        delivered=True,
        degraded=False,
    )
    events.append(comm_event)

    # Knowledge shared events
    for fact_id in knowledge_transferred:
        kg_event = KnowledgeGainedEvent(
            session_id=state.session_id,
            character_id=target_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_id=fact_id,
            source="talk",
            tier=LoreTier.TIER_0,  # Will be resolved by fact
        )
        events.append(kg_event)

    # Knowledge shared event
    if knowledge_transferred:
        ks_event = KnowledgeSharedEvent(
            session_id=state.session_id,
            from_id=actor.character_id,
            to_id=target_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_ids=knowledge_transferred,
            believed=True,  # Talk is generally believed
        )
        events.append(ks_event)

    return CommunicationResult(
        events=events,
        witnesses=[target_id],
        knowledge_transferred=knowledge_transferred,
        degraded=False,
    )


def _resolve_shout(
    state: GameState,
    actor: CharacterSheet,
    message: str,
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """Resolve shout action (adjacent rooms, degraded by storm)."""
    current_room = state.get_room(actor.location.room_id)
    if not current_room:
        return CommunicationResult([], [], [], False, "actor_not_in_room")

    # Determine witnesses
    witnesses = []
    
    # Current room
    for char in state.get_characters_in_room(actor.location.room_id):
        if char.character_id != actor.character_id:
            witnesses.append(char.character_id)

    # Adjacent rooms
    for direction, adj_room_id in current_room.connected_room_ids.items():
        adj_room = state.get_room(adj_room_id)
        if adj_room:
            for char in state.get_characters_in_room(adj_room_id):
                if char.character_id != actor.character_id:
                    witnesses.append(char.character_id)

    # Check degradation
    degraded = state.storm.current_stage >= 2
    degraded_reason = "storm" if degraded else None

    events = []

    # Shout event
    shout_event = ShoutEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        message=message,
        heard_by=witnesses,
        action_type="shout",
        target_id=None,
        elaboration=message,
    )
    events.append(shout_event)

    # Communication event
    comm_event = CommunicationEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=witnesses,
        channel="shout",
        content=message,
        delivered=len(witnesses) > 0,
        degraded=degraded,
    )
    events.append(comm_event)

    # Knowledge transfer (shout only transfers what's in the message, not full knowledge)
    # In practice, this would be parsed from the message - for now, no auto-transfer
    knowledge_transferred = []

    return CommunicationResult(
        events=events,
        witnesses=witnesses,
        knowledge_transferred=knowledge_transferred,
        degraded=degraded,
        degraded_reason=degraded_reason,
    )


def _resolve_phone(
    state: GameState,
    actor: CharacterSheet,
    target_id: CharacterId,
    message: str,
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """Resolve phone action (requires working phone lines)."""
    target = state.get_character(target_id)
    if not target:
        return CommunicationResult([], [], [], False, "target_not_found")

    # Check phone line status
    line_status = get_phone_line_status(state)
    line_cut = not line_status["functional"]
    
    # Check both rooms have phones
    actor_room = state.get_room(actor.location.room_id)
    target_room = state.get_room(target.location.room_id)
    
    actor_has_phone = _room_has_prop_type(actor_room, PropType.PHONE, state) if actor_room else False
    target_has_phone = _room_has_prop_type(target_room, PropType.PHONE, state) if target_room else False

    if not actor_has_phone or not target_has_phone or line_cut:
        # Failed call
        events = []
        
        phone_event = PhoneEvent(
            session_id=state.session_id,
            actor_id=actor.character_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            target_id=target_id,
            message=message,
            line_cut=True,
            action_type="phone",
            elaboration=message,
        )
        events.append(phone_event)

        comm_event = CommunicationEvent(
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            from_id=actor.character_id,
            to_ids=[target_id],
            channel="phone",
            content=message,
            delivered=False,
            degraded=True,
        )
        events.append(comm_event)

        return CommunicationResult(
            events=events,
            witnesses=[],
            knowledge_transferred=[],
            degraded=True,
            degraded_reason="phone_lines_down" if line_cut else "no_phone",
        )

    # Successful call
    witnesses = [target_id]
    
    events = []
    
    phone_event = PhoneEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=target_id,
        message=message,
        line_cut=False,
        action_type="phone",
        elaboration=message,
    )
    events.append(phone_event)

    comm_event = CommunicationEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=[target_id],
        channel="phone",
        content=message,
        delivered=True,
        degraded=state.storm.current_stage >= 1,  # Static on line
    )
    events.append(comm_event)

    # Phone can transfer knowledge if specified
    knowledge_transferred = kwargs.get("lore_fact_ids", [])

    return CommunicationResult(
        events=events,
        witnesses=witnesses,
        knowledge_transferred=knowledge_transferred,
        degraded=state.storm.current_stage >= 1,
        degraded_reason="storm_static" if state.storm.current_stage >= 1 else None,
    )


def _resolve_intercom(
    state: GameState,
    actor: CharacterSheet,
    zone_id: ZoneId,
    message: str,
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """Resolve intercom action (zone-wide, requires intercom system)."""
    # Check intercom status
    intercom_status = get_intercom_status(state, zone_id)
    system_degraded = not intercom_status["functional"]

    # Check current room has intercom
    actor_room = state.get_room(actor.location.room_id)
    has_intercom = _room_has_prop_type(actor_room, PropType.INTERCOM, state) if actor_room else False

    if not has_intercom or system_degraded:
        events = []
        
        intercom_event = IntercomEvent(
            session_id=state.session_id,
            actor_id=actor.character_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            zone_id=zone_id,
            message=message,
            heard_by=[],
            system_degraded=True,
            action_type="intercom",
            target_id=str(zone_id),
            elaboration=message,
        )
        events.append(intercom_event)

        return CommunicationResult(
            events=events,
            witnesses=[],
            knowledge_transferred=[],
            degraded=True,
            degraded_reason="no_intercom" if not has_intercom else "system_degraded",
        )

    # Determine witnesses in zone
    witnesses = []
    zone = state.get_zone(zone_id)
    if zone:
        for char in state.get_characters_in_zone(zone_id):
            if char.character_id != actor.character_id:
                witnesses.append(char.character_id)

    events = []
    
    intercom_event = IntercomEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        zone_id=zone_id,
        message=message,
        heard_by=witnesses,
        system_degraded=system_degraded,
        action_type="intercom",
        target_id=str(zone_id),
        elaboration=message,
    )
    events.append(intercom_event)

    comm_event = CommunicationEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=witnesses,
        channel="intercom",
        content=message,
        delivered=len(witnesses) > 0,
        degraded=system_degraded or state.storm.current_stage >= 2,
    )
    events.append(comm_event)

    return CommunicationResult(
        events=events,
        witnesses=witnesses,
        knowledge_transferred=[],
        degraded=system_degraded or state.storm.current_stage >= 2,
        degraded_reason="system_degraded" if system_degraded else ("storm" if state.storm.current_stage >= 2 else None),
    )


def _resolve_share(
    state: GameState,
    actor: CharacterSheet,
    target_id: CharacterId,
    lore_fact_ids: list[str],
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """Resolve share knowledge action (explicit knowledge transfer)."""
    target = state.get_character(target_id)
    if not target:
        return CommunicationResult([], [], [], False, "target_not_found")

    # Filter to facts actor actually knows
    known_facts = [fid for fid in lore_fact_ids if fid in actor.knowledge.known_lore_facts]

    # Target believes based on trust/rift
    rift = actor.rift.get(target_id, 50)
    target_believes = rift < 60  # Trust threshold

    # If target doesn't believe, they might form a false belief
    events = []
    knowledge_transferred = []

    if target_believes:
        knowledge_transferred = known_facts
        
        # Knowledge shared event
        ks_event = KnowledgeSharedEvent(
            session_id=state.session_id,
            from_id=actor.character_id,
            to_id=target_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_ids=known_facts,
            believed=True,
        )
        events.append(ks_event)

        # Knowledge gained events
        for fact_id in known_facts:
            kg_event = KnowledgeGainedEvent(
                session_id=state.session_id,
                character_id=target_id,
                trace_id=new_trace_id(),
                round_number=round_number,
                lore_fact_id=fact_id,
                source="share",
                tier=LoreTier.TIER_0,
            )
            events.append(kg_event)
    else:
        # Target disbelieves - potential rift increase
        rift_result = apply_rift_change(
            actor, target_id, 5, "disbelieved_sharing", state, round_number
        )
        events.extend(rift_result.events)
        
        # Target might form false belief that actor is lying
        fb_event = inject_false_belief(
            target,
            f"{actor.name} is lying to me about {len(known_facts)} things",
            "disbelief",
            state,
            round_number,
        )
        events.append(fb_event)

    # Communication event
    comm_event = CommunicationEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=[target_id],
        channel="share",
        content=f"Shared {len(known_facts)} facts",
        delivered=True,
        degraded=not target_believes,
    )
    events.append(comm_event)

    return CommunicationResult(
        events=events,
        witnesses=[target_id],
        knowledge_transferred=knowledge_transferred,
        degraded=not target_believes,
        degraded_reason="disbelief" if not target_believes else None,
    )


def _resolve_journal_read(
    state: GameState,
    actor: CharacterSheet,
    entry_id: str,
    round_number: int,
    **kwargs,
) -> CommunicationResult:
    """Resolve reading a journal entry."""
    entry = state.all_journal_entries.get(entry_id)
    if not entry:
        return CommunicationResult([], [], [], False, "entry_not_found")

    # Knowledge from entry
    knowledge_gained = entry.lore_fact_ids
    false_beliefs_gained = entry.false_beliefs_referenced

    events = []

    # Journal read event
    read_event = JournalReadEvent(
        session_id=state.session_id,
        reader_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        entry_id=entry_id,
        author_id=entry.author_id,
        knowledge_gained=knowledge_gained,
        false_beliefs_gained=false_beliefs_gained,
        action_type="read_journal",
        target_id=entry_id,
        elaboration=f"Read journal entry by {entry.author_id}",
    )
    events.append(read_event)

    # Knowledge gained events
    for fact_id in knowledge_gained:
        kg_event = KnowledgeGainedEvent(
            session_id=state.session_id,
            character_id=actor.character_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_id=fact_id,
            source="journal",
            tier=LoreTier.TIER_0,
        )
        events.append(kg_event)

    # False belief events
    for belief in false_beliefs_gained:
        fb_event = FalseBeliefFormedEvent(
            session_id=state.session_id,
            character_id=actor.character_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            belief_content=belief,
            source="journal",
        )
        events.append(fb_event)

    return CommunicationResult(
        events=events,
        witnesses=[actor.character_id],
        knowledge_transferred=knowledge_gained,
        degraded=False,
    )


def get_phone_line_status(state: GameState) -> dict:
    """Get phone line status based on storm and hotel state."""
    if state.storm.current_stage >= 2:
        return {
            "functional": False,
            "reason": "storm_damage",
            "notes": ["Phone lines cut by storm"],
        }
    
    if state.storm.current_stage >= 1:
        return {
            "functional": True,
            "reason": "degraded",
            "notes": ["Static on lines", "Intermittent connectivity"],
        }
    
    # Check if hotel has cut lines
    if state.hotel.activity_points > 15:
        return {
            "functional": False,
            "reason": "hotel_interference",
            "notes": ["Hotel has severed lines"],
        }
    
    return {
        "functional": True,
        "reason": "normal",
        "notes": [],
    }


def get_intercom_status(state: GameState, zone_id: ZoneId) -> dict:
    """Get intercom system status for a zone."""
    zone = state.get_zone(zone_id)
    if not zone:
        return {
            "functional": False,
            "reason": "zone_not_found",
            "notes": [],
        }
    
    # Check zone activity
    zone_activity = state.hotel.activity_level_by_zone.get(zone_id, 0)
    
    if zone_activity > 70:
        return {
            "functional": False,
            "reason": "hotel_corruption",
            "notes": ["Intercom system corrupted by hotel influence"],
        }
    elif zone_activity > 40:
        return {
            "functional": True,
            "reason": "degraded",
            "notes": ["Static and distortion", "Hotel interference detected"],
        }
    elif state.storm.current_stage >= 3:
        return {
            "functional": False,
            "reason": "power_failure",
            "notes": ["No power for intercom system"],
        }
    elif state.storm.current_stage >= 2:
        return {
            "functional": True,
            "reason": "degraded",
            "notes": ["Static on system", "Power fluctuating"],
        }
    
    return {
        "functional": True,
        "reason": "normal",
        "notes": [],
    }


def calculate_degradation(state: GameState, channel: str) -> tuple[bool, Optional[str]]:
    """Calculate if a communication channel is degraded."""
    if channel == "phone":
        status = get_phone_line_status(state)
        return not status["functional"], status["reason"] if not status["functional"] else None
    elif channel == "intercom":
        # Intercom status depends on zone - would need zone context
        return state.storm.current_stage >= 2, "storm" if state.storm.current_stage >= 2 else None
    elif channel == "shout":
        return state.storm.current_stage >= 2, "storm" if state.storm.current_stage >= 2 else None
    elif channel in ("talk", "share"):
        return False, None
    return False, None


def determine_witnesses(
    state: GameState,
    actor: CharacterSheet,
    channel: str,
    target_zone: Optional[ZoneId] = None,
    target_room: Optional[RoomId] = None,
) -> list[CharacterId]:
    """Determine who witnesses a communication."""
    witnesses = []
    
    if channel == "talk":
        # Same room only
        for char in state.get_characters_in_room(actor.location.room_id):
            if char.character_id != actor.character_id:
                witnesses.append(char.character_id)
    
    elif channel == "shout":
        # Current room + adjacent rooms
        current_room = state.get_room(actor.location.room_id)
        if current_room:
            for char in state.get_characters_in_room(actor.location.room_id):
                if char.character_id != actor.character_id:
                    witnesses.append(char.character_id)
            for direction, adj_room_id in current_room.connected_room_ids.items():
                for char in state.get_characters_in_room(adj_room_id):
                    if char.character_id != actor.character_id:
                        witnesses.append(char.character_id)
    
    elif channel == "phone":
        # Target only (if line works)
        pass  # Target determined by caller
    
    elif channel == "intercom":
        # All characters in zone
        if target_zone:
            for char in state.get_characters_in_zone(target_zone):
                if char.character_id != actor.character_id:
                    witnesses.append(char.character_id)
    
    return witnesses


def _room_has_prop_type(room: Optional[Room], prop_type: PropType, state: GameState) -> bool:
    """Check if a room has a prop of a specific type."""
    if not room:
        return False
    for prop in state.get_props_in_room(room.room_id):
        if prop.prop_type == prop_type:
            return True
    return False


# Need to import LoreTier
from ..models import LoreTier