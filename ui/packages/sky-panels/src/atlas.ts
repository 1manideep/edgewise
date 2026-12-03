// Star-atlas geometry, pure and tested on its own: where a card goes beside a star, and where each
// region's name sits along its border. No drawing and no DOM, so the same rules serve a canvas, an SVG
// or a test.

/** A screen transform: a world point (x, y) is drawn at (x·k + tx, y·k + ty), in CSS pixels. */
export interface SkyView {
  k: number;
  tx: number;
  ty: number;
}

export interface Size {
  w: number;
  h: number;
}

/** Room kept clear along each edge of the view: your own bars and buttons over the sky. */
export interface Clear {
  top?: number;
  right?: number;
  bottom?: number;
  left?: number;
}

/** A border: x, y pairs in world units, one closed or open line. */
export type Line = ArrayLike<number>;

export interface CardSpot {
  left: number;
  top: number;
  /** Which side of the star the card ended on. */
  side: "right" | "left" | "below" | "above";
}

export interface CardOptions {
  /** Space between the star and the card. */
  gap?: number;
  /** How far the card's top sits above the star when it is beside it. */
  lift?: number;
  /** The least distance from every edge of the view. */
  margin?: number;
  clear?: Clear;
}

const edges = (box: Size, margin: number, clear: Clear = {}) => ({
  x0: (clear.left ?? 0) + margin,
  y0: (clear.top ?? 0) + margin,
  x1: box.w - (clear.right ?? 0) - margin,
  y1: box.h - (clear.bottom ?? 0) - margin,
});

/**
 * Where a card of `card` size goes beside the star at `at`: to its right; else to its left; else
 * centred below it (or above, when below has no room). Always inside the view, clear of `clear`.
 */
export function cardSpot(at: { x: number; y: number }, card: Size, box: Size, o: CardOptions = {}): CardSpot {
  const gap = o.gap ?? 20,
    lift = o.lift ?? 14,
    m = o.margin ?? 6;
  const e = edges(box, m, o.clear);
  const clampY = (y: number) => Math.max(e.y0, Math.min(e.y1 - card.h, y));
  const clampX = (x: number) => Math.max(e.x0, Math.min(e.x1 - card.w, x));
  if (at.x + gap + card.w <= e.x1) return { left: at.x + gap, top: clampY(at.y - lift), side: "right" };
  if (at.x - gap - card.w >= e.x0) return { left: at.x - gap - card.w, top: clampY(at.y - lift), side: "left" };
  const left = clampX(at.x - card.w / 2);
  if (at.y + gap + card.h <= e.y1) return { left, top: Math.max(e.y0, at.y + gap), side: "below" };
  return { left, top: clampY(at.y - gap - card.h), side: "above" };
}

/** A region's name as an atlas letters it: spaced capitals. */
export function atlasName(name: string): string {
  return [...name.toUpperCase()].join(" ");
}

export interface NameItem {
  id: string;
  /** The text as drawn, already lettered (see `atlasName`). */
  text: string;
  lines: readonly Line[];
}

export interface NameSpot {
  id: string;
  x: number;
  /** The text's baseline. */
  y: number;
  /** The box the text takes: x0, y0, x1, y1. */
  box: [number, number, number, number];
}

export interface NameOptions {
  /** How wide a text is drawn, in CSS pixels (a canvas's measureText, or a fixed estimate in tests). */
  measure: (text: string) => number;
  /** The text's height above its baseline and depth below it. */
  ascent?: number;
  descent?: number;
  /** Distance above a border's top point, and below its bottom point. */
  above?: number;
  below?: number;
  /** Padding round each name's box when testing for overlap. */
  pad?: number;
  /** How many of each region's longest pieces of border are tried. */
  pieces?: number;
  clear?: Clear;
}

function length(l: Line): number {
  let len = 0;
  for (let j = 2; j < l.length; j += 2) len += Math.hypot(l[j]! - l[j - 2]!, l[j + 1]! - l[j - 1]!);
  return len;
}

/**
 * Where each region's name goes: above the top of one of its longest border pieces, or else below its
 * bottom, inside the view, clear of `clear` and of every name placed before it. A region with no clear
 * spot gets no name: its border speaks for itself rather than lie over another name.
 */
export function nameSpots(items: readonly NameItem[], view: SkyView, box: Size, o: NameOptions): NameSpot[] {
  const ascent = o.ascent ?? 13,
    descent = o.descent ?? 3,
    above = o.above ?? 8,
    below = o.below ?? 18,
    pad = o.pad ?? 6;
  const e = edges(box, 0, o.clear);
  const taken: [number, number, number, number][] = [];
  const out: NameSpot[] = [];
  for (const it of items) {
    const hw = o.measure(it.text) / 2 + pad;
    const pieces = [...it.lines]
      .map((l) => [length(l), l] as const)
      .sort((a, b) => b[0] - a[0])
      .slice(0, o.pieces ?? 8);
    let spot: NameSpot | null = null;
    for (const [, l] of pieces) {
      let top = 0,
        bot = 0;
      for (let j = 0; j < l.length; j += 2) {
        if (l[j + 1]! < l[top + 1]!) top = j;
        if (l[j + 1]! > l[bot + 1]!) bot = j;
      }
      for (const [j, dy] of [
        [top, -above],
        [bot, below],
      ] as const) {
        const x = Math.max(e.x0 + hw, Math.min(e.x1 - hw, l[j]! * view.k + view.tx));
        const y = l[j + 1]! * view.k + view.ty + dy;
        if (y - ascent < e.y0 || y + descent > e.y1) continue;
        const r: [number, number, number, number] = [x - hw, y - ascent, x + hw, y + descent];
        if (taken.some((q) => r[0] < q[2] && q[0] < r[2] && r[1] < q[3] && q[1] < r[3])) continue;
        spot = { id: it.id, x, y, box: r };
        break;
      }
      if (spot) break;
    }
    if (!spot) continue;
    taken.push(spot.box);
    out.push(spot);
  }
  return out;
}
