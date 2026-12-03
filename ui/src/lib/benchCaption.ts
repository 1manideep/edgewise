import type { BenchResponse } from "./api";

const WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];

/**
 * The Bench screen's one-line caption, said from the run itself, so it never names an arm the run
 * does not have. Arms are listed in letter order with their names.
 */
export function benchCaption(data: BenchResponse | null | undefined): string {
  if (data && "world" in data) return "World v2, counted: the same questions through every arm, scored from the transcripts.";
  if (!data || data.summary === null || !("set" in data)) return "The same questions through every arm, scored against one grant.";
  const s = data.summary;
  const n = Object.keys(s.by_question).length;
  const arms = Object.entries(s.arms)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([letter, arm]) => `${arm.name} (${letter})`);
  const list = arms.length > 1 ? `${arms.slice(0, -1).join(", ")} and ${arms[arms.length - 1]}` : (arms[0] ?? "");
  const count = WORDS[arms.length] ?? String(arms.length);
  const q = `${n.toLocaleString("en-US")} ${n === 1 ? "question" : "questions"}`;
  if (!arms.length) return `The same ${q}, with no arms run yet.`;
  return `The same ${q} through ${count} ${arms.length === 1 ? "arm" : "arms"}: ${list}.`;
}
