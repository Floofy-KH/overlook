import type {
  JoinResult,
  OpeningScene,
  ResolveRoundRequest,
  ResolveRoundResponse,
  SessionSummary,
} from "@/types";

const API_BASE = (import.meta as { env?: Record<string, string> }).env?.VITE_API_BASE ?? "/api";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`API ${path} failed (${res.status}): ${body}`);
  }
  return (await res.json()) as T;
}

export const sessions = {
  list: (): Promise<SessionSummary[]> => request("/sessions"),
  create: (): Promise<SessionSummary> => request("/sessions", { method: "POST" }),
  delete: (session_id: string): Promise<{ session_id: string; deleted: boolean }> =>
    request(`/sessions/${session_id}`, { method: "DELETE" }),
};

export const players = {
  join: (
    session_id: string,
    player_id: string,
  ): Promise<JoinResult> =>
    request(`/sessions/${session_id}/players/${player_id}/join`, {
      method: "POST",
    }),
};

export const scenes = {
  opening: (session_id: string, player_id: string): Promise<OpeningScene> =>
    request(`/sessions/${session_id}/players/${player_id}/opening`),
};

export const rounds = {
  resolve: (
    session_id: string,
    round_number: number,
    body: ResolveRoundRequest,
  ): Promise<ResolveRoundResponse> =>
    request(`/sessions/${session_id}/rounds/${round_number}/resolve`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
};
