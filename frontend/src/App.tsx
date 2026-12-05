import { useCallback, useEffect, useState } from "react";
import type {
  CharacterId,
  CharacterProfile,
  JoinResult,
  OpeningScene,
  PlayerId,
  SessionId,
  SessionSummary,
} from "@/types";
import { sessions, players, scenes } from "@/api";
import { PlayerPanel } from "./player/PlayerPanel";
import { LoadingStatus } from "./LoadingStatus";
import { KeeperConsole } from "./console/KeeperConsole";

type View = "lobby" | "player" | "console";

export function App() {
  const [view, setView] = useState<View>("lobby");
  const [sessionsList, setSessionsList] = useState<SessionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState(false);
  const [joiningSessionId, setJoiningSessionId] = useState<SessionId | null>(null);

  const [sessionId, setSessionId] = useState<SessionId | null>(null);
  const [playerId, setPlayerId] = useState<PlayerId | null>(null);
  const [characterId, setCharacterId] = useState<CharacterId | null>(null);
  const [characterProfile, setCharacterProfile] = useState<CharacterProfile | null>(null);
  const [openingScene, setOpeningScene] = useState("");

  useEffect(() => {
    let cancelled = false;

    const loadSessions = async () => {
      try {
        const list = await sessions.list();
        if (!cancelled) setSessionsList(list);
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : "Failed to load sessions. Is the backend running?",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void loadSessions();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleCreate = useCallback(async () => {
    setError(null);
    setCreating(true);
    try {
      const created = await sessions.create();
      setSessionsList((prev) => [created, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create session.");
    } finally {
      setCreating(false);
    }
  }, []);

  const handleDelete = useCallback(
    async (sessionId: SessionId) => {
      setError(null);
      setDeleting((prev) => new Set([...prev, sessionId]));
      try {
        await sessions.delete(sessionId);
        setSessionsList((prev) => prev.filter((s) => s.session_id !== sessionId));
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "Failed to delete session.",
        );
      } finally {
        setDeleting((prev) => {
          const next = new Set(prev);
          next.delete(sessionId);
          return next;
        });
      }
    },
    [],
  );

  const handleJoin = useCallback(
    async (sessionId: SessionId, playerId: PlayerId) => {
      setError(null);
      setJoiningSessionId(sessionId);
      try {
        const result: JoinResult = await players.join(sessionId, playerId);
        const opening: OpeningScene = await scenes.opening(sessionId, playerId);
        setSessionId(result.session_id);
        setPlayerId(result.player_id);
        setCharacterId(result.character_id);
        setCharacterProfile(opening.character);
        setOpeningScene(opening.opening);
        setView("player");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to join session.");
      } finally {
        setJoiningSessionId(null);
      }
    },
    [],
  );

  const handleSwitchToConsole = useCallback(() => {
    setView("console");
  }, []);

  if (view === "lobby") {
    return (
      <div className="app app-lobby">
        <header className="app-header">
          <h1>Overlook — Nightshift</h1>
          <p className="subtitle">1970s cosmic horror game-master engine</p>
        </header>

        {error && <div className="app-error">{error}</div>}

        <div className="lobby">
          <div className="lobby-heading">
            <h2>Sessions</h2>
            <button className="session-join" onClick={handleCreate} disabled={creating}>
              {creating ? <LoadingStatus>Creating session…</LoadingStatus> : "Create session"}
            </button>
          </div>
          {loading && (
            <div className="loading">
              <LoadingStatus>Loading sessions…</LoadingStatus>
            </div>
          )}
          {sessionsList.length === 0 && !loading && (
            <div className="lobby-empty">No sessions available.</div>
          )}
          {sessionsList.map((s) => (
            <div key={s.session_id} className="session-card">
              <div className="session-info">
                <div className="session-name">{s.name}</div>
                <div className="session-meta">
                  Scenario: {s.scenario_id} &nbsp;|&nbsp;
                  Max players: {s.max_players} &nbsp;|&nbsp;
                  Status: {s.is_active ? "Active" : "Inactive"}
                </div>
              </div>
              <button
                className="session-join"
                onClick={() => {
                  const pid = `player-${Math.random().toString(36).slice(2, 8)}`;
                  handleJoin(s.session_id, pid);
                }}
                disabled={loading || !s.is_active || joiningSessionId !== null}
              >
                {joiningSessionId === s.session_id ? (
                  <LoadingStatus>Connecting…</LoadingStatus>
                ) : (
                  "Join"
                )}
              </button>
              {deleting.has(s.session_id) ? (
                <button className="session-delete" disabled>
                  <LoadingStatus>Deleting…</LoadingStatus>
                </button>
              ) : (
                <button
                  className="session-delete"
                  onClick={() => handleDelete(s.session_id)}
                >
                  Delete
                </button>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (view === "player") {
    if (!sessionId || !playerId || !characterId || !characterProfile) return null;
    return (
      <div className="app app-player">
        <header className="app-header">
          <h1>Overlook — Nightshift</h1>
          <button className="app-switch" onClick={handleSwitchToConsole}>
            Keeper Console
          </button>
        </header>
        <PlayerPanel
          sessionId={sessionId}
          playerId={playerId}
          characterId={characterId}
          character={characterProfile}
          openingScene={openingScene}
        />
      </div>
    );
  }

  return (
    <div className="app app-console">
      <header className="app-header">
        <h1>Overlook — Nightshift — Keeper Console</h1>
        <button className="app-switch" onClick={() => setView("player")}>
          Back to Player
        </button>
      </header>
      <KeeperConsole />
    </div>
  );
}

export default App;
