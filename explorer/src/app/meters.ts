// The budget as the page shows it: how much of each limit this question has used so far. The walker
// reports what is left; a meter that fills as the agent reads is easier to read than one that empties.

import type { Limits } from "../engine/scope.ts";
import type { Budget } from "../engine/walker.ts";

export interface Meter {
  name: "hops" | "items" | "characters";
  used: number;
  total: number;
  /** 0 to 1, how much of the limit is used. */
  share: number;
  /** The whole limit is used: the next call that needs more stops short. */
  full: boolean;
}

export function budgetMeters(limits: Limits, left: Budget | null): Meter[] {
  const rows: [Meter["name"], number, number | undefined][] = [
    ["hops", limits.max_hops_per_session, left?.hops_left],
    ["items", limits.max_items_per_session, left?.items_left],
    ["characters", limits.max_chars_per_session, left?.chars_left],
  ];
  return rows.map(([name, total, rest]) => {
    const used = Math.max(0, Math.min(total, total - (rest ?? total)));
    return { name, used, total, share: total > 0 ? used / total : 0, full: total > 0 && used >= total };
  });
}
