// Regions on the sky, drawn without any glow: a region's stars take on its hue, a little, and a thin
// dashed line can be drawn round it the way a printed star atlas draws the borders of constellations.
//
// The border is the edge of the region's own territory: every point of the sky nearer to one of the
// region's stars than to any other star, and no further than `reach` from one of its stars. So a star of
// the region is always inside its border and every other star is always outside, however the stars are
// mixed. It is found on a grid, as the zero line of
//
//   f(p) = min(dOther(p) - dOwn(p), reach - dOwn(p))
//
// traced with marching squares and simplified. All pure: no canvas, no DOM.

import type { Rgb } from "./types.ts";

/** A closed or open line of points in layout units: x0, y0, x1, y1, ... */
export type Outline = Float32Array;

export interface OutlineOptions {
  /** How far the border may stand from a region's star, in layout units. Defaults from the spacing of the stars. */
  reach?: number;
  /** Grid cell in layout units. Defaults to a fifth of `reach`. */
  cell?: number;
  /** How far a simplified line may stray from the traced one, in layout units. Defaults to a third of a cell. */
  tolerance?: number;
  /** Drop pieces of border shorter than this, in layout units. Defaults to 0: keep every piece. */
  minLength?: number;
}

/** The median distance from a star to its nearest neighbour, from a sample: the sky's own spacing. */
export function typicalSpacing(xy: ArrayLike<number>, count: number, sample = 400): number {
  if (count < 2) return 1;
  const step = Math.max(1, Math.floor(count / sample));
  const cell = Math.max(1e-6, spanOf(xy, count) / Math.sqrt(count));
  const grid = bucket(xy, count, cell, () => true);
  const out: number[] = [];
  for (let i = 0; i < count; i += step) {
    const x = xy[i * 2]!;
    const y = xy[i * 2 + 1]!;
    let best = Infinity;
    for (let ring = 1; ring <= 4 && best === Infinity; ring++) {
      best = nearest(grid, x, y, cell, ring, i);
    }
    if (best < Infinity) out.push(best);
  }
  out.sort((a, b) => a - b);
  return out.length ? out[Math.floor(out.length / 2)]! : 1;
}

function spanOf(xy: ArrayLike<number>, count: number): number {
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (let i = 0; i < count; i++) {
    x0 = Math.min(x0, xy[i * 2]!);
    x1 = Math.max(x1, xy[i * 2]!);
    y0 = Math.min(y0, xy[i * 2 + 1]!);
    y1 = Math.max(y1, xy[i * 2 + 1]!);
  }
  return Math.max(x1 - x0, y1 - y0, 1e-6);
}

interface Buckets {
  cell: number;
  map: Map<number, number[]>;
  xy: ArrayLike<number>;
}

const keyOf = (cx: number, cy: number) => (cx + 32768) * 65536 + (cy + 32768);

function bucket(xy: ArrayLike<number>, count: number, cell: number, keep: (i: number) => boolean): Buckets {
  const map = new Map<number, number[]>();
  for (let i = 0; i < count; i++) {
    if (!keep(i)) continue;
    const k = keyOf(Math.floor(xy[i * 2]! / cell), Math.floor(xy[i * 2 + 1]! / cell));
    let list = map.get(k);
    if (!list) map.set(k, (list = []));
    list.push(i);
  }
  return { cell, map, xy };
}

/** Distance to the nearest star in the buckets within `ring` cells of (x, y), skipping `skip`; Infinity if none. */
function nearest(b: Buckets, x: number, y: number, _cell: number, ring: number, skip = -1): number {
  const cx = Math.floor(x / b.cell);
  const cy = Math.floor(y / b.cell);
  let best = Infinity;
  for (let dy = -ring; dy <= ring; dy++) {
    for (let dx = -ring; dx <= ring; dx++) {
      const list = b.map.get(keyOf(cx + dx, cy + dy));
      if (!list) continue;
      for (const j of list) {
        if (j === skip) continue;
        const d = Math.hypot(b.xy[j * 2]! - x, b.xy[j * 2 + 1]! - y);
        if (d < best) best = d;
      }
    }
  }
  return best;
}

/**
 * The border round the stars for which `inside(i)` is true, as lines in layout units. Every star of the
 * region lies inside the border and every other star outside it; stars further apart than about twice
 * `reach` get borders of their own.
 */
export function regionOutline(
  xy: ArrayLike<number>,
  count: number,
  inside: (i: number) => boolean,
  options: OutlineOptions = {},
): Outline[] {
  let any = false;
  for (let i = 0; i < count && !any; i++) any = inside(i);
  if (!any) return [];
  const reach = options.reach ?? typicalSpacing(xy, count) * 2.4;
  const cell = options.cell ?? reach / 5;
  const tolerance = options.tolerance ?? cell / 3;

  // The grid covers the region's stars and a reach around them.
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (let i = 0; i < count; i++) {
    if (!inside(i)) continue;
    x0 = Math.min(x0, xy[i * 2]!);
    x1 = Math.max(x1, xy[i * 2]!);
    y0 = Math.min(y0, xy[i * 2 + 1]!);
    y1 = Math.max(y1, xy[i * 2 + 1]!);
  }
  x0 -= reach + cell * 2;
  y0 -= reach + cell * 2;
  x1 += reach + cell * 2;
  y1 += reach + cell * 2;
  const nx = Math.ceil((x1 - x0) / cell) + 1;
  const ny = Math.ceil((y1 - y0) / cell) + 1;

  // Each star marks the grid points within the reach of it with its distance, keeping the nearest: one
  // field for the region's stars, one for the rest. Past the reach a distance no longer changes f.
  const own = bucket(xy, count, reach, inside);
  const other = bucket(xy, count, reach, (i) => !inside(i));
  const dOwn = new Float32Array(nx * ny).fill(reach * 2);
  const dOther = new Float32Array(nx * ny).fill(reach * 2);
  const span = Math.ceil(reach / cell) + 1;
  for (let i = 0; i < count; i++) {
    const x = xy[i * 2]!;
    const y = xy[i * 2 + 1]!;
    const cx = Math.round((x - x0) / cell);
    const cy = Math.round((y - y0) / cell);
    if (cx < -span || cy < -span || cx > nx + span || cy > ny + span) continue;
    const field = inside(i) ? dOwn : dOther;
    for (let gy = Math.max(0, cy - span); gy <= Math.min(ny - 1, cy + span); gy++) {
      const py = y0 + gy * cell - y;
      for (let gx = Math.max(0, cx - span); gx <= Math.min(nx - 1, cx + span); gx++) {
        const d = Math.hypot(x0 + gx * cell - x, py);
        const at = gy * nx + gx;
        if (d < field[at]!) field[at] = d;
      }
    }
  }
  const f = new Float32Array(nx * ny);
  for (let at = 0; at < f.length; at++) f[at] = Math.min(dOther[at]! - dOwn[at]!, reach - dOwn[at]!);
  const lines = contour(f, nx, ny).map((line) => {
    const pts = new Float32Array(line.length);
    for (let i = 0; i < line.length; i += 2) {
      pts[i] = x0 + line[i]! * cell;
      pts[i + 1] = y0 + line[i + 1]! * cell;
    }
    return simplify(pts, tolerance);
  });
  const minLength = options.minLength ?? 0;
  const kept = minLength > 0 ? lines.filter((l) => lengthOf(l) >= minLength) : lines;
  // Two stars of different sides closer than a grid cell can fall on the wrong side of the traced line.
  // Each such star gets a small ring of its own, no wider than half the gap to its neighbour, so the
  // border stays exact.
  const rings: Outline[] = [];
  for (let i = 0; i < count; i++) {
    const x = xy[i * 2]!;
    const y = xy[i * 2 + 1]!;
    if (x < x0 || x > x1 || y < y0 || y > y1) continue;
    const want = inside(i);
    if (insideOutlines(kept, x, y) === want) continue;
    const gap = nearest(want ? other : own, x, y, reach, 1);
    rings.push(ring(x, y, Math.min(cell / 2, (Number.isFinite(gap) ? gap : cell) * 0.45)));
  }
  return rings.length ? [...kept, ...rings] : kept;
}

function ring(x: number, y: number, r: number): Outline {
  const out = new Float32Array(9 * 2);
  for (let k = 0; k <= 8; k++) {
    const a = ((k % 8) / 8) * Math.PI * 2;
    out[k * 2] = x + Math.cos(a) * r;
    out[k * 2 + 1] = y + Math.sin(a) * r;
  }
  return out;
}

export function lengthOf(line: Outline): number {
  let s = 0;
  for (let i = 2; i < line.length; i += 2) s += Math.hypot(line[i]! - line[i - 2]!, line[i + 1]! - line[i - 1]!);
  return s;
}

/**
 * The zero line of a grid of values, by marching squares with linear interpolation, joined into lines
 * in grid units. A line that closes ends on its first point again.
 */
export function contour(f: ArrayLike<number>, nx: number, ny: number): number[][] {
  // Each crossing is a point on a grid edge, keyed by that edge; each cell joins two (or four) of them.
  const pointOf = new Map<number, [number, number]>();
  const next = new Map<number, number[]>();
  const edgeKey = (gx: number, gy: number, vertical: boolean) => ((gy * nx + gx) << 1) | (vertical ? 1 : 0);
  const v = (gx: number, gy: number) => f[gy * nx + gx]!;
  // A value of exactly zero counts as outside, so the line never runs through a grid point twice.
  const isIn = (gx: number, gy: number) => v(gx, gy) > 0;
  const cross = (ax: number, ay: number, bx: number, by: number, key: number) => {
    if (!pointOf.has(key)) {
      const fa = v(ax, ay);
      const fb = v(bx, by);
      const t = fa === fb ? 0.5 : Math.max(0, Math.min(1, fa / (fa - fb)));
      pointOf.set(key, [ax + (bx - ax) * t, ay + (by - ay) * t]);
    }
    return key;
  };
  const join = (a: number, b: number) => {
    let la = next.get(a);
    if (!la) next.set(a, (la = []));
    la.push(b);
    let lb = next.get(b);
    if (!lb) next.set(b, (lb = []));
    lb.push(a);
  };
  for (let gy = 0; gy < ny - 1; gy++) {
    for (let gx = 0; gx < nx - 1; gx++) {
      const a = isIn(gx, gy); // top left
      const b = isIn(gx + 1, gy); // top right
      const c = isIn(gx + 1, gy + 1); // bottom right
      const d = isIn(gx, gy + 1); // bottom left
      const code = (a ? 8 : 0) | (b ? 4 : 0) | (c ? 2 : 0) | (d ? 1 : 0);
      if (code === 0 || code === 15) continue;
      const top = () => cross(gx, gy, gx + 1, gy, edgeKey(gx, gy, false));
      const right = () => cross(gx + 1, gy, gx + 1, gy + 1, edgeKey(gx + 1, gy, true));
      const bottom = () => cross(gx, gy + 1, gx + 1, gy + 1, edgeKey(gx, gy + 1, false));
      const left = () => cross(gx, gy, gx, gy + 1, edgeKey(gx, gy, true));
      switch (code) {
        case 1:
        case 14:
          join(left(), bottom());
          break;
        case 2:
        case 13:
          join(bottom(), right());
          break;
        case 3:
        case 12:
          join(left(), right());
          break;
        case 4:
        case 11:
          join(top(), right());
          break;
        case 6:
        case 9:
          join(top(), bottom());
          break;
        case 7:
        case 8:
          join(left(), top());
          break;
        case 5:
        case 10: {
          // A saddle: the middle decides which corners connect.
          const mid = (v(gx, gy) + v(gx + 1, gy) + v(gx + 1, gy + 1) + v(gx, gy + 1)) / 4 > 0;
          if ((code === 5) === mid) {
            join(left(), top());
            join(bottom(), right());
          } else {
            join(left(), bottom());
            join(top(), right());
          }
          break;
        }
      }
    }
  }
  // Walk the joins into lines.
  const used = new Set<string>();
  const pairKey = (a: number, b: number) => (a < b ? `${a}:${b}` : `${b}:${a}`);
  const lines: number[][] = [];
  const walkFrom = (start: number) => {
    const out: number[] = [];
    let prev = -1;
    let here = start;
    for (;;) {
      const p = pointOf.get(here)!;
      out.push(p[0], p[1]);
      const ways = next.get(here) ?? [];
      const go = ways.find((w) => w !== prev && !used.has(pairKey(here, w))) ?? ways.find((w) => !used.has(pairKey(here, w)));
      if (go === undefined) break;
      used.add(pairKey(here, go));
      prev = here;
      here = go;
      if (here === start) {
        const s = pointOf.get(start)!;
        out.push(s[0], s[1]);
        break;
      }
    }
    return out;
  };
  // Open lines first (they start at an end), then the loops.
  for (const [k, ways] of next) if (ways.length === 1 && ways.some((w) => !used.has(pairKey(k, w)))) lines.push(walkFrom(k));
  for (const [k, ways] of next) if (ways.some((w) => !used.has(pairKey(k, w)))) lines.push(walkFrom(k));
  return lines.filter((l) => l.length >= 4);
}

/** Ramer, Douglas and Peucker: drop points that stray less than `tolerance` from the line through their neighbours. */
export function simplify(pts: Float32Array, tolerance: number): Float32Array {
  const n = pts.length / 2;
  if (n <= 3 || tolerance <= 0) return pts;
  const keep = new Uint8Array(n);
  keep[0] = 1;
  keep[n - 1] = 1;
  const stack: [number, number][] = [[0, n - 1]];
  while (stack.length) {
    const [a, b] = stack.pop()!;
    const ax = pts[a * 2]!;
    const ay = pts[a * 2 + 1]!;
    const bx = pts[b * 2]!;
    const by = pts[b * 2 + 1]!;
    const dx = bx - ax;
    const dy = by - ay;
    const len = Math.hypot(dx, dy);
    let far = -1;
    let farD = tolerance;
    for (let i = a + 1; i < b; i++) {
      const px = pts[i * 2]!;
      const py = pts[i * 2 + 1]!;
      // A closed line starts and ends on the same point, so measure from that point instead.
      const d = len < 1e-9 ? Math.hypot(px - ax, py - ay) : Math.abs(dy * px - dx * py + bx * ay - by * ax) / len;
      if (d > farD) {
        farD = d;
        far = i;
      }
    }
    if (far >= 0) {
      keep[far] = 1;
      stack.push([a, far], [far, b]);
    }
  }
  let m = 0;
  for (let i = 0; i < n; i++) m += keep[i]!;
  const out = new Float32Array(m * 2);
  let j = 0;
  for (let i = 0; i < n; i++) {
    if (!keep[i]) continue;
    out[j++] = pts[i * 2]!;
    out[j++] = pts[i * 2 + 1]!;
  }
  return out;
}

/** True when (x, y) lies inside the closed lines, by the even-odd rule. */
export function insideOutlines(lines: readonly Outline[], x: number, y: number): boolean {
  let inside = false;
  for (const l of lines) {
    const n = l.length / 2;
    for (let i = 0, j = n - 1; i < n; j = i++) {
      const xi = l[i * 2]!;
      const yi = l[i * 2 + 1]!;
      const xj = l[j * 2]!;
      const yj = l[j * 2 + 1]!;
      if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
  }
  return inside;
}

/**
 * A star's colour with its regions' hues mixed in. `amount` 0 leaves the star as it is; 1 is the hue
 * alone. The star's own lightness is kept, so a tinted star is no brighter or dimmer than before; a star
 * in several regions takes the mean of their hues.
 */
export function tint(star: Rgb, hues: readonly Rgb[], amount: number): Rgb {
  if (!hues.length || amount <= 0) return star;
  let r = 0;
  let g = 0;
  let b = 0;
  for (const h of hues) {
    r += h[0];
    g += h[1];
    b += h[2];
  }
  const hue: Rgb = [r / hues.length, g / hues.length, b / hues.length];
  const luma = (c: readonly number[]) => 0.2126 * c[0]! + 0.7152 * c[1]! + 0.0722 * c[2]!;
  const grey = luma(star);
  const scale = luma(hue) > 0 ? grey / luma(hue) : 1;
  const t = Math.max(0, Math.min(1, amount));
  const mixed = [0, 1, 2].map((k) => star[k]! * (1 - t) + hue[k]! * scale * t);
  // A bright star cannot take a strong hue at full lightness: pull the colour toward grey until every
  // channel fits, which keeps the lightness and the direction of the hue.
  let fit = 1;
  for (const v of mixed) if (v > 255 && v > grey) fit = Math.min(fit, (255 - grey) / (v - grey));
  return [grey + (mixed[0]! - grey) * fit, grey + (mixed[1]! - grey) * fit, grey + (mixed[2]! - grey) * fit];
}
