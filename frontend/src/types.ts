export type SessionId = string;
export type PlayerId = string;
export type CharacterId = string;

export interface SessionSummary {
  session_id: SessionId;
  name: string;
  scenario_id: string;
  max_players: number;
  is_active: boolean;
  status: string;
  player_count: number;
}

export interface SessionDetail {
  session_id: SessionId;
  status: string;
  round_number: number;
  max_players: number;
  players: { player_id: PlayerId; name: string; character_id: CharacterId; character_name: string; submitted: boolean }[];
}

export interface IntentResult {
  status: "waiting" | "resolved";
  round_number: number;
  submitted?: number;
  total?: number;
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
  visible_characters: string[];
  character: CharacterProfile;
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
