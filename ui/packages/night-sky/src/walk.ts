// A walk drawn as a constellation. The plan turns a walk's steps into a timeline: when each star lights,
// when each line starts and finishes drawing, and when the answer's path is lit at the end. Times follow
// the real gaps between steps, divided by the speed; gaps too short to see are stretched to a minimum
// and long waits are shortened to a maximum, so a replay reads at any pace.
//
// Pure functions with no DOM, so the timing can be tested on its own.

import type { SkyWalk } from "./types.ts";

export interface PlanOptions {
  /** Shortest gap between steps, in real milliseconds before the speed is applied. */
  minGap?: number;
  /** Longest gap between steps, in real milliseconds before the speed is applied. */
  maxGap?: number;
  /** How long one line takes to draw at speed 1. */
  lineMs?: number;
  /** Pause before the first step at speed 1. */
  lead?: number;
  /** Pause before the answer's path is lit at speed 1. */
  pathPause?: number;
  /** Time between lighting one path line and the next at speed 1. */
  pathStep?: number;
}

export interface PlannedLink {
  /** The end the line is drawn from, and the end it reaches. */
  from: string;
  to: string;
  t0: number;
  t1: number;
  /** When it is lit as part of the answer's path, if it is on it. */
  path: number | null;
}

export interface WalkPlan {
  stars: Map<string, number>;
  links: Map<string, PlannedLink>;
  /** When each step happens on the replay clock. */
  steps: number[];
  /** When the answer's path starts to light. */
  pathAt: number;
  /** When everything is drawn. */
  duration: number;
  speed: number;
}

export const PLAN_DEFAULTS: Required<PlanOptions> = {
  minGap: 650,
  maxGap: 2600,
  lineMs: 520,
  lead: 500,
  pathPause: 700,
  pathStep: 260,
};

export function planWalk(
  walk: SkyWalk,
  ends: (linkId: string) => { from: string; to: string } | undefined,
  options: PlanOptions = {},
): WalkPlan {
  const o = { ...PLAN_DEFAULTS, ...options };
  const speed = walk.speed && walk.speed > 0 ? walk.speed : 1;
  const stars = new Map<string, number>();
  const links = new Map<string, PlannedLink>();
  const steps: number[] = [];
  let t = o.lead / speed;
  let prev: number | null = null;
  let last = t;

  for (const step of walk.steps) {
    if (prev !== null) {
      const gap = Math.max(o.minGap, Math.min(o.maxGap, step.at - prev));
      t += gap / speed;
    }
    prev = step.at;
    steps.push(t);
    last = Math.max(last, t);
    for (const id of step.links) {
      if (links.has(id)) continue;
      const e = ends(id);
      if (!e) continue;
      // Draw from the end that is already lit; when neither or both are, follow the link's direction.
      const fromLit = stars.has(e.from);
      const toLit = stars.has(e.to);
      const [a, b] = !fromLit && toLit ? [e.to, e.from] : [e.from, e.to];
      // A line can only leave a star once that star is lit, so lines in one step chain when they must.
      const t0 = Math.max(t, stars.get(a) ?? t);
      const t1 = t0 + o.lineMs / speed;
      if (!stars.has(a)) stars.set(a, t0);
      if (!stars.has(b)) stars.set(b, t1);
      links.set(id, { from: a, to: b, t0, t1, path: null });
      last = Math.max(last, t1);
    }
    for (const id of step.stars) {
      if (!stars.has(id)) stars.set(id, t);
    }
  }

  // The answer's path: lit line by line in the order the walk drew it; a path line the walk never drew
  // is drawn now.
  const pathAt = last + o.pathPause / speed;
  let end = last;
  const path = (walk.path ?? []).filter((id) => links.has(id) || ends(id));
  const ordered = [...path].sort((x, y) => (links.get(x)?.t0 ?? Infinity) - (links.get(y)?.t0 ?? Infinity));
  ordered.forEach((id, i) => {
    const at = pathAt + (i * o.pathStep) / speed;
    let l = links.get(id);
    if (!l) {
      const e = ends(id)!;
      l = { from: e.from, to: e.to, t0: at, t1: at + o.lineMs / speed, path: null };
      links.set(id, l);
      if (!stars.has(e.from)) stars.set(e.from, at);
      if (!stars.has(e.to)) stars.set(e.to, l.t1);
    }
    l.path = at;
    end = Math.max(end, at + o.lineMs / speed, l.t1);
  });

  return { stars, links, steps, pathAt, duration: end, speed };
}

/** How far a line is drawn at time t, 0 to 1. */
export function lineProgress(l: PlannedLink, t: number): number {
  if (t <= l.t0) return 0;
  if (t >= l.t1) return 1;
  const x = (t - l.t0) / (l.t1 - l.t0);
  // Ease out, so a line arrives at its star gently.
  return 1 - Math.pow(1 - x, 2.2);
}

/** A star's flare at time t: a bright pulse when it lights, settling over about a second. */
export function flare(litAt: number | undefined, t: number, speed = 1): number {
  if (litAt === undefined || t < litAt) return 0;
  const dt = (t - litAt) * speed;
  return Math.exp(-dt / 420) * Math.min(1, dt / 60);
}

/** The steps that have happened by time t. */
export function stepsDone(plan: WalkPlan, t: number): number {
  let n = 0;
  for (const s of plan.steps) if (s <= t) n += 1;
  return n;
}
