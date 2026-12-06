import type {
  JoinResult,
  OpeningScene,
  IntentResult,
  SessionDetail,
  SessionSummary,
} from "@/types";

export const API_BASE = (import.meta as { env?: Record<string, string> }).env?.VITE_API_BASE ?? "/api";

export function websocketUrl(path: string): string {
  const apiUrl = new URL(API_BASE, window.location.href);
  apiUrl.protocol = apiUrl.protocol === "https:" ? "wss:" : "ws:";
  apiUrl.pathname = `${apiUrl.pathname.replace(/\/$/, "")}${path}`;
  apiUrl.search = "";
  apiUrl.hash = "";
  return apiUrl.toString();
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(new URL(`${API_BASE.replace(/\/$/, "")}${path}`, window.location.href), {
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
  detail: (id: string): Promise<SessionDetail> => request(`/sessions/${id}`),
  start: (id: string, playerId: string): Promise<SessionDetail> =>
    request(`/sessions/${id}/start?player_id=${encodeURIComponent(playerId)}`, { method: "POST" }),
  delete: (session_id: string): Promise<{ session_id: string; deleted: boolean }> =>
    request(`/sessions/${session_id}`, { method: "DELETE" }),
};

export const players = {
  join: (
    session_id: string,
    player_id: string,
    name: string,
  ): Promise<JoinResult> =>
    request(`/sessions/${session_id}/players/${player_id}/join`, {
      method: "POST", body: JSON.stringify({ name }),
    }),
};

export const scenes = {
  opening: (session_id: string, player_id: string): Promise<OpeningScene> =>
    request(`/sessions/${session_id}/players/${player_id}/opening`),
};

export const rounds = {
  submit: (session_id: string, round_number: number, player_id: string, intent: string): Promise<IntentResult> =>
    request(`/sessions/${session_id}/rounds/${round_number}/intents`, {
      method: "POST", body: JSON.stringify({ player_id, intent }),
    }),
};
