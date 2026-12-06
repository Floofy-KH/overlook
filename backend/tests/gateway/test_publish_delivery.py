from __future__ import annotations

import asyncio
import json

import pytest

from backend.engine.models import CharacterId, PlayerId, SessionId
from backend.gateway.narration import CharacterNarration, NarrationPayload
from backend.gateway.publish import WebSocketManager, publish_narration_async


def make_narration() -> NarrationPayload:
    character_id = CharacterId("character-a")
    return NarrationPayload(
        session_id=SessionId("delivery-session"),
        round_number=1,
        timestamp="2026-12-06T00:00:00+00:00",
        events=[],
        character_narrations={
            character_id: CharacterNarration(
                character_id=character_id,
                prose_summary="The round is over.",
                event_summaries=[],
                projection={},
            )
        },
        keeper_summary="Resolved.",
    )


def test_narration_waits_for_slow_player_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.gateway.publish as publish

    manager = WebSocketManager()
    entered = asyncio.Event()
    release = asyncio.Event()

    class SlowSocket:
        async def send_text(self, message: str) -> None:
            entered.set()
            await release.wait()

    session_id = SessionId("delivery-session")
    player_id = PlayerId("player-a")
    manager.register_connection(session_id, player_id, SlowSocket(), CharacterId("character-a"))
    monkeypatch.setattr(publish, "get_ws_manager", lambda: manager)

    async def check() -> None:
        task = asyncio.create_task(publish_narration_async(make_narration()))
        await entered.wait()
        assert not task.done()
        release.set()
        await task

    asyncio.run(check())


def test_disconnected_player_receives_buffered_private_narration_on_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.gateway.publish as publish

    manager = WebSocketManager()
    session_id = SessionId("delivery-session")
    player_id = PlayerId("player-a")
    character_id = CharacterId("character-a")
    manager.register_character(session_id, player_id, character_id)
    monkeypatch.setattr(publish, "get_ws_manager", lambda: manager)

    asyncio.run(publish_narration_async(make_narration()))
    socket = _CollectingSocket()
    manager.register_connection(session_id, player_id, socket, character_id)
    asyncio.run(manager.flush_pending(session_id, player_id))

    assert len(socket.messages) == 1
    message = json.loads(socket.messages[0])
    assert message["type"] == "narration"
    assert message["prose_summary"] == "The round is over."


def test_old_socket_disconnect_does_not_unregister_replacement() -> None:
    manager = WebSocketManager()
    session_id = SessionId("delivery-session")
    player_id = PlayerId("player-a")
    old_socket = _CollectingSocket()
    replacement = _CollectingSocket()
    manager.register_connection(session_id, player_id, old_socket)
    manager.register_connection(session_id, player_id, replacement)

    manager.unregister_connection(session_id, player_id, old_socket)

    assert manager.get_connections(session_id)[player_id] is replacement


class _CollectingSocket:
    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send_text(self, message: str) -> None:
        self.messages.append(message)
