// Where each star sits. A force layout places linked stars near each other, so a hub and what hangs off
// it read as one constellation; then the result is spread to the shape of a sky (wider than tall, the
// crowded middle thinned out) so it fills the view the way stars do, not as a ball of string.
//
// It is deterministic: stars and links are sorted first, the starting positions and the simulation's
// own jitter come from a seeded generator, and the tick count is fixed. The same graph and seed give
// the same sky on every load, which is what lets screenshots and video takes match. Results are cached
// in memory and, when the browser allows it, in localStorage.

import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";
import { hashString, rng } from "./color.ts";
import type { SkyLayout, SkyLink, SkyStar } from "./types.ts";

export interface LayoutOptions {
  seed?: number;
  /** Width over height of the finished sky. */
  aspect?: number;
  /** How much the crowded middle is evened out, 0 (as the forces left it) to 1 (even density). */
  spread?: number;
  /** Preferred length of a link in layout units. Defaults by how connected its ends are. */
  linkLength?: (link: SkyLink) => number;
  /** Simulation ticks. Defaults to fewer ticks for larger graphs: about 2 s once at 4,000 stars, then cached. */
  ticks?: number;
  /** Keep the result in localStorage under this prefix. Set to null to skip storage. */
  storageKey?: string | null;
}

interface Node extends SimulationNodeDatum {
  id: string;
  deg: number;
}

interface Edge {
  source: Node;
  target: Node;
  link: SkyLink;
}

const VERSION = 3;
const memory = new Map<string, SkyLayout>();

/** A key for this exact graph and these options. Order of the input does not matter. */
export function layoutKey(stars: readonly SkyStar[], links: readonly SkyLink[], options: LayoutOptions = {}): string {
  const ids = stars.map((s) => s.id).sort();
  const ls = links.map((l) => `${l.from}>${l.to}>${l.kind}`).sort();
  let h = hashString(`v${VERSION}|${options.seed ?? 1}|${options.aspect ?? 1.6}|${options.spread ?? 0.55}|${options.ticks ?? ""}`);
  for (const id of ids) h = hashString(id, h);
  for (const l of ls) h = hashString(l, h);
  return `${ids.length}.${ls.length}.${h.toString(36)}`;
}

function readStored(key: string): SkyLayout | null {
  try {
    const raw = globalThis.localStorage?.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { ids: string[]; xy: number[] };
    const out = new Map<string, { x: number; y: number }>();
    parsed.ids.forEach((id, i) => out.set(id, { x: parsed.xy[i * 2] ?? 0, y: parsed.xy[i * 2 + 1] ?? 0 }));
    return out;
  } catch {
    return null;
  }
}

function writeStored(key: string, layout: SkyLayout): void {
  try {
    const ids = [...layout.keys()];
    const xy: number[] = [];
    for (const id of ids) {
      const p = layout.get(id)!;
      xy.push(Math.round(p.x * 10) / 10, Math.round(p.y * 10) / 10);
    }
    globalThis.localStorage?.setItem(key, JSON.stringify({ ids, xy }));
  } catch {
    // Storage is a convenience: full, blocked or missing, the layout is simply computed again.
  }
}

/** Lay out the sky. Fast to call again: the same input returns the cached result. */
export function computeLayout(stars: readonly SkyStar[], links: readonly SkyLink[], options: LayoutOptions = {}): SkyLayout {
  const key = layoutKey(stars, links, options);
  const hit = memory.get(key);
  if (hit) return hit;
  const storageKey = options.storageKey === undefined ? "night-sky:layout" : options.storageKey;
  const stored = storageKey ? readStored(`${storageKey}:${key}`) : null;
  // Rounded values come back from storage; round fresh ones too so a stored sky and a fresh one match.
  const result = stored ?? round(runLayout(stars, links, options));
  memory.set(key, result);
  if (!stored && storageKey) writeStored(`${storageKey}:${key}`, result);
  return result;
}

function round(layout: Map<string, { x: number; y: number }>): SkyLayout {
  for (const p of layout.values()) {
    p.x = Math.round(p.x * 10) / 10;
    p.y = Math.round(p.y * 10) / 10;
  }
  return layout;
}

function runLayout(stars: readonly SkyStar[], links: readonly SkyLink[], options: LayoutOptions): Map<string, { x: number; y: number }> {
  const seed = options.seed ?? 1;
  const aspect = options.aspect ?? 1.6;
  const spread = options.spread ?? 0.55;
  const random = rng(seed);

  const sorted = [...stars].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const nodes: Node[] = sorted.map((s) => ({ id: s.id, deg: 0 }));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const edges: Edge[] = [];
  const sortedLinks = [...links].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  for (const l of sortedLinks) {
    const s = byId.get(l.from);
    const t = byId.get(l.to);
    if (!s || !t || s === t) continue;
    s.deg += 1;
    t.deg += 1;
    edges.push({ source: s, target: t, link: l });
  }
  const n = nodes.length;
  if (!n) return new Map();
  // Start from a seeded scatter over a disc sized for the count, so nothing depends on input order.
  const r0 = 18 * Math.sqrt(n);
  for (const node of nodes) {
    const a = random() * Math.PI * 2;
    const r = r0 * Math.sqrt(random());
    node.x = Math.cos(a) * r;
    node.y = Math.sin(a) * r;
  }

  const length =
    options.linkLength ??
    ((l: SkyLink) => {
      const a = byId.get(l.from)?.deg ?? 1;
      const b = byId.get(l.to)?.deg ?? 1;
      return 22 + 9 * Math.sqrt(Math.min(a, b));
    });
  const ticks = options.ticks ?? Math.round(Math.max(140, Math.min(320, 320 * Math.sqrt(600 / Math.max(600, n)))));

  const sim = forceSimulation<Node, Edge>(nodes)
    .randomSource(rng(seed ^ 0x9e3779b9))
    .force(
      "link",
      forceLink<Node, Edge>(edges)
        .distance((e) => length(e.link))
        .strength((e) => 0.9 / Math.min(e.source.deg, e.target.deg)),
    )
    .force(
      "charge",
      forceManyBody<Node>()
        .strength((d) => -(26 + Math.min(420, 7 * d.deg)))
        .theta(n > 1500 ? 1.1 : 0.9)
        .distanceMax(600),
    )
    .force("collide", forceCollide<Node>((d) => 3 + Math.sqrt(d.deg) * 1.6).iterations(1))
    .force("x", forceX<Node>(0).strength(0.03))
    .force("y", forceY<Node>(0).strength(0.03 * aspect))
    .stop();
  sim.tick(ticks);

  return shapeLikeASky(nodes, aspect, spread);
}

/**
 * Stretch to the sky's aspect and thin the crowded middle: every star keeps its direction from the
 * centre, and its distance moves part of the way toward the one an even spread would give it.
 */
function shapeLikeASky(nodes: Node[], aspect: number, spread: number): Map<string, { x: number; y: number }> {
  const n = nodes.length;
  let cx = 0;
  let cy = 0;
  for (const p of nodes) {
    cx += p.x ?? 0;
    cy += p.y ?? 0;
  }
  cx /= n;
  cy /= n;
  const xs = nodes.map((p) => Math.abs((p.x ?? 0) - cx)).sort((a, b) => a - b);
  const ys = nodes.map((p) => Math.abs((p.y ?? 0) - cy)).sort((a, b) => a - b);
  const q = (arr: number[]) => arr[Math.min(arr.length - 1, Math.floor(arr.length * 0.96))] || 1;
  const sx = q(xs);
  const sy = q(ys);
  const pts = nodes.map((p) => ({ id: p.id, x: ((p.x ?? 0) - cx) / sx, y: ((p.y ?? 0) - cy) / sy }));
  const order = pts.map((p, i) => ({ i, r: Math.hypot(p.x, p.y) })).sort((a, b) => a.r - b.r);
  const rMax = order[Math.min(order.length - 1, Math.floor(order.length * 0.96))]?.r || 1;
  order.forEach((o, rank) => {
    const p = pts[o.i]!;
    const even = rMax * Math.sqrt((rank + 0.5) / n);
    const r = o.r || 1e-6;
    const target = r + (even - r) * spread;
    p.x *= target / r;
    p.y *= target / r;
  });
  // The sky grows with the square root of the count, so stars keep about the same spacing at any size.
  const W = 500 * Math.sqrt(Math.max(1, n) / 300);
  const H = W / aspect;
  const out = new Map<string, { x: number; y: number }>();
  for (const p of pts) out.set(p.id, { x: p.x * W, y: p.y * H });
  return out;
}

/** How many links each star has, which is what its brightness follows when no magnitude is given. */
export function degrees(stars: readonly SkyStar[], links: readonly SkyLink[]): Map<string, number> {
  const d = new Map<string, number>();
  for (const s of stars) d.set(s.id, 0);
  for (const l of links) {
    if (d.has(l.from) && d.has(l.to)) {
      d.set(l.from, d.get(l.from)! + 1);
      d.set(l.to, d.get(l.to)! + 1);
    }
  }
  return d;
}
