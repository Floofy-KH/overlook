export interface FeedEntry {
  id: string;
  round: number;
  type: "narration" | "npc" | "system" | "intent";
  text: string;
  timestamp: string;
}
