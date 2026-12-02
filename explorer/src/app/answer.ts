// The answer the page gives at the end of a demo question's written walk. The question's own answer
// may rest on nodes the scope hides; the agent cannot know those, so it says what it can cite instead.

import type { DemoQuestion } from "../engine/relate.ts";

export function honestAnswer(question: Pick<DemoQuestion, "answer" | "needs">, seen: Iterable<string>): { text: string; cites: string[] } {
  const shown = new Set(seen);
  const cites = question.needs.filter((id) => shown.has(id));
  if (cites.length === question.needs.length) return { text: question.answer, cites };
  if (!cites.length) return { text: "I cannot answer this from what my scope lets me see.", cites };
  return {
    text: `I can only answer this in part. I found ${cites.join(", ")}; the rest of what the question needs is outside what my scope lets me see.`,
    cites,
  };
}
