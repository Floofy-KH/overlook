import { useCallback, useEffect, useRef, useState } from "react";
import type {
  CharacterId,
  CharacterProfile,
  NarrationClientMessage,
  ResolveRoundResponse,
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
  characterId: CharacterId;
  character: CharacterProfile;
  openingScene: string;
}

export function PlayerPanel({
  sessionId,
  playerId,
  characterId,
  character,
  openingScene,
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
  const [nextRound, setNextRound] = useState(1);

  const entryIdRef = useRef(0);
  const narratedRoundsRef = useRef(new Set<number>());

  const addEntry = useCallback(
    (type: FeedEntry["type"], text: string, round: number) => {
      const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      setEntries((prev) => [
        ...prev,
        { id: `entry-${++entryIdRef.current}`, round, type, text, timestamp: now },
      ]);
    },
    [],
  );

  useEffect(() => {
    const wsUrl = websocketUrl(
      `/ws/sessions/${encodeURIComponent(sessionId)}/players/${encodeURIComponent(playerId)}`,
    );
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data) as NarrationClientMessage;
        if (msg.type === "narration") {
          const round = Number(msg.round_number ?? 0);
          if (narratedRoundsRef.current.has(round)) return;
          narratedRoundsRef.current.add(round);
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
      wsRef.current = null;
    };

    return () => {
      ws.close();
    };
  }, [sessionId, playerId, addEntry]);

  const handleSubmit = async (intent: string) => {
    setSubmitting(true);
    try {
      const res: ResolveRoundResponse = await rounds.resolve(sessionId, nextRound, {
        intents: { [playerId]: intent },
      });
      setNextRound(res.round_number + 1);
      const narrationAlreadyReceived = narratedRoundsRef.current.has(res.round_number);
      if (!narrationAlreadyReceived) {
        narratedRoundsRef.current.add(res.round_number);
        addEntry("narration", res.characters[characterId]?.prose_summary ?? intent, res.round_number);
        for (const dialogue of res.characters[characterId]?.npc_dialogues ?? []) {
          addEntry("npc", `${dialogue.npc_name}: “${dialogue.text}”`, res.round_number);
        }
      }
    } catch (err) {
      addEntry("system", `Error: ${err instanceof Error ? err.message : String(err)}`, 0);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="player-panel">
      <div className="player-panel-header">
        <h1>{character.name}</h1>
        <div className="player-meta">
          <span className="archetype-value">{character.archetype}</span>
        </div>
      </div>

      <div className="player-panel-grid">
        <div className="player-panel-feed">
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
          <LoadingStatus className="round-loading">Resolving the round… waiting for the Keeper</LoadingStatus>
        )}
        <Composer onSubmit={handleSubmit} disabled={submitting} />
      </div>
    </div>
  );
}
