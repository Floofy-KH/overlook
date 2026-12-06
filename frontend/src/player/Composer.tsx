import React, { useState } from "react";
import { LoadingStatus } from "@/LoadingStatus";

interface ComposerProps {
  onSubmit: (intent: string) => Promise<void>;
  disabled?: boolean;
}

export function Composer({ onSubmit, disabled }: ComposerProps) {
  const [text, setText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim() || disabled || submitting) return;
    setSubmitting(true);
    try {
      await onSubmit(text);
      setText("");
    } catch {
      // Parent displays the submission error; keep the draft for retry.
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form className="composer" onSubmit={handleSubmit}>
      <h2 className="composer-title">Action</h2>
      <textarea
        className="composer-input"
        placeholder="What does your character do?"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            e.currentTarget.form?.requestSubmit();
          }
        }}
        disabled={disabled || submitting}
        maxLength={2000}
      />
      <button
        type="submit"
        className="composer-submit"
        disabled={!text.trim() || disabled || submitting}
      >
        {submitting ? "Submitting…" : "Submit"}
      </button>
      <span className="composer-shortcut">Press Enter to submit · Shift+Enter for a new line</span>
      {submitting && (
        <span className="composer-hint">
          <LoadingStatus>Submitting action…</LoadingStatus>
        </span>
      )}
    </form>
  );
}
