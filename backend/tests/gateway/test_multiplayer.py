"""Lobby and simultaneous round barrier using real SQLite persistence."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.engine.models import PlayerId, SessionId
from backend.gateway.main import build_app


def test_named_lobby_and_private_round_barrier(tmp_path, monkeypatch):
    import backend.gateway.api as api

    keeper = SimpleNamespace(describe_scene=AsyncMock(return_value=""))
    app, store, _ = build_app(db_path=tmp_path / "game.db", keeper=cast(LLMKeeper, keeper))
    client = TestClient(app)
    created = client.post("/sessions").json()
    sid = created["session_id"]
    assert created["status"] == "waiting"
    assert created["max_players"] == 2
    metadata = store.get_session(SessionId(sid))
    assert metadata is not None and metadata.status == "waiting"
    assert client.post(f"/sessions/{sid}/start?player_id=alice").status_code == 403
    assert (
        client.post(f"/sessions/{sid}/players/alice/join", json={"name": "Alice"}).status_code
        == 200
    )
    assert client.post(f"/sessions/{sid}/players/bob/join", json={"name": "Bob"}).status_code == 200
    assert (
        client.post(f"/sessions/{sid}/players/third/join", json={"name": "Third"}).status_code
        == 409
    )
    assert client.post(f"/sessions/{sid}/start?player_id=bob").status_code == 403
    detail = client.get(f"/sessions/{sid}").json()
    assert [p["name"] for p in detail["players"]] == ["Alice", "Bob"]
    assert client.post(f"/sessions/{sid}/start?player_id=alice").status_code == 200
    assert (
        client.post(f"/sessions/{sid}/players/third/join", json={"name": "Third"}).status_code
        == 409
    )
    assert client.post(f"/sessions/{sid}/rounds/1/resolve", json={"intents": {}}).status_code == 410

    async def resolve(
        session_id,
        session_store,
        *,
        keeper,
        player_intents,
        voices=None,
        narrator=None,
    ):
        assert len(player_intents) == 2
        assert "Secret for Alice" in player_intents.values()
        assert "Secret for Bob" in player_intents.values()
        session_store.update_session(session_id, current_round=1)
        return SimpleNamespace(success=True, narration=object())

    monkeypatch.setattr(api, "run_round_async", resolve)
    first = client.post(
        f"/sessions/{sid}/rounds/1/intents",
        json={"player_id": "alice", "intent": "Secret for Alice"},
    )
    assert first.json()["status"] == "waiting"
    metadata = store.get_session(SessionId(sid))
    assert metadata is not None and metadata.current_round == 0
    assert store.pending_intents(SessionId(sid), 1) == {PlayerId("alice"): "Secret for Alice"}
    assert "Secret for Alice" not in client.get(f"/sessions/{sid}").text
    assert client.get(f"/sessions/{sid}").json()["players"][0]["submitted"] is True
    assert (
        client.post(
            f"/sessions/{sid}/rounds/1/intents",
            json={"player_id": "intruder", "intent": "peek"},
        ).status_code
        == 403
    )
    second = client.post(
        f"/sessions/{sid}/rounds/1/intents",
        json={"player_id": "bob", "intent": "Secret for Bob"},
    )
    assert second.json() == {"status": "resolved", "round_number": 1}
    assert store.pending_intents(SessionId(sid), 1) == {}
    assert client.get(f"/sessions/{sid}").json()["round_number"] == 2
    assert (
        client.post(
            f"/sessions/{sid}/rounds/1/intents",
            json={"player_id": "bob", "intent": "Again"},
        ).status_code
        == 409
    )


def test_solo_host_can_start(tmp_path):
    keeper = cast(LLMKeeper, SimpleNamespace(describe_scene=AsyncMock(return_value="")))
    app, store, _ = build_app(db_path=tmp_path / "solo.db", keeper=keeper)
    client = TestClient(app)
    sid = client.post("/sessions").json()["session_id"]
    client.post(f"/sessions/{sid}/players/alice/join", json={"name": "Alice"})
    assert client.post(f"/sessions/{sid}/start?player_id=alice").json()["status"] == "active"
    metadata = store.get_session(SessionId(sid))
    assert metadata is not None and metadata.status == "active"
