// From graph data to the flat arrays the renderer draws: each star's place, colour, magnitude and
// twinkle; the resting constellation lines; the field of background stars; region splats; and a grid
// for finding the star under the pointer. Built once per change of data, never per frame.

import { css, hashString, kelvinToRgb, rng } from "./color.ts";
import { degrees } from "./layout.ts";
import { FIELD_FLOATS, LINE_FLOATS, SPLAT_FLOATS, STAR_STATIC, type SkyLook } from "./gl/renderer.ts";
import type { LinkKind, Rgb, SkyLayout, SkyLink, SkyRegion, SkyStar, StarKind } from "./types.ts";

export interface ResolvedKind {
  rgb: Rgb;
  base: number;
  gain: number;
  spikes: boolean;
  lettering: "constellation" | "designation" | "none";
  symbol: NonNullable<StarKind["symbol"]>;
  twinkle: number;
  name: string;
}

export function resolveKind(kind: StarKind | undefined, name: string): ResolvedKind {
  return {
    rgb: kind?.color ?? kelvinToRgb(kind?.kelvin ?? 7000, kind?.saturation ?? 1),
    base: kind?.base ?? 0.15,
    gain: kind?.gain ?? 0.7,
    spikes: kind?.spikes ?? false,
    lettering: kind?.lettering ?? "designation",
    symbol: kind?.symbol ?? "none",
    twinkle: kind?.twinkle ?? 0.5,
    name: kind?.name ?? name,
  };
}

/** The pale cyan blue of a planetarium's chart lines. */
export const LINE_RGB: Rgb = [150, 184, 228];

export interface Scene {
  stars: SkyStar[];
  index: Map<string, number>;
  xy: Float32Array;
  mag: Float32Array;
  kinds: ResolvedKind[];
  links: SkyLink[];
  linkIndex: Map<string, number>;
  /** Star index at each end of each link. */
  ends: Int32Array;
  /** Link indices touching each star. */
  adj: number[][];
  statics: Float32Array;
  baseLines: Float32Array;
  /** Pixel gap left clear at a star's end of a line, by star. */
  trim: Float32Array;
  bounds: { x0: number; y0: number; x1: number; y1: number };
  grid: Grid;
  linkKinds: Record<string, LinkKind>;
}

export interface Grid {
  cell: number;
  cells: Map<string, number[]>;
}

const cellKey = (cx: number, cy: number) => `${cx},${cy}`;

export function buildScene(
  starsIn: readonly SkyStar[],
  linksIn: readonly SkyLink[],
  layout: SkyLayout,
  kindMap: Record<string, StarKind>,
  linkKinds: Record<string, LinkKind>,
): Scene {
  // Only stars with a place are drawn; only links with both ends drawn are drawn.
  const stars = starsIn.filter((s) => layout.has(s.id));
  const index = new Map(stars.map((s, i) => [s.id, i]));
  const links = linksIn.filter((l) => index.has(l.from) && index.has(l.to) && l.from !== l.to);
  const linkIndex = new Map(links.map((l, i) => [l.id, i]));
  const n = stars.length;
  const deg = degrees(stars, links);
  const maxDeg = Math.max(1, ...deg.values());
  const kindCache = new Map<string, ResolvedKind>();
  const kinds = stars.map((s) => {
    let k = kindCache.get(s.kind);
    if (!k) {
      k = resolveKind(kindMap[s.kind], s.kind);
      kindCache.set(s.kind, k);
    }
    return k;
  });

  const xy = new Float32Array(n * 2);
  const mag = new Float32Array(n);
  const trim = new Float32Array(n);
  const statics = new Float32Array(n * STAR_STATIC);
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  stars.forEach((s, i) => {
    const p = layout.get(s.id)!;
    const k = kinds[i]!;
    const m = s.magnitude ?? Math.min(1, k.base + k.gain * (Math.log1p(deg.get(s.id) ?? 0) / Math.log1p(maxDeg)));
    xy[i * 2] = p.x;
    xy[i * 2 + 1] = p.y;
    mag[i] = m;
    trim[i] = 3.5 + m * 4 + (k.spikes ? 3 : 0);
    x0 = Math.min(x0, p.x);
    y0 = Math.min(y0, p.y);
    x1 = Math.max(x1, p.x);
    y1 = Math.max(y1, p.y);
    // Some stars twinkle and some hold steady, and the same star always behaves the same way.
    const r = rng(hashString(s.id));
    const twinkles = r() < 0.6;
    const o = i * STAR_STATIC;
    statics[o] = p.x;
    statics[o + 1] = p.y;
    statics[o + 2] = k.rgb[0] / 255;
    statics[o + 3] = k.rgb[1] / 255;
    statics[o + 4] = k.rgb[2] / 255;
    statics[o + 5] = m;
    statics[o + 6] = twinkles ? k.twinkle * (0.35 + r() * 0.5) * (1 - m * 0.45) : 0;
    statics[o + 7] = r() * Math.PI * 2;
    statics[o + 8] = 0.6 + r() * 1.7;
    statics[o + 9] = k.spikes ? 1 : 0;
  });

  const ends = new Int32Array(links.length * 2);
  const adj: number[][] = stars.map(() => []);
  links.forEach((l, i) => {
    const a = index.get(l.from)!;
    const b = index.get(l.to)!;
    ends[i * 2] = a;
    ends[i * 2 + 1] = b;
    adj[a]!.push(i);
    adj[b]!.push(i);
  });
  const baseLines = new Float32Array(links.length * LINE_FLOATS);
  links.forEach((l, i) => {
    const style = linkKinds[l.kind] ?? {};
    writeLine(baseLines, i, xy, ends[i * 2]!, ends[i * 2 + 1]!, trim, LINE_RGB, style.alpha ?? 0.16, style.width ?? 0.8, style.dash, 1);
  });

  // A grid over layout space for finding the star under the pointer.
  const cell = Math.max(20, Math.sqrt(((x1 - x0 || 1) * (y1 - y0 || 1)) / Math.max(1, n)) * 2);
  const cells = new Map<string, number[]>();
  for (let i = 0; i < n; i++) {
    const key = cellKey(Math.floor(xy[i * 2]! / cell), Math.floor(xy[i * 2 + 1]! / cell));
    const list = cells.get(key);
    if (list) list.push(i);
    else cells.set(key, [i]);
  }

  return {
    stars,
    index,
    xy,
    mag,
    kinds,
    links,
    linkIndex,
    ends,
    adj,
    statics,
    baseLines,
    trim,
    bounds: Number.isFinite(x0) ? { x0, y0, x1, y1 } : { x0: -1, y0: -1, x1: 1, y1: 1 },
    grid: { cell, cells },
    linkKinds,
  };
}

export function writeLine(
  out: Float32Array,
  slot: number,
  xy: Float32Array,
  a: number,
  b: number,
  trim: Float32Array,
  rgb: Rgb,
  alpha: number,
  width: number,
  dash: readonly [number, number] | undefined,
  progress: number,
  trimScale = 1,
) {
  const o = slot * LINE_FLOATS;
  out[o] = xy[a * 2]!;
  out[o + 1] = xy[a * 2 + 1]!;
  out[o + 2] = xy[b * 2]!;
  out[o + 3] = xy[b * 2 + 1]!;
  out[o + 4] = rgb[0] / 255;
  out[o + 5] = rgb[1] / 255;
  out[o + 6] = rgb[2] / 255;
  out[o + 7] = alpha;
  out[o + 8] = width;
  out[o + 9] = dash ? dash[0] : 0;
  out[o + 10] = dash ? dash[1] : 0;
  out[o + 11] = progress;
  out[o + 12] = trim[a]! * trimScale;
  out[o + 13] = trim[b]! * trimScale;
}

/** The star nearest a point in layout space, within `radius` layout units. */
export function starNear(scene: Scene, x: number, y: number, radius: number): number {
  const { cell, cells } = scene.grid;
  const span = Math.ceil(radius / cell);
  const cx = Math.floor(x / cell);
  const cy = Math.floor(y / cell);
  let best = -1;
  let bestD = radius * radius;
  for (let gx = cx - span; gx <= cx + span; gx++) {
    for (let gy = cy - span; gy <= cy + span; gy++) {
      for (const i of cells.get(cellKey(gx, gy)) ?? []) {
        const dx = scene.xy[i * 2]! - x;
        const dy = scene.xy[i * 2 + 1]! - y;
        // Brighter stars are a little easier to hit, as they look bigger.
        const d = (dx * dx + dy * dy) / (1 + scene.mag[i]! * 0.8);
        if (d < bestD) {
          bestD = d;
          best = i;
        }
      }
    }
  }
  return best;
}

/** The link nearest a point in layout space, within `radius` layout units. */
export function linkNear(scene: Scene, x: number, y: number, radius: number): number {
  let best = -1;
  let bestD = radius;
  const { xy, ends } = scene;
  for (let i = 0; i < scene.links.length; i++) {
    const ax = xy[ends[i * 2]! * 2]!;
    const ay = xy[ends[i * 2]! * 2 + 1]!;
    const bx = xy[ends[i * 2 + 1]! * 2]!;
    const by = xy[ends[i * 2 + 1]! * 2 + 1]!;
    if (x < Math.min(ax, bx) - radius || x > Math.max(ax, bx) + radius || y < Math.min(ay, by) - radius || y > Math.max(ay, by) + radius) continue;
    const dx = bx - ax;
    const dy = by - ay;
    const len = dx * dx + dy * dy;
    const t = len ? Math.max(0.08, Math.min(0.92, ((x - ax) * dx + (y - ay) * dy) / len)) : 0;
    const d = Math.hypot(x - (ax + t * dx), y - (ay + t * dy));
    if (d < bestD) {
      bestD = d;
      best = i;
    }
  }
  return best;
}

/** Reveal order for each star, 0 (first) to 1 (last). From an origin: outward by hops along links. */
export function revealOrder(scene: Scene, origin: string | null): Float32Array {
  const n = scene.stars.length;
  const out = new Float32Array(n);
  const start = origin != null ? scene.index.get(origin) : undefined;
  if (start === undefined) {
    // Dusk: the brightest first.
    for (let i = 0; i < n; i++) {
      const r = rng(hashString(scene.stars[i]!.id, 7));
      out[i] = (1 - scene.mag[i]!) * 0.62 + r() * 0.18;
    }
    return out;
  }
  const hop = new Int32Array(n).fill(-1);
  hop[start] = 0;
  const queue = [start];
  let max = 0;
  for (let q = 0; q < queue.length; q++) {
    const i = queue[q]!;
    for (const li of scene.adj[i]!) {
      const j = scene.ends[li * 2] === i ? scene.ends[li * 2 + 1]! : scene.ends[li * 2]!;
      if (hop[j] === -1) {
        hop[j] = hop[i]! + 1;
        max = Math.max(max, hop[j]!);
        queue.push(j);
      }
    }
  }
  for (let i = 0; i < n; i++) {
    const r = rng(hashString(scene.stars[i]!.id, 7));
    const h = hop[i]! < 0 ? max + 1 : hop[i]!;
    out[i] = (h / (max + 1)) * 0.72 + r() * 0.08;
  }
  return out;
}

export function buildSplats(scene: Scene, regions: readonly SkyRegion[], order: Float32Array): { data: Float32Array; count: number } {
  let count = 0;
  for (const r of regions) for (const id of r.stars) if (scene.index.has(id)) count += 1;
  const data = new Float32Array(count * SPLAT_FLOATS);
  let k = 0;
  const spacing = Math.sqrt(((scene.bounds.x1 - scene.bounds.x0) * (scene.bounds.y1 - scene.bounds.y0)) / Math.max(1, scene.stars.length));
  for (const r of regions) {
    for (const id of r.stars) {
      const i = scene.index.get(id);
      if (i === undefined) continue;
      const o = k * SPLAT_FLOATS;
      const rr = rng(hashString(id, 3));
      data[o] = scene.xy[i * 2]!;
      data[o + 1] = scene.xy[i * 2 + 1]!;
      data[o + 2] = spacing * (2.2 + rr() * 1.6) * (1 + scene.mag[i]! * 0.8);
      data[o + 3] = order[i]!;
      data[o + 4] = r.color[0] / 255;
      data[o + 5] = r.color[1] / 255;
      data[o + 6] = r.color[2] / 255;
      data[o + 7] = r.intensity ?? 1;
      k += 1;
    }
  }
  return { data, count };
}

// ---------------------------------------------------------------------------------------------------
// The far sky: its look, and the field of background stars that go with it.

/**
 * How much smaller stars are drawn when they sit closer than about 26 px apart on screen (a small
 * phone, say), so the sky stays a field of points instead of a blur of halos. 1 means full size;
 * it never goes below 0.55. `k` is the view's scale, screen pixels per layout unit.
 */
export function crowding(scene: { stars: readonly unknown[]; bounds: { x0: number; y0: number; x1: number; y1: number } }, k: number): number {
  const n = Math.max(1, scene.stars.length);
  const b = scene.bounds;
  const spacing = Math.sqrt(Math.max(1, (b.x1 - b.x0) * (b.y1 - b.y0)) / n) * k;
  return Math.max(0.55, Math.min(1, spacing / 26));
}

export function skyLook(seed: number, aspect: number, band: number): SkyLook {
  const r = rng(seed * 7919 + 11);
  // The Milky Way rises from low left to high right, the way it stands over a summer horizon. A tall
  // view gets a steeper band.
  const half = aspect / 2;
  return {
    seed: (seed % 97) + r() * 0.5,
    band,
    // It passes above the middle of the view, where a graph usually sits, and its bright core sits
    // low and to the left, so the stars that matter are seen against the darker sky.
    bandA: [-half * 1.1, 0.4 - r() * 0.06],
    bandB: [half * 1.1, -0.66 + r() * 0.06],
    bow: 0.05 + r() * 0.03,
    bulgeAt: 0.17 + r() * 0.05,
    zenith: [0.010, 0.015, 0.036],
    mid: [0.016, 0.030, 0.060],
    horizon: [0.028, 0.066, 0.088],
    glow: [0.07, 0.04, 0.022],
  };
}

const FIELD_COLOURS: [Rgb, number][] = [
  [kelvinToRgb(16000, 1.25), 0.16],
  [kelvinToRgb(9500, 1.2), 0.26],
  [kelvinToRgb(7000), 0.24],
  [kelvinToRgb(5600, 1.2), 0.16],
  [kelvinToRgb(4400, 1.3), 0.11],
  [kelvinToRgb(3300, 1.3), 0.07],
];

function pick(r: () => number): Rgb {
  let t = r();
  for (const [c, w] of FIELD_COLOURS) {
    t -= w;
    if (t <= 0) return c;
  }
  return FIELD_COLOURS[0]![0];
}

const gauss = (r: () => number) => (r() + r() + r() + r() - 2) / 0.577;

/**
 * Background stars for a sky texture of w by h CSS pixels: a few thousand faint ones everywhere and
 * more crowded into the Milky Way, with a long tail of brighter ones. The same seed and size always give
 * the same field.
 */
export function buildField(seed: number, w: number, h: number, look: SkyLook, density = 1): { data: Float32Array; count: number } {
  const aspect = w / h;
  const count = Math.round(Math.max(3000, Math.min(30000, ((w * h) / 58) * density)));
  const data = new Float32Array(count * FIELD_FLOATS);
  const r = rng(seed * 31 + 5);
  const [ax, ay] = look.bandA;
  const [bx, by] = look.bandB;
  const L = Math.hypot(bx - ax, by - ay);
  const dx = (bx - ax) / L;
  const dy = (by - ay) / L;
  for (let i = 0; i < count; i++) {
    let px: number;
    let py: number;
    const inBand = r() < 0.5;
    if (inBand) {
      const u = r();
      const bulge = Math.exp(-Math.pow((u - look.bulgeAt) / 0.17, 2));
      const off = gauss(r) * (0.06 + 0.06 * bulge);
      const bow = look.bow * (u - 0.5) * (u - 0.5) * 4 - look.bow;
      px = ax + dx * u * L - dy * (off + bow);
      py = ay + dy * u * L + dx * (off + bow);
    } else {
      px = (r() - 0.5) * aspect;
      py = r() - 0.5;
    }
    const m = Math.pow(r(), inBand ? 9 : 7);
    const o = i * FIELD_FLOATS;
    data[o] = px / aspect + 0.5;
    data[o + 1] = py + 0.5;
    data[o + 2] = 0.42 + m * 1.25 + r() * 0.12;
    data[o + 3] = Math.min(0.85, 0.14 + Math.pow(r(), 2.2) * 0.32 + m * 0.6);
    data[o + 4] = m > 0.12 ? 0.35 + r() * 0.45 : r() * 0.25;
    data[o + 5] = r();
    const c = pick(r);
    data[o + 6] = c[0] / 255;
    data[o + 7] = c[1] / 255;
    data[o + 8] = c[2] / 255;
  }
  return { data, count };
}

export { css };
