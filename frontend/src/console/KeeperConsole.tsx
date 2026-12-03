import React, { useState } from "react";

interface KeeperConsoleProps {
  onBroadcast?: (message: string) => void;
}

export function KeeperConsole({ onBroadcast }: KeeperConsoleProps) {
  const [text, setText] = useState("");
  const [log, setLog] = useState<string[]>([]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    setLog((prev) => [...prev, `> ${text}`]);
    onBroadcast?.(text);
    setText("");
  };

  return (
    <div className="keeper-console">
      <h2>Keeper Console</h2>
      <p className="muted">Issue keeper-level commands to the session.</p>
      <div className="console-log">
        {log.map((line, i) => (
          <div key={i} className="console-line">
            {line}
          </div>
        ))}
        {log.length === 0 && <div className="console-empty">No commands yet.</div>}
      </div>
      <form className="console-form" onSubmit={handleSubmit}>
        <input
          className="console-input"
          placeholder="Keeper command…"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="console-submit" disabled={!text.trim()}>
          Send
        </button>
      </form>
    </div>
  );
}
