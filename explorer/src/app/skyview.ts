// What the sky draws, worked out away from the page so it can be tested on its own: which stars and lines
// an agent's sky holds, what each call of a walk adds to it, and when each call lands in a playback.

import type { SkyWalk } from "@manideep/night-sky";
import type { Edge } from "../engine/provenance.ts";
import type { ViewEdge, ViewNode } from "../engine/region.ts";
import type { SceneWalk } from "../ui/sky.ts";

/** A line's id on the sky: the edge in its relationship's own direction, as the main UI writes it. */
export const edgeKey = (e: readonly [string, string, string]): string => `${e[0]}|${e[1]}|${e[2]}`;

/**
 * An agent's sky holds only what its grant lets it see: nodes in scope, and edges in scope between two of
 * them. Nothing outside is drawn, not even dimmed. Its stars rise from the best connected one.
 */
export function visibleSky(
  nodes: readonly ViewNode[],
  edges: readonly ViewEdge[],
): { nodes: ViewNode[]; edges: ViewEdge[]; partial: boolean; revealFrom: string | null } {
  const shown = nodes.filter((n) => n.in_scope);
  const ids = new Set(shown.map((n) => n.id));
  const lines = edges.filter((e) => e.in_scope && ids.has(e.from) && ids.has(e.to));
  const partial = shown.length < nodes.length || lines.length < edges.length;
  if (!partial) return { nodes: [...nodes], edges: [...edges], partial, revealFrom: null };
  const degree = new Map<string, number>();
  for (const e of lines) {
    degree.set(e.from, (degree.get(e.from) ?? 0) + 1);
    degree.set(e.to, (degree.get(e.to) ?? 0) + 1);
  }
  let revealFrom: string | null = null;
  let best = -1;
  for (const n of shown) {
    const d = degree.get(n.id) ?? 0;
    if (d > best || (d === best && revealFrom !== null && n.id < revealFrom)) {
      best = d;
      revealFrom = n.id;
    }
  }
  return { nodes: shown, edges: lines, partial, revealFrom };
}

/** One call of a walk on the sky: the nodes it showed the agent and the edges it walked, each for the first time. */
export interface SkyStep {
  stars: string[];
  edges: Edge[];
}

/**
 * One step per call. Each outcome carries the session's whole record so far (every node shown, every edge
 * walked); a step is what that call added. A refused call, or one that adds nothing, is an empty step: it
 * still takes its turn, so the sky keeps time with the log.
 */
export function walkSteps(outcomes: readonly { seen: readonly string[]; walked: readonly Edge[] }[]): SkyStep[] {
  const stars = new Set<string>();
  const lines = new Set<string>();
  return outcomes.map((o) => {
    const step: SkyStep = { stars: [], edges: [] };
    for (const e of o.walked) {
      const k = edgeKey(e);
      if (lines.has(k)) continue;
      lines.add(k);
      step.edges.push([e[0], e[1], e[2]]);
    }
    for (const id of o.seen) {
      if (stars.has(id)) continue;
      stars.add(id);
      step.stars.push(id);
    }
    return step;
  });
}

/**
 * The pace of a playback, in milliseconds. The night-sky package starts a walk after a short lead and keeps
 * any gap between steps of at least 650 ms as it is, so a step placed at PLAY_LEAD + i * PLAY_GAP lands on
 * the sky when the page shows its call in the log. tests/skyview.test.ts checks these against the package.
 */
export const PLAY_LEAD = 500;
export const PLAY_GAP = 680;

export interface Playback {
  /** The steps the sky draws, in order. */
  steps: SkyStep[];
  /** When each of those steps lands, from the start of the playback. */
  times: number[];
  /** When each new call lands, so the page shows it in the log at the same moment. */
  reveal: number[];
}

/**
 * A playback of new calls after the ones already on screen. What the sky already showed is drawn again first,
 * quickly and all at once: its stars in one step, then its lines in the next, so no line waits for another.
 * Then each new call takes its own turn.
 */
export function playback(shown: readonly SkyStep[], fresh: readonly SkyStep[]): Playback {
  const lead: SkyStep[] = [];
  const stars = [...new Set(shown.flatMap((s) => s.stars))];
  const edges = shown.flatMap((s) => s.edges);
  if (stars.length) lead.push({ stars, edges: [] });
  if (edges.length) lead.push({ stars: [], edges });
  const steps = [...lead, ...fresh.map((s) => ({ stars: [...s.stars], edges: [...s.edges] }))];
  const times = steps.map((_, i) => PLAY_LEAD + i * PLAY_GAP);
  return { steps, times, reveal: fresh.map((_, k) => times[lead.length + k] as number) };
}

/**
 * A walk as the night-sky package takes it. Steps keep the page's times; with none (reduced motion) the
 * walk is drawn at once. A walk the page started before the sky was up (`late`) is drawn at once too:
 * the log is already ahead of it, and replaying it from the start would put the sky behind the log.
 */
export function skyWalk(w: SceneWalk, late = false): SkyWalk {
  const times = w.times;
  return {
    id: w.id,
    steps: w.steps.map((s, i) => ({ at: times?.[i] ?? i * PLAY_GAP, stars: [...s.stars], links: s.edges.map(edgeKey) })),
    path: w.path.map(edgeKey),
    drawn: times === null || late,
  };
}
