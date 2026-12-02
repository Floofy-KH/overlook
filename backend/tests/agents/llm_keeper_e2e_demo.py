# ruff: noqa: T201
"""Stdio end-to-end demo for player intent -> Keeper/DM -> engine -> narration.

The player supplies character actions in their own words. The Keeper may only
translate those intents into structured actions; the deterministic engine
validates/applies them. Debug logging prints sanitized projections, exact
prompts, raw model responses, validation outcomes, and narration requests.

Requires OVERLOOK_OPENAI_KEY. Uses a real OpenRouter call and incurs cost.
Run from the repository root:
    .venv/Scripts/python backend/tests/agents/llm_keeper_e2e_demo.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from pathlib import Path

from backend.agents.client import OpenRouterClient
from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.engine.models import new_session_id
from backend.engine.persistence import create_event_store
from backend.engine.projections import build_projection
from backend.gateway.persistence import create_session_store
from backend.gateway.rounds import run_round_async
from backend.scenarios.loader import initialize_state, load_scenario


async def main() -> None:
    if not os.getenv("OVERLOOK_OPENAI_KEY"):
        print("ERROR: OVERLOOK_OPENAI_KEY not set in environment")
        return

    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
    scenario = load_scenario(Path("backend/scenarios/m1_test.yaml"))
    session_id = new_session_id()
    state = initialize_state(scenario, session_id)
    print(f"Session: {session_id} | scenario: {scenario.scenario_id}")

    player_character_ids = [cid for cid in state.characters if cid not in state.npcs]
    player_intents = {}
    db_path: Path | None = None
    client = OpenRouterClient()
    keeper = LLMKeeper(client=client)
    try:
        print("\nOpening scenes and player intents:")
        projections = {
            character_id: build_projection(state, character_id)
            for character_id in player_character_ids
        }
        scene_results = await asyncio.gather(
            *(keeper.describe_scene(projection) for projection in projections.values()),
            return_exceptions=True,
        )
        for character_id, scene in zip(projections, scene_results, strict=True):
            character = state.characters[character_id]
            projection = projections[character_id]
            room_name = projection.location.get("room_name", "Unknown")
            if isinstance(scene, Exception) or not scene:
                scene = projection.location.get("room_description", "")
            print(f"\n{character.name}: You're in the {room_name}. {scene}")
            while True:
                intent = input(f"What do you do, {character.name}? ").strip()
                if intent:
                    player_intents[character_id] = intent
                    break
                print("Please enter an action; an empty input cannot advance the round.")

        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temp_db:
            db_path = Path(temp_db.name)
        event_store = create_event_store(db_path=db_path, snapshot_interval=5, wal_mode=True)
        session_store = create_session_store(db_path=db_path, event_store=event_store)
        session_store.save_game_state(state)

        print("\nResolving submitted intents. DEBUG logs show exact Keeper requests/responses.")
        result = await run_round_async(
            session_id,
            session_store,
            keeper=keeper,
            player_intents=player_intents,
        )
        print(
            f"\nRound {result.round_number}: success={result.success}, "
            f"events={result.events_generated}"
        )
        if result.errors:
            print("Errors:", result.errors)
        if result.narration:
            for character_id, narration in result.narration.character_narrations.items():
                name = state.characters[character_id].name
                print(f"\n--- {name}: Keeper's post-action narration ---")
                print(narration.prose_summary)
                print("Engine event summaries:")
                for summary in narration.event_summaries:
                    print(f"  - {summary}")
        print("\nLLM stats:", client.stats)
    finally:
        await client.close()
        if db_path is not None:
            if db_path.exists():
                db_path.unlink()
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(db_path) + suffix)
                if sidecar.exists():
                    sidecar.unlink()


if __name__ == "__main__":
    asyncio.run(main())
