export interface FeedEntry {
  id: string;
  round: number;
  type: "narration" | "system" | "intent";
  text: string;
  timestamp: string;
}
