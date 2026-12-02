// From graph data to the flat arrays the renderer draws: each star's place, colour, magnitude and
// twinkle; the resting constellation lines; the field of background stars; and a grid for finding the
// star under the pointer. Built once per change of data, never per frame.

import { css, hashString, kelvinToRgb, rng } from "./color.ts";
import { degrees } from "./layout.ts";
import { FIELD_FLOATS, LINE_FLOATS, STAR_STATIC } from "./gl/renderer.ts";
import type { LinkKind, Rgb, SkyLayout, SkyLink, SkyStar, StarKind } from "./types.ts";

export interface ResolvedKind {
  rgb: Rgb;
  base: number;
  gain: number;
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
    lettering: kind?.lettering ?? "designation",
    symbol: kind?.symbol ?? "none",
    twinkle: kind?.twinkle ?? 0.5,
    name: kind?.name ?? name,
  };
}

/** The pale blue of a star chart's lines. */
export const LINE_RGB: Rgb = [150, 178, 222];

/** The dark of the sky: near black with a trace of blue, the colour of a clear night far from towns. */
export const SKY_RGB: Rgb = [5, 6, 11];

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
    trim[i] = 3 + m * 2.5;
    x0 = Math.min(x0, p.x);
    y0 = Math.min(y0, p.y);
    x1 = Math.max(x1, p.x);
    y1 = Math.max(y1, p.y);
    // A few stars swell and fade, slowly and only a little; the rest hold steady. The same star always
    // behaves the same way.
    const r = rng(hashString(s.id));
    const twinkles = r() < 0.16;
    const o = i * STAR_STATIC;
    statics[o] = p.x;
    statics[o + 1] = p.y;
    statics[o + 2] = k.rgb[0] / 255;
    statics[o + 3] = k.rgb[1] / 255;
    statics[o + 4] = k.rgb[2] / 255;
    statics[o + 5] = m;
    statics[o + 6] = twinkles ? k.twinkle * (0.12 + r() * 0.2) : 0;
    statics[o + 7] = r() * Math.PI * 2;
    statics[o + 8] = 0.38 + r() * 0.45;
    statics[o + 9] = 0;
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
    writeLine(baseLines, i, xy, ends[i * 2]!, ends[i * 2 + 1]!, trim, LINE_RGB, style.alpha ?? 0.14, style.width ?? 0.7, style.dash, 1);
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

// ---------------------------------------------------------------------------------------------------
// The far sky: the field of background stars.

/**
 * How much smaller stars are drawn when they sit closer than about 26 px apart on screen (a small
 * phone, say), so the sky stays a field of points instead of a blur. 1 means full size;
 * it never goes below 0.55. `k` is the view's scale, screen pixels per layout unit.
 */
export function crowding(scene: { stars: readonly unknown[]; bounds: { x0: number; y0: number; x1: number; y1: number } }, k: number): number {
  const n = Math.max(1, scene.stars.length);
  const b = scene.bounds;
  const spacing = Math.sqrt(Math.max(1, (b.x1 - b.x0) * (b.y1 - b.y0)) / n) * k;
  return Math.max(0.55, Math.min(1, spacing / 26));
}

/**
 * How field stars are spread in brightness. Real star counts grow about threefold for each magnitude
 * fainter, that is for each step of 2.5 times less light, and a little faster among the faintest. So the
 * number of stars brighter than a peak brightness `F` (1 is white) is `bright * F^-beta` per million
 * square CSS pixels, steepening to `betaFaint` below the knee. Most stars are barely there, a few dozen
 * in a view are clearly seen, and a handful are bright.
 */
export const FIELD_LAW = { bright: 4.2, beta: 1.25, knee: 0.06, betaFaint: 1.6, floor: 0.008, max: 2.6 } as const;

/** Field stars brighter than `flux`, per million square CSS pixels. */
export function fieldBrighterThan(flux: number): number {
  const { bright, beta, knee, betaFaint } = FIELD_LAW;
  if (flux >= knee) return bright * Math.pow(flux, -beta);
  return bright * Math.pow(knee, -beta) * Math.pow(flux / knee, -betaFaint);
}

/** The peak brightness of the star at rank `u` in a field, from 0 (the brightest) to 1 (the faintest). */
export function fieldFlux(u: number): number {
  const { bright, beta, knee, betaFaint, floor, max } = FIELD_LAW;
  const n = Math.max(1e-9, u) * fieldBrighterThan(floor);
  const atKnee = fieldBrighterThan(knee);
  const f = n <= atKnee ? Math.pow(n / bright, -1 / beta) : knee * Math.pow(n / atKnee, -1 / betaFaint);
  return Math.min(max, f);
}

// A little more colour than kelvinToRgb's, so faint stars are not all grey.
const FIELD_SATURATION = 1.35;
// Star colours as the eye sees them at night: mostly blue white and white, some faintly warm, a few
// orange. Weights are shares of the field.
const FIELD_COLOURS: [Rgb, number][] = [
  [kelvinToRgb(15000, FIELD_SATURATION), 0.2],
  [kelvinToRgb(10000, FIELD_SATURATION), 0.28],
  [kelvinToRgb(7500, FIELD_SATURATION), 0.24],
  [kelvinToRgb(6000, FIELD_SATURATION), 0.14],
  [kelvinToRgb(4800, FIELD_SATURATION), 0.1],
  [kelvinToRgb(3800, FIELD_SATURATION), 0.04],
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

/** Smooth noise from -1 to 1 on a unit lattice, the same for the same seed. */
function valueNoise(seed: number, x: number, y: number): number {
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  const fx = x - ix;
  const fy = y - iy;
  const at = (gx: number, gy: number) => (hashString(`${gx},${gy}`, seed) / 4294967296) * 2 - 1;
  const ux = fx * fx * (3 - 2 * fx);
  const uy = fy * fy * (3 - 2 * fy);
  const a = at(ix, iy) + (at(ix + 1, iy) - at(ix, iy)) * ux;
  const b = at(ix, iy + 1) + (at(ix + 1, iy + 1) - at(ix, iy + 1)) * ux;
  return a + (b - a) * uy;
}

/**
 * How crowded the sky is at a point, about 0.5 to 1.5: star counts vary across a real sky in broad,
 * soft patches, so some stretches are richer and some nearly empty.
 */
export function fieldDensity(seed: number, x: number, y: number): number {
  return 1 + 0.4 * valueNoise(seed * 3 + 1, x / 720, y / 720) + 0.18 * valueNoise(seed * 3 + 2, x / 240, y / 240);
}

const CELL = 256;
const DENSITY_MAX = 1.58;

/**
 * Background stars for a field of w by h CSS pixels centred on the view. Brightness follows FIELD_LAW,
 * crowding follows fieldDensity, and about one star in nine sits in a loose clump. Stars are made cell
 * by cell from the seed and their place relative to the centre, so the same seed gives the same sky at
 * any size: a bigger window shows more of it, and nothing already in view moves.
 */
export function buildField(seed: number, w: number, h: number, density = 1): { data: Float32Array; count: number } {
  const out: number[] = [];
  const perCell = (fieldBrighterThan(FIELD_LAW.floor) * CELL * CELL * density) / 1e6;
  const faintFrom = fieldBrighterThan(0.06) / fieldBrighterThan(FIELD_LAW.floor);
  const hx = w / 2;
  const hy = h / 2;
  const add = (r: () => number, x: number, y: number, u: number) => {
    // Every draw happens whether or not the star is kept, so a star's look never depends on the size.
    const flux = fieldFlux(u);
    const tw = r();
    const twAmount = 0.12 + r() * 0.18;
    const phase = r();
    const depth = 0.3 + r() * 0.7;
    const c = pick(r);
    if (x < -hx || x > hx || y < -hy || y > hy) return;
    out.push((x + hx) / w, (y + hy) / h, flux, flux > 0.05 && tw < 0.06 ? twAmount : 0, phase, depth, c[0] / 255, c[1] / 255, c[2] / 255);
  };
  const cx0 = Math.floor(-hx / CELL) - 1;
  const cx1 = Math.floor(hx / CELL) + 1;
  const cy0 = Math.floor(-hy / CELL) - 1;
  const cy1 = Math.floor(hy / CELL) + 1;
  for (let cy = cy0; cy <= cy1; cy++) {
    for (let cx = cx0; cx <= cx1; cx++) {
      const r = rng(hashString(`${cx},${cy}`, seed * 2654435761));
      const x0 = cx * CELL;
      const y0 = cy * CELL;
      // The even scatter, thinned where the sky is poorer.
      const tries = Math.round(perCell * 0.88 * DENSITY_MAX);
      for (let i = 0; i < tries; i++) {
        const x = x0 + r() * CELL;
        const y = y0 + r() * CELL;
        const keep = r() * DENSITY_MAX < fieldDensity(seed, x, y);
        const u = r();
        if (keep) add(r, x, y, u);
      }
      // Loose clumps of faint stars.
      const t = r();
      const clumps = t < 0.45 ? 0 : t < 0.85 ? 1 : 2;
      for (let c = 0; c < clumps; c++) {
        const kx = x0 + r() * CELL;
        const ky = y0 + r() * CELL;
        const spread = 10 + r() * 34;
        const members = Math.round((14 + r() * 46) * density * fieldDensity(seed, kx, ky));
        for (let m = 0; m < members; m++) {
          const x = kx + gauss(r) * spread;
          const y = ky + gauss(r) * spread;
          add(r, x, y, faintFrom + r() * (1 - faintFrom));
        }
      }
    }
  }
  return { data: new Float32Array(out), count: out.length / FIELD_FLOATS };
}

export { css };
