from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from fastapi.testclient import TestClient

from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.engine.models import CharacterId, PlayerId, SessionId
from backend.gateway.main import build_app
from backend.gateway.narration import CharacterNarration, NarrationPayload, NPCDialogue
from backend.gateway.publish import WebSocketManager, publish_narration


def test_websocket_narration_is_private_to_each_players_character(tmp_path, monkeypatch):
    import backend.gateway.main as main
    import backend.gateway.publish as publish

    session_id = SessionId("privacy-session")
    player_a = PlayerId("player-a")
    player_b = PlayerId("player-b")
    character_a = CharacterId("character-a")
    character_b = CharacterId("character-b")
    manager = WebSocketManager()

    class _Store:
        state = SimpleNamespace(round_number=0)

        def load_game_state(self, requested_session_id):
            if requested_session_id == session_id:
                return self.state
            return None

        def get_player(self, requested_session_id, player_id):
            if requested_session_id != session_id:
                return None
            assignments = {
                player_a: character_a,
                player_b: character_b,
            }
            character_id = assignments.get(player_id)
            if character_id is None:
                return None
            return SimpleNamespace(character_id=character_id, is_keeper=False)

    store = _Store()
    monkeypatch.setattr(main, "load_scenario", lambda path: SimpleNamespace(scenario_id="test"))
    monkeypatch.setattr(main, "create_event_store", lambda **kwargs: object())
    monkeypatch.setattr(main, "create_session_store", lambda **kwargs: store)
    monkeypatch.setattr(main, "get_ws_manager", lambda: manager)
    monkeypatch.setattr(publish, "get_ws_manager", lambda: manager)

    app, _, _ = build_app(
        db_path=tmp_path / "privacy.db",
        keeper=cast(LLMKeeper, object()),
    )

    private_a = {
        "prose_summary": "Alice finds the hidden silver key.",
        "event_summaries": ["Alice opened the locked desk."],
        "npc_dialogues": [NPCDialogue("npc-a", "Mara", "The west wing is sealed.", "truth")],
        "projection": {"private_clue": "silver-key-clue"},
    }
    private_b = {
        "prose_summary": "Ben hears a voice beneath the stairs.",
        "event_summaries": ["Ben followed the sound downstairs."],
        "npc_dialogues": [NPCDialogue("npc-b", "Elias", "Do not trust the elevator.", "fear")],
        "projection": {"private_clue": "voice-under-stairs-clue"},
    }
    narration = NarrationPayload(
        session_id=session_id,
        round_number=1,
        timestamp="2026-12-05T00:00:00+00:00",
        events=[],
        character_narrations={
            character_a: CharacterNarration(character_id=character_a, **private_a),
            character_b: CharacterNarration(character_id=character_b, **private_b),
        },
        keeper_summary="The players investigate separate mysteries.",
    )

    async def publish_for_test() -> dict[str, bool]:
        publish_narration(narration)
        return {"published": True}

    app.add_api_route("/test/publish", publish_for_test, methods=["POST"])
    client = TestClient(app)

    with client.websocket_connect(f"/ws/sessions/{session_id}/players/{player_a}") as socket_a:
        with client.websocket_connect(f"/ws/sessions/{session_id}/players/{player_b}") as socket_b:
            response = client.post("/test/publish")
            assert response.status_code == 200

            message_a = socket_a.receive_json()
            message_b = socket_b.receive_json()

    assert message_a["type"] == message_b["type"] == "narration"
    assert message_a["prose_summary"] == private_a["prose_summary"]
    assert message_a["event_summaries"] == private_a["event_summaries"]
    assert message_a["npc_dialogues"][0]["text"] == private_a["npc_dialogues"][0].text
    assert message_a["projection"] == private_a["projection"]
    assert message_b["prose_summary"] == private_b["prose_summary"]
    assert message_b["event_summaries"] == private_b["event_summaries"]
    assert message_b["npc_dialogues"][0]["text"] == private_b["npc_dialogues"][0].text
    assert message_b["projection"] == private_b["projection"]

    serialized_a = str(message_a)
    serialized_b = str(message_b)
    for value in (
        private_b["prose_summary"],
        *private_b["event_summaries"],
        private_b["npc_dialogues"][0].text,
        private_b["projection"]["private_clue"],
    ):
        assert value not in serialized_a
    for value in (
        private_a["prose_summary"],
        *private_a["event_summaries"],
        private_a["npc_dialogues"][0].text,
        private_a["projection"]["private_clue"],
    ):
        assert value not in serialized_b
