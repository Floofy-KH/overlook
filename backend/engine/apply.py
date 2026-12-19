"""Action application for the Nightshift engine.

Central dispatcher: apply(ValidatedAction, GameState) -> list[GameEvent].
Mutates state via events. Pure domain logic - no framework imports, no I/O, no LLM calls.
"""

from __future__ import annotations

from .models import (
    ActionType,
    CharacterSheet,
    EventType,
    GameState,
    LoreTier,
    PropType,
    ValidatedAction,
    new_trace_id,
)
from .models.actions import (
    AnyValidatedAction,
    ValidatedCorruptEchoAction,
    ValidatedExamineAction,
    ValidatedIntercomAction,
    ValidatedLockDoorAction,
    ValidatedMoveAction,
    ValidatedPhoneAction,
    ValidatedReadJournalAction,
    ValidatedShareAction,
    ValidatedShoutAction,
    ValidatedShowThingAction,
    ValidatedTalkAction,
    ValidatedUseAction,
    ValidatedWhisperAction,
)
from .models.events import (
    CorruptEchoEvent,
    ExamineEvent,
    FalseBeliefFormedEvent,
    GameEvent,
    IntercomEvent,
    KnowledgeGainedEvent,
    KnowledgeSharedEvent,
    LockDoorEvent,
    MoveEvent,
    PhoneEvent,
    ReadJournalEvent,
    RevelationEvent,
    ShareEvent,
    ShoutEvent,
    ShowThingEvent,
    TalkEvent,
    TierCrossingEvent,
    UseEvent,
    WhisperEvent,
    create_event,
)
from .models.ids import JournalId
from .models.npc import BeliefMode
from .rules.clocks import tick_clocks
from .rules.hotel_economy import (
    apply_player_action_hotel_gain,
    spend_activity_points,
)
from .rules.revelation import evaluate_revelations
from .rules.sanity_rift import (
    apply_rift_change,
    apply_sanity_cost,
    inject_false_belief,
)


def apply_action(
    validated_action: AnyValidatedAction,
    state: GameState,
) -> list[GameEvent]:
    """
    Central action dispatcher.

    Applies a validated action to the game state, returning a list of generated events.
    The caller is responsible for folding these events into the state.
    """
    events = []
    round_number = state.round_number
    actor = state.get_character(validated_action.actor_id)

    if not actor:
        return [create_error_event(state, validated_action, "Actor not found", round_number)]

    # Apply hotel activity gain from player action (if applicable)
    if validated_action.action_type in (
        ActionType.MOVE,
        ActionType.EXAMINE,
        ActionType.READ_JOURNAL,
        ActionType.TALK,
        ActionType.SHOUT,
        ActionType.PHONE,
        ActionType.INTERCOM,
        ActionType.SHARE,
        ActionType.USE,
    ):
        hotel_gain_event = apply_player_action_hotel_gain(
            state, validated_action.action_type, actor, round_number
        )
        if hotel_gain_event:
            events.append(hotel_gain_event)

    # Dispatch to action-specific handler
    if validated_action.action_type == ActionType.MOVE:
        events.extend(_apply_move(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.EXAMINE:
        events.extend(_apply_examine(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.READ_JOURNAL:
        events.extend(_apply_read_journal(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.TALK:
        events.extend(_apply_talk(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.SHOUT:
        events.extend(_apply_shout(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.PHONE:
        events.extend(_apply_phone(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.INTERCOM:
        events.extend(_apply_intercom(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.SHARE:
        events.extend(_apply_share(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.USE:
        events.extend(_apply_use(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.WHISPER:
        events.extend(_apply_whisper(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.SHOW_THING:
        events.extend(_apply_show_thing(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.LOCK_DOOR:
        events.extend(_apply_lock_door(validated_action, state, actor, round_number))
    elif validated_action.action_type == ActionType.CORRUPT_ECHO:
        events.extend(_apply_corrupt_echo(validated_action, state, actor, round_number))

    # After action, check for revelations
    revelation_results = evaluate_revelations(actor, state, validated_action.action_type.value, {})
    current_sanity = actor.sanity
    current_rift = dict(actor.rift)
    for fact_id in revelation_results.newly_revealable:
        fact = state.revelation_dag.nodes.get(fact_id) if state.revelation_dag else None
        if fact:
            rev_event = RevelationEvent(
                session_id=state.session_id,
                character_id=actor.character_id,
                trace_id=new_trace_id(),
                round_number=round_number,
                lore_fact_id=fact_id,
                tier=fact.tier,
                trigger=validated_action.action_type.value,
                sanity_cost=fact.sanity_cost,
                rift_cost=fact.rift_cost,
            )
            events.append(rev_event)

            # Knowledge gained event
            kg_event = KnowledgeGainedEvent(
                session_id=state.session_id,
                character_id=actor.character_id,
                trace_id=new_trace_id(),
                round_number=round_number,
                lore_fact_id=fact_id,
                source=validated_action.action_type.value,
                tier=fact.tier,
            )
            events.append(kg_event)

            # Apply sanity cost if any
            if fact.sanity_cost > 0:
                sanity_result = apply_sanity_cost(
                    actor.model_copy(update={"sanity": current_sanity}),
                    -fact.sanity_cost,
                    f"revelation_{fact.title}",
                    state,
                    round_number,
                    fact_id,
                )
                current_sanity = sanity_result.new_sanity
                events.extend(sanity_result.events)

            # Apply the fact's rift cost to a deterministic relationship.
            if fact.rift_cost > 0:
                other_character_ids = sorted(
                    (
                        character_id
                        for character_id in state.characters
                        if character_id != actor.character_id
                    ),
                    key=str,
                )
                max_rift_target = (
                    min(current_rift.items(), key=lambda item: (-item[1], str(item[0])))[0]
                    if current_rift
                    else other_character_ids[0]
                    if other_character_ids
                    else None
                )
                if max_rift_target is not None:
                    rift_result = apply_rift_change(
                        actor.model_copy(update={"rift": current_rift}),
                        max_rift_target,
                        fact.rift_cost,
                        f"revelation_{fact.title}",
                        state,
                        round_number,
                    )
                    current_rift[max_rift_target] = rift_result.new_rift
                    events.extend(rift_result.events)

    # Check for tier crossings
    # Tier-crossing costs are separate from each fact's own revelation cost.
    if state.revelation_dag and revelation_results.newly_revealable:
        max_tier_before_revelation = max(
            (int(tier) for tier, crossed in actor.knowledge.revealed_tiers.items() if crossed),
            default=-1,
        )
        for from_tier, to_tier in dict.fromkeys(revelation_results.tier_crossings):
            tier_cost = state.revelation_dag.get_tier_crossing_cost(from_tier, to_tier)
            if not tier_cost:
                continue
            if tier_cost.base_sanity_cost > 0 and from_tier.value >= max_tier_before_revelation:
                sanity_result = apply_sanity_cost(
                    actor.model_copy(update={"sanity": current_sanity}),
                    -tier_cost.base_sanity_cost,
                    f"tier_crossing_{from_tier.value}_to_{to_tier.value}",
                    state,
                    round_number,
                )
                current_sanity = sanity_result.new_sanity
                events.extend(sanity_result.events)
            if tier_cost.base_rift_cost > 0 and from_tier.value >= max_tier_before_revelation:
                other_character_ids = sorted(
                    (
                        character_id
                        for character_id in state.characters
                        if character_id != actor.character_id
                    ),
                    key=str,
                )
                target_id = (
                    min(current_rift.items(), key=lambda item: (-item[1], str(item[0])))[0]
                    if current_rift
                    else other_character_ids[0]
                    if other_character_ids
                    else None
                )
                if target_id is not None:
                    rift_result = apply_rift_change(
                        actor.model_copy(update={"rift": current_rift}),
                        target_id,
                        tier_cost.base_rift_cost,
                        f"tier_crossing_{from_tier.value}_to_{to_tier.value}",
                        state,
                        round_number,
                    )
                    current_rift[target_id] = rift_result.new_rift
                    events.extend(rift_result.events)

    for from_tier, to_tier in revelation_results.tier_crossings:
        tc_event = TierCrossingEvent(
            session_id=state.session_id,
            character_id=actor.character_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            from_tier=from_tier,
            to_tier=to_tier,
            crossing_cost_paid=True,
        )
        events.append(tc_event)

    return events


def _apply_move(
    action: ValidatedMoveAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply move action."""
    from_room = state.get_room(action.from_room)
    to_room = state.get_room(action.target_id)

    if not from_room or not to_room:
        return []

    # Create move event
    move_event = MoveEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_room=action.from_room,
        to_room=action.target_id,
        via_zone=action.via_zone,
        action_type="move",
        target_id=str(action.target_id),
        elaboration=action.elaboration,
    )

    return [move_event]


def _apply_examine(
    action: ValidatedExamineAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply examine action."""
    target_id = action.target_id
    lore_facts = action.lore_facts_revealed

    # Create examine event
    examine_event = ExamineEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=target_id,
        revelations=lore_facts,
        action_type="examine",
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [examine_event]

    # Knowledge gained events for each revealed fact
    for fact_id in lore_facts:
        kg_event = KnowledgeGainedEvent(
            session_id=state.session_id,
            character_id=actor.character_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_id=fact_id,
            source="examine",
            tier=LoreTier.TIER_0,  # Will be determined by fact
        )
        events.append(kg_event)

    return events


def _apply_read_journal(
    action: ValidatedReadJournalAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply read journal action."""
    entry_id = JournalId(action.target_id)
    knowledge_gained = action.knowledge_gained
    false_beliefs_gained = action.false_beliefs_gained

    # Get entry for author
    entry = state.all_journal_entries.get(entry_id)
    author_id = entry.author_id if entry else actor.character_id

    # Create read journal event
    read_event = ReadJournalEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        journal_entry_id=entry_id,
        author_id=author_id,
        knowledge_gained=knowledge_gained,
        false_beliefs_gained=false_beliefs_gained,
        action_type="read_journal",
        target_id=entry_id,
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [read_event]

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

    return events


def _apply_talk(
    action: ValidatedTalkAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply talk action."""
    target_id = action.target_id
    knowledge_shared = action.knowledge_shared

    # Create talk event
    talk_event = TalkEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=target_id,
        topic=action.elaboration,
        knowledge_shared=knowledge_shared,
        action_type="talk",
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [talk_event]

    # Knowledge shared events
    for fact_id in knowledge_shared:
        ks_event = KnowledgeSharedEvent(
            session_id=state.session_id,
            from_id=actor.character_id,
            to_id=target_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_ids=[fact_id],
            believed=True,
        )
        events.append(ks_event)

        kg_event = KnowledgeGainedEvent(
            session_id=state.session_id,
            character_id=target_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_id=fact_id,
            source="talk",
            tier=LoreTier.TIER_0,
        )
        events.append(kg_event)

    # Communication event for talk (same room)
    comm_event = create_event(
        EventType.COMMUNICATION,
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=[target_id],
        channel="talk",
        content=f"Discussed {action.elaboration}",
        delivered=True,
        degraded=False,
    )
    events.append(comm_event)

    return events


def _apply_shout(
    action: ValidatedShoutAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply shout action."""
    shout_event = ShoutEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        message=action.message,
        heard_by=action.heard_by,
        action_type="shout",
        target_id=None,
        elaboration=action.elaboration,
    )

    # Communication event for shout
    comm_event = create_event(
        EventType.COMMUNICATION,
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=action.heard_by,
        channel="shout",
        content=action.message,
        delivered=len(action.heard_by) > 0,
        degraded=action.line_degraded,
    )
    events = [shout_event, comm_event]

    return events


def _apply_phone(
    action: ValidatedPhoneAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply phone action."""
    phone_event = PhoneEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=action.target_id,
        message=action.message,
        line_cut=action.line_cut,
        failure_reason=action.failure_reason,
        action_type="phone",
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [phone_event]

    # If line not cut, add communication event
    if not action.line_cut:
        comm_event = create_event(
            EventType.COMMUNICATION,
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            from_id=actor.character_id,
            to_ids=[action.target_id],
            channel="phone",
            content=action.message,
            delivered=True,
            degraded=action.line_cut,
        )
        events.append(comm_event)

    return events


def _apply_intercom(
    action: ValidatedIntercomAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply intercom action."""
    intercom_event = IntercomEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        zone_id=action.target_id,
        message=action.message,
        heard_by=action.heard_by,
        system_degraded=action.system_degraded,
        action_type="intercom",
        target_id=str(action.target_id),
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [intercom_event]

    # Communication event
    comm_event = create_event(
        EventType.COMMUNICATION,
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        from_id=actor.character_id,
        to_ids=action.heard_by,
        channel="intercom",
        content=action.message,
        delivered=len(action.heard_by) > 0,
        degraded=action.system_degraded,
    )
    events.append(comm_event)

    return events


def _apply_share(
    action: ValidatedShareAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply share action."""
    target_id = action.target_id
    lore_fact_ids = action.lore_fact_ids

    # Create share event
    share_event = ShareEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=target_id,
        action_type="share",
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [share_event]

    if action.target_believes:
        # Knowledge shared events
        for fact_id in lore_fact_ids:
            ks_event = KnowledgeSharedEvent(
                session_id=state.session_id,
                from_id=actor.character_id,
                to_id=target_id,
                trace_id=new_trace_id(),
                round_number=round_number,
                lore_fact_ids=[fact_id],
                believed=True,
            )
            events.append(ks_event)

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

        # Communication event for share
        comm_event = create_event(
            EventType.COMMUNICATION,
            session_id=state.session_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            from_id=actor.character_id,
            to_ids=[target_id],
            channel="share",
            content=f"Shared knowledge: {', '.join(lore_fact_ids)}",
            delivered=True,
            degraded=False,
        )
        events.append(comm_event)
    else:
        # Target disbelieves - rift increase
        rift_result = apply_rift_change(
            actor, target_id, 5, "disbelieved_sharing", state, round_number
        )
        events.extend(rift_result.events)

        # False belief in target
        target_character = state.get_character(target_id)
        if target_character is None:
            return events
        fb_event = inject_false_belief(
            target_character,
            f"{actor.name} is lying to me",
            "disbelief",
            state,
            round_number,
        )
        events.append(fb_event)

    return events


def _apply_use(
    action: ValidatedUseAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply use action."""
    prop = state.get_prop(action.target_id)
    if not prop:
        return []

    use_event = UseEvent(
        session_id=state.session_id,
        actor_id=actor.character_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        target_id=action.target_id,
        effect=action.effect,
        action_type="use",
        elaboration=action.elaboration,
    )

    events: list[GameEvent] = [use_event]

    # Consumable mutations are applied by fold_events from the generated event.
    # Handle specific prop effects
    if prop.prop_type == PropType.GENERATOR:
        # Generator restores power to zone
        zone = state.get_zone(actor.location.zone_id)
        if zone:
            # This would trigger zone power restoration
            pass

    elif prop.prop_type == PropType.FLASHLIGHT:
        # Flashlight provides light
        pass

    elif prop.prop_type == PropType.CANDLE:
        # Candle provides minimal light
        pass

    elif prop.prop_type == PropType.MATCHES:
        # Matches light candles
        pass

    elif prop.prop_type in (PropType.ALCOHOL, PropType.PILLS, PropType.FOOD, PropType.TOBACCO):
        # Consumables with effects
        pass

    return events


def _apply_whisper(
    action: ValidatedWhisperAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply hotel whisper action."""
    # Spend activity points
    spend_result = spend_activity_points(
        state, action.activity_points_spent, f"whisper_to_{action.target_id}"
    )

    events = []
    if spend_result.event:
        events.append(spend_result.event)

    # Create whisper event
    whisper_event = WhisperEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        hotel_action_type="whisper",
        activity_points_spent=action.activity_points_spent,
        remaining_activity_points=spend_result.remaining_points,
        target_id=action.target_id,
        content=action.content,
        is_true=action.is_true,
        related_lore_fact=action.related_lore_fact,
    )
    events.append(whisper_event)

    # If true whisper with lore fact, add knowledge
    if action.is_true and action.related_lore_fact:
        kg_event = KnowledgeGainedEvent(
            session_id=state.session_id,
            character_id=action.target_id,
            trace_id=new_trace_id(),
            round_number=round_number,
            lore_fact_id=action.related_lore_fact,
            source="whisper",
            tier=LoreTier.TIER_0,
        )
        events.append(kg_event)
    else:
        # False whisper - inject false belief
        target = state.get_character(action.target_id)
        if target:
            fb_event = inject_false_belief(
                target,
                action.content,
                "whisper",
                state,
                round_number,
                action.related_lore_fact,
            )
            events.append(fb_event)

    return events


def _apply_show_thing(
    action: ValidatedShowThingAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply hotel show thing action."""
    # Spend activity points
    spend_result = spend_activity_points(
        state, action.activity_points_spent, f"show_thing_to_{action.target_id}"
    )

    events = []
    if spend_result.event:
        events.append(spend_result.event)

    # Create show thing event
    show_event = ShowThingEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        hotel_action_type="show_thing",
        activity_points_spent=action.activity_points_spent,
        remaining_activity_points=spend_result.remaining_points,
        target_id=action.target_id,
        description=action.description,
        is_real=action.is_real,
        sanity_impact=action.sanity_impact,
    )
    events.append(show_event)

    # Apply sanity impact if any
    if action.sanity_impact != 0:
        target = state.get_character(action.target_id)
        if target:
            sanity_result = apply_sanity_cost(
                target, -abs(action.sanity_impact), "show_thing", state, round_number
            )
            events.extend(sanity_result.events)

    return events


def _apply_lock_door(
    action: ValidatedLockDoorAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply hotel lock door action."""
    # Spend activity points
    spend_result = spend_activity_points(
        state, action.activity_points_spent, f"lock_door_{action.target_id}"
    )

    events = []
    if spend_result.event:
        events.append(spend_result.event)

    # Create lock door event
    lock_event = LockDoorEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        hotel_action_type="lock_door",
        activity_points_spent=action.activity_points_spent,
        remaining_activity_points=spend_result.remaining_points,
        room_id=action.target_id,
        locked=action.locked,
        door_description=action.door_description,
    )
    events.append(lock_event)

    return events


def _apply_corrupt_echo(
    action: ValidatedCorruptEchoAction,
    state: GameState,
    actor: CharacterSheet,
    round_number: int,
) -> list[GameEvent]:
    """Apply hotel corrupt echo action."""
    # Spend activity points
    spend_result = spend_activity_points(
        state, action.activity_points_spent, f"corrupt_echo_{action.target_id}"
    )

    events = []
    if spend_result.event:
        events.append(spend_result.event)

    # Create corrupt echo event
    corrupt_event = CorruptEchoEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        hotel_action_type="corrupt_echo",
        activity_points_spent=action.activity_points_spent,
        remaining_activity_points=spend_result.remaining_points,
        npc_id=action.target_id,
        old_mode=BeliefMode(action.old_mode),
        new_mode=BeliefMode(action.new_mode),
        trigger=action.trigger,
    )
    events.append(corrupt_event)

    return events


def create_error_event(
    state: GameState,
    action: ValidatedAction,
    error_message: str,
    round_number: int,
) -> GameEvent:
    """Create an error event for failed actions."""
    from .models.events import ActionEvent

    return ActionEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        actor_id=action.actor_id,
        action_type=action.action_type.value,
        target_id=action.target_id,
        elaboration=action.elaboration,
        success=False,
        error_message=error_message,
    )


def apply_clock_tick(state: GameState, round_number: int) -> list[GameEvent]:
    """Apply end-of-round clock ticks."""
    return tick_clocks(state, round_number).events


def apply_round_end(state: GameState, round_number: int, actions_processed: int) -> list[GameEvent]:
    """Apply round end effects."""
    from .models.events import RoundEndEvent

    events = []

    # Round end event
    round_end = RoundEndEvent(
        session_id=state.session_id,
        trace_id=new_trace_id(),
        round_number=round_number,
        actions_processed=actions_processed,
    )
    events.append(round_end)

    # Clock ticks
    events.extend(apply_clock_tick(state, round_number))

    return events
