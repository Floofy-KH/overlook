export type SessionId = string;
export type PlayerId = string;
export type CharacterId = string;

export interface SessionSummary {
  session_id: SessionId;
  name: string;
  scenario_id: string;
  max_players: number;
  is_active: boolean;
}

export interface JoinResult {
  session_id: SessionId;
  player_id: PlayerId;
  character_id: CharacterId;
}

export interface CharacterProfile {
  character_id: CharacterId;
  name: string;
  archetype: string;
  location: string;
  sanity: number;
  max_sanity: number;
  rift: number;
  dread: number;
}

export interface OpeningScene {
  session_id: SessionId;
  player_id: PlayerId;
  opening: string;
  character: CharacterProfile;
}

export interface ResolveRoundRequest {
  intents: Record<PlayerId, string>;
}

export interface NPCDialogue {
  npc_id: string;
  npc_name: string;
  text: string;
  belief_mode: string;
}

export interface CharacterNarration {
  prose_summary: string;
  event_summaries: string[];
  npc_dialogues: NPCDialogue[];
}

export interface ResolveRoundResponse {
  session_id: SessionId;
  round_number: number;
  success: boolean;
  events_generated: number;
  keeper_summary: string;
  characters: Partial<Record<CharacterId, CharacterNarration>>;
  llm_stats: Record<string, unknown>;
}

export interface WSMessage {
  type: string;
  [key: string]: unknown;
}

export type NarrationClientMessage =
  | {
      type: "narration";
      round_number: number;
      prose_summary: string;
      event_summaries: string[];
      npc_dialogues: NPCDialogue[];
    }
  | ACKMessage;

export interface ACKMessage {
  type: "ack";
  round_number: number;
}
