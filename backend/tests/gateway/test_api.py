from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from backend.agents.keeper.llm_keeper import LLMKeeper
from backend.engine.models import CharacterId, GameState, PlayerId, SessionId
from backend.gateway.api import create_app
from backend.gateway.main import build_app
from backend.gateway.persistence import PlayerSessionInfo, SessionMetadata, SessionStore
from backend.scenarios.models import Scenario


class _Store:
    def __init__(self, *, round_number: int = 0):
        self.state = SimpleNamespace(round_number=round_number, is_active=True, characters={})
        self.player_a = PlayerId("player-a")
        self.player_b = PlayerId("player-b")
        self.character_a = CharacterId("character-a")
        self.character_b = CharacterId("character-b")
        self.state.characters = {
            self.character_a: SimpleNamespace(
                name="Alice Example",
                archetype="historian",
                sanity=72,
                max_sanity=100,
                rift={CharacterId("other-a"): 23, CharacterId("other-b"): 61},
            ),
            self.character_b: SimpleNamespace(
                name="Bob Example",
                archetype="caretaker",
                sanity=48,
                max_sanity=100,
                rift={CharacterId("other-c"): 17},
            ),
        }
        self.session_id = SessionId("session-1")
        self.players = [
            PlayerSessionInfo(
                player_id=self.player_a,
                session_id=self.session_id,
                character_id=self.character_a,
                joined_at=datetime.now(UTC),
                is_connected=True,
            ),
            PlayerSessionInfo(
                player_id=self.player_b,
                session_id=self.session_id,
                character_id=self.character_b,
                joined_at=datetime.now(UTC),
                is_connected=True,
            ),
            PlayerSessionInfo(
                player_id=PlayerId("keeper"),
                session_id=self.session_id,
                character_id=None,
                joined_at=datetime.now(UTC),
                is_connected=True,
                is_keeper=True,
            ),
        ]

    def load_game_state(self, session_id):
        if str(session_id) != str(self.session_id):
            return None
        return self.state

    def get_player_character_map(self, session_id):
        return {
            self.player_a: self.character_a,
            self.player_b: self.character_b,
        }

    def get_players(self, session_id):
        return self.players


class _Keeper:
    stats = {"total_calls": 2, "total_tokens": 50, "total_cost_usd": 0.01}

    def __init__(self) -> None:
        self.describe_scene = AsyncMock(return_value="")


def _client(monkeypatch, round_number: int = 0):
    store = _Store(round_number=round_number)
    run_round = AsyncMock(
        return_value=SimpleNamespace(
            session_id=store.session_id,
            round_number=round_number + 1,
            success=True,
            events_generated=3,
            narration=SimpleNamespace(
                keeper_summary="Two actions resolved.",
                character_narrations={
                    store.character_a: SimpleNamespace(
                        prose_summary="Alice looks around.",
                        event_summaries=["examined"],
                        npc_dialogues=[],
                    )
                },
            ),
        )
    )
    import backend.gateway.api as api

    monkeypatch.setattr(api, "run_round_async", run_round)
    client = TestClient(create_app(cast(SessionStore, store), cast(LLMKeeper, _Keeper())))
    return client, store, run_round


def test_build_app_does_not_create_session_on_startup(tmp_path, monkeypatch):
    import backend.gateway.main as main

    class _EmptyStore:
        def __init__(self) -> None:
            self.created: list[dict[str, str | int]] = []
            self.saved_states: list[tuple[GameState, bool]] = []

        def create_session(
            self,
            *,
            scenario_id: str,
            name: str,
            max_players: int = 4,
            session_id: SessionId | None = None,
        ) -> SessionMetadata:
            self.created.append(
                {"scenario_id": scenario_id, "name": name, "max_players": max_players}
            )
            now = datetime.now(UTC)
            return SessionMetadata(
                session_id=SessionId("created-session"),
                scenario_id=scenario_id,
                name=name,
                created_at=now,
                updated_at=now,
                is_active=True,
                current_round=0,
                current_night=1,
                max_players=max_players,
                player_count=0,
                status="waiting",
            )

        def save_game_state(self, state: GameState, *, snapshot: bool = True) -> None:
            self.saved_states.append((state, snapshot))

    store = _EmptyStore()
    scenario = cast(Scenario, SimpleNamespace(scenario_id="test-scenario", characters=[1, 2]))
    monkeypatch.setattr(main, "load_scenario", lambda path: scenario)
    monkeypatch.setattr(main, "create_event_store", lambda **kwargs: object())
    monkeypatch.setattr(main, "create_session_store", lambda **kwargs: cast(SessionStore, store))
    monkeypatch.setattr(
        main,
        "initialize_state",
        lambda scenario, session_id: cast(GameState, object()),
    )

    app, _, _ = build_app(
        db_path=tmp_path / "test.db",
        keeper=cast(LLMKeeper, _Keeper()),
    )
    assert store.created == []
    assert store.saved_states == []

    client = TestClient(app)
    response = client.post("/sessions")

    assert response.status_code == 200
    assert response.json()["session_id"] == "created-session"
    assert len(store.created) == 1
    assert len(store.saved_states) == 1 and store.saved_states[0][1] is True


def test_create_keeper_config_uses_defaults_and_environment(monkeypatch):
    import backend.gateway.main as main

    for name in (
        "OVERLOOK_KEEPER_MAX_TOKENS",
        "OVERLOOK_KEEPER_MAX_OUTPUT_TOKENS",
        "OVERLOOK_KEEPER_MAX_CONTINUATIONS",
    ):
        monkeypatch.delenv(name, raising=False)
    config = main.create_keeper_config("fixture-model")
    assert config.model == "fixture-model"
    assert config.max_tokens == 400
    assert config.max_output_tokens == 1200
    assert config.max_continuations == 2

    monkeypatch.setenv("OVERLOOK_KEEPER_MAX_TOKENS", "800")
    monkeypatch.setenv("OVERLOOK_KEEPER_MAX_OUTPUT_TOKENS", "2400")
    monkeypatch.setenv("OVERLOOK_KEEPER_MAX_CONTINUATIONS", "4")
    config = main.create_keeper_config("fixture-model")
    assert config.max_tokens == 800
    assert config.max_output_tokens == 2400
    assert config.max_continuations == 4


def test_create_keeper_config_rejects_invalid_budgets(monkeypatch):
    import pytest

    import backend.gateway.main as main

    monkeypatch.setenv("OVERLOOK_KEEPER_MAX_TOKENS", "not-an-int")
    with pytest.raises(ValueError, match="OVERLOOK_KEEPER_MAX_TOKENS must be an integer"):
        main.create_keeper_config("fixture-model")

    monkeypatch.setenv("OVERLOOK_KEEPER_MAX_TOKENS", "400")
    monkeypatch.setenv("OVERLOOK_KEEPER_MAX_OUTPUT_TOKENS", "200")
    with pytest.raises(ValueError, match="must be at least"):
        main.create_keeper_config("fixture-model")


def test_create_narrator_config_reads_environment_and_defaults(monkeypatch):
    import backend.gateway.main as main

    monkeypatch.delenv("OVERLOOK_NARRATOR_MAX_TOKENS", raising=False)
    assert main.create_narrator_config("fixture-model").max_tokens == 500

    monkeypatch.setenv("OVERLOOK_NARRATOR_MAX_TOKENS", "2400")
    config = main.create_narrator_config("fixture-model")
    assert config.model == "fixture-model"
    assert config.max_tokens == 2400

    monkeypatch.setenv("OVERLOOK_NARRATOR_MAX_TOKENS", "0")
    import pytest

    with pytest.raises(ValueError, match="OVERLOOK_NARRATOR_MAX_TOKENS must be greater than zero"):
        main.create_narrator_config("fixture-model")


def test_create_llm_client_supports_provider_configuration(monkeypatch):
    import backend.gateway.main as main

    monkeypatch.delenv("OVERLOOK_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("OVERLOOK_LLM_BASE_URL", "http://local.test/v1")
    monkeypatch.delenv("OVERLOOK_MODEL", raising=False)
    monkeypatch.delenv("OVERLOOK_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OVERLOOK_OPENAI_KEY", raising=False)

    client = main.create_llm_client()
    from backend.agents.client import OpenAICompatibleClient

    assert isinstance(client, OpenAICompatibleClient)
    assert client.config.base_url == "http://local.test/v1"
    assert client.config.default_model is None
    assert client.api_key is None

    monkeypatch.setenv("OVERLOOK_MODEL", "fixture-model")
    configured = main.create_llm_client()
    assert configured.config.default_model == "fixture-model"

    monkeypatch.setenv("OVERLOOK_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OVERLOOK_LLM_API_KEY", "router-test-key")
    router = main.create_llm_client()
    from backend.agents.client import OpenRouterClient

    assert isinstance(router, OpenRouterClient)
    assert router.api_key == "router-test-key"

    monkeypatch.setenv("OVERLOOK_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("OVERLOOK_LLM_BASE_URL", "https://openrouter.ai/api/v1")
    generic_router = main.create_llm_client()
    assert isinstance(generic_router, OpenAICompatibleClient)
    assert not isinstance(generic_router, OpenRouterClient)
    assert generic_router.api_key == "router-test-key"


def test_opening_scene_returns_only_requesting_player_scene(monkeypatch):
    import backend.gateway.api as api

    client, store, _ = _client(monkeypatch)
    keeper = _Keeper()
    keeper.describe_scene = AsyncMock(return_value="A ledger rests on the desk.")
    client = TestClient(create_app(cast(SessionStore, store), cast(LLMKeeper, keeper)))
    monkeypatch.setattr(
        api,
        "build_projection",
        lambda state, character_id: SimpleNamespace(
            location={"room_name": "Lobby", "room_description": "Rotunda."},
            hotel_tension=34,
            visible_characters=[],
        ),
    )

    response = client.get("/sessions/session-1/players/player-a/opening")
    unknown = client.get("/sessions/session-1/players/stranger/opening")

    assert response.status_code == 200
    assert response.json()["opening"] == "You're in the Lobby. A ledger rests on the desk."
    assert response.json()["character"] == {
        "character_id": "character-a",
        "name": "Alice Example",
        "archetype": "historian",
        "location": "Lobby",
        "sanity": 72,
        "max_sanity": 100,
        "rift": 61,
        "dread": 34,
    }
    assert "Bob Example" not in response.text
    assert "player-b" not in response.text
    assert unknown.status_code == 403
    keeper.describe_scene.assert_awaited_once()


def test_opening_scene_falls_back_to_room_description_for_json_like_output(monkeypatch):
    import backend.gateway.api as api

    client, store, _ = _client(monkeypatch)
    keeper = _Keeper()
    keeper.describe_scene = AsyncMock(
        return_value='{"name": "Front Door Key", "description": "Brass key."}]'
    )
    client = TestClient(create_app(cast(SessionStore, store), cast(LLMKeeper, keeper)))
    monkeypatch.setattr(
        api,
        "build_projection",
        lambda state, character_id: SimpleNamespace(
            location={"room_name": "Lobby", "room_description": "The tiled rotunda."},
            hotel_tension=34,
            visible_characters=[],
        ),
    )

    response = client.get("/sessions/session-1/players/player-a/opening")

    assert response.status_code == 200
    assert response.json()["opening"] == "You're in the Lobby. The tiled rotunda."


def test_legacy_batch_resolve_is_disabled(monkeypatch):
    client, store, run_round = _client(monkeypatch)
    response = client.post(
        "/sessions/session-1/rounds/1/resolve",
        json={"intents": {"player-a": "I examine the ledger", "player-b": "I wait"}},
    )

    assert response.status_code == 410
    run_round.assert_not_awaited()


def test_legacy_batch_cannot_skip_players(monkeypatch):
    client, store, run_round = _client(monkeypatch)
    partial = client.post(
        "/sessions/session-1/rounds/1/resolve",
        json={"intents": {"player-a": "I wait"}},
    )
    unknown = client.post(
        "/sessions/session-1/rounds/1/resolve",
        json={"intents": {"player-a": "I wait", "intruder": "I wait"}},
    )

    assert partial.status_code == 410
    assert unknown.status_code == 410
    run_round.assert_not_awaited()


def test_resolve_rejects_wrong_round_and_blank_intents(monkeypatch):
    client, _, _ = _client(monkeypatch, round_number=4)
    wrong_round = client.post(
        "/sessions/session-1/rounds/4/resolve",
        json={"intents": {"player-a": "I wait", "player-b": "I wait"}},
    )
    blank = client.post(
        "/sessions/session-1/rounds/5/resolve",
        json={"intents": {"player-a": " ", "player-b": "I wait"}},
    )

    assert wrong_round.status_code == 410
    assert blank.status_code == 410


def test_resolve_rejects_inactive_session(monkeypatch):
    client, store, run_round = _client(monkeypatch)
    store.state.is_active = False
    response = client.post(
        "/sessions/session-1/rounds/1/resolve",
        json={"intents": {"player-a": "I wait", "player-b": "I wait"}},
    )

    assert response.status_code == 410
    run_round.assert_not_awaited()


def test_resolve_rejects_intents_over_limit(monkeypatch):
    client, _, run_round = _client(monkeypatch)
    response = client.post(
        "/sessions/session-1/rounds/1/resolve",
        json={
            "intents": {
                "player-a": "x" * 2001,
                "player-b": "I wait",
            }
        },
    )

    assert response.status_code == 410
    run_round.assert_not_awaited()


def test_resolve_returns_not_found_for_unknown_session(monkeypatch):
    client, _, _ = _client(monkeypatch)
    response = client.post(
        "/sessions/unknown/rounds/1/resolve",
        json={"intents": {"player-a": "I wait", "player-b": "I wait"}},
    )

    assert response.status_code == 410
