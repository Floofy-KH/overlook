import "react";
import type { FeedEntry } from "./types";

interface FeedProps {
  entries: FeedEntry[];
}

export function Feed({ entries }: FeedProps) {
  return (
    <div className="feed">
      <h2 className="feed-title">Scene Feed</h2>
      <div className="feed-list">
        {entries.length === 0 ? (
          <div className="feed-empty">Waiting for narration…</div>
        ) : (
          entries.map((entry) => (
            <div key={entry.id} className={`feed-entry ${entry.type}`}>
              <div className="feed-meta">
                <span className="feed-kind">
                  {entry.type === "narration"
                    ? "Keeper"
                    : entry.type === "npc"
                      ? "Voice"
                      : entry.type === "intent"
                        ? "Your action"
                        : "Record"}
                </span>
                <span className="feed-round">
                  {entry.round === 0 ? "Opening" : `Round ${entry.round}`}
                </span>
                <span className="feed-time">{entry.timestamp}</span>
              </div>
              <div className="feed-text">{entry.text}</div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
