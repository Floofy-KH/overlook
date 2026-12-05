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
  const [entries, setEntries] = useState<FeedEntry[]>([]);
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
    addEntry("system", openingScene, 0);
  }, [openingScene, addEntry]);

  useEffect(() => {
    const wsUrl = websocketUrl(
      `/ws/sessions/${encodeURIComponent(sessionId)}/players/${encodeURIComponent(playerId)}`,
    );
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => {
      addEntry("system", "Connected to session feed.", 0);
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data) as NarrationClientMessage;
        if (msg.type === "narration") {
          const round = Number(msg.round_number ?? 0);
          if (narratedRoundsRef.current.has(round)) return;
          narratedRoundsRef.current.add(round);
          const text = String(msg.prose_summary ?? "");
          const events = Array.isArray(msg.event_summaries) ? msg.event_summaries : [];
          const full = events.length ? `${text}\n\nEvents: ${events.join("; ")}` : text;
          addEntry("narration", full, round);
          for (const dialogue of msg.npc_dialogues ?? []) {
            addEntry("npc", `${dialogue.npc_name}: “${dialogue.text}”`, round);
          }
        } else if (msg.type === "ack") {
          setSubmitting(false);
          addEntry("system", `Round ${msg.round_number} acknowledged.`, Number(msg.round_number));
        }
      } catch {
        // Ignore malformed messages; they are presentational only.
      }
    };

    ws.onclose = () => {
      addEntry("system", "Disconnected from session feed.", 0);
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
      if (!narrationAlreadyReceived && res.characters[characterId]?.event_summaries) {
        addEntry(
          "system",
          `Events: ${res.characters[characterId].event_summaries.join("; ")}`,
          res.round_number,
        );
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
          <span>Character: {character.character_id}</span>
          <span>Archetype: {character.archetype}</span>
        </div>
      </div>

      <div className="player-panel-grid">
        <div className="player-panel-feed" style={{ flex: 2 }}>
          <Feed entries={entries} />
        </div>

        <div className="player-panel-sheet" style={{ flex: 1 }}>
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
        <Composer onSubmit={handleSubmit} disabled={submitting} />
      </div>
    </div>
  );
}
