import { useCallback, useEffect, useRef, useState } from "react";
import type {
  CharacterProfile,
  NarrationClientMessage,
  SessionId,
} from "@/types";
import { Feed } from "./Feed";
import { CharacterSheet } from "./CharacterSheet";
import { Composer } from "./Composer";
import type { FeedEntry } from "./types";
import { rounds, websocketUrl } from "@/api";
import { LoadingStatus } from "@/LoadingStatus";

interface PlayerPanelProps {
  sessionId: SessionId;
  playerId: string;
  character: CharacterProfile;
  openingScene: string;
  visibleCharacters: string[];
  roundNumber: number;
  submitted: boolean;
}

export function PlayerPanel({
  sessionId,
  playerId,
  character,
  openingScene,
  visibleCharacters,
  roundNumber,
  submitted,
}: PlayerPanelProps) {
  const wsRef = useRef<WebSocket | null>(null);
  const [entries, setEntries] = useState<FeedEntry[]>(() =>
    openingScene
      ? [
          {
            id: "opening-scene",
            round: 0,
            type: "narration",
            text: openingScene,
            timestamp: new Date().toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            }),
          },
        ]
      : [],
  );
  const [submitting, setSubmitting] = useState(false);

  const entryIdRef = useRef(0);
  const narratedRoundsRef = useRef(new Set<number>());

  const addEntry = useCallback(
    (type: FeedEntry["type"], text: string, round: number) => {
      const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      const id = `entry-${++entryIdRef.current}`;
      setEntries((prev) => [...prev, { id, round, type, text, timestamp: now }]);
      return id;
    },
    [],
  );

  useEffect(() => {
    const wsUrl = websocketUrl(
      `/ws/sessions/${encodeURIComponent(sessionId)}/players/${encodeURIComponent(playerId)}`,
    );
    let stopped = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let retryAttempt = 0;

    const connect = () => {
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      ws.onopen = () => {
        retryAttempt = 0;
      };
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data) as NarrationClientMessage;
          if (msg.type === "narration") {
            const round = Number(msg.round_number ?? 0);
            if (narratedRoundsRef.current.has(round)) return;
            narratedRoundsRef.current.add(round);
            setSubmitting(false);
            const text = String(msg.prose_summary ?? "");
            addEntry("narration", text, round);
            for (const dialogue of msg.npc_dialogues ?? []) {
              addEntry("npc", `${dialogue.npc_name}: “${dialogue.text}”`, round);
            }
          } else if (msg.type === "ack") {
            setSubmitting(false);
          }
        } catch {
          // Ignore malformed messages; they are presentational only.
        }
      };
      ws.onclose = () => {
        if (wsRef.current === ws) wsRef.current = null;
        if (stopped) return;
        const delay = Math.min(1000 * 2 ** retryAttempt, 10000);
        retryAttempt += 1;
        retryTimer = setTimeout(connect, delay);
      };
    };

    connect();
    return () => {
      stopped = true;
      if (retryTimer !== undefined) clearTimeout(retryTimer);
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [sessionId, playerId, addEntry]);

  const handleSubmit = async (intent: string) => {
    setSubmitting(true);
    const intentEntryId = addEntry("intent", intent, roundNumber);
    try {
      await rounds.submit(sessionId, roundNumber, playerId, intent);
    } catch (err) {
      setEntries((prev) => prev.filter((entry) => entry.id !== intentEntryId));
      addEntry("system", `Error: ${err instanceof Error ? err.message : String(err)}`, roundNumber);
      throw err;
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="player-panel">
      <div className="player-panel-header">
        <div>
          <p className="turn-kicker">Round {roundNumber}</p>
          <h1>{character.name}</h1>
          <div className="player-meta">
            <span className="archetype-value">{character.archetype}</span>
            <span className="location-label">{character.location}</span>
          </div>
        </div>
        <div className={`turn-status${submitted ? " is-waiting" : " is-ready"}`} role="status">
          <span className="turn-status-mark" aria-hidden="true" />
          {submitted ? "Action recorded · waiting for the others" : "Your turn · ready for an action"}
        </div>
      </div>

      <div className="player-panel-grid">
        <div className="player-panel-feed">
          {visibleCharacters.length > 0 && (
            <p className="present-characters"><span>In view</span>{visibleCharacters.join(" · ")}</p>
          )}
          <Feed entries={entries} />
        </div>

        <div className="player-panel-sheet">
          <CharacterSheet
            name={character.name}
            archetype={character.archetype}
            location={character.location}
            sanity={character.sanity}
            rift={character.rift}
            dread={character.dread}
          />
        </div>
      </div>

      <div className="player-panel-composer">
        {submitting && (
          <LoadingStatus className="round-loading">Submitting…</LoadingStatus>
        )}
        {submitted && <p>Waiting for the other players to act…</p>}
        <Composer onSubmit={handleSubmit} disabled={submitting || submitted} />
      </div>
    </div>
  );
}
