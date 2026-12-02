// Lettering, drawn on a 2D canvas over the sky the way a star chart letters it: hubs named like
// constellations in spaced italic capitals, the brighter stars given small designations, line names
// along a walk, chart symbols around stars when zoomed in, and a finder's reticle on the selected star.
// Text is placed greedily so nothing overlaps, brightest first.

import { css } from "./color.ts";
import type { Scene } from "./scene.ts";
import type { Rgb, StarSymbol } from "./types.ts";

export interface LetterFrame {
  ctx: CanvasRenderingContext2D;
  scene: Scene;
  w: number;
  h: number;
  dpr: number;
  tx: number;
  ty: number;
  k: number;
  /** Zoom relative to the whole sky fitted in view: 1 when fitted, 2 when twice as close. */
  zoom: number;
  /** Fade for all lettering, 0 to 1. */
  alpha: number;
  display: string;
  mono: string;
  selected: number;
  hovered: number;
  /** Stars that must be lettered (on a walk, flashing), with how strongly, 0 to 1. */
  must: Map<number, number>;
  /** Walk lines whose names are shown, with the opacity of each. */
  lineNames: { link: number; alpha: number }[];
  /** The line names' colour and alpha; leave out for the sky's own. */
  lineInk?: readonly [Rgb, number];
  /** How strongly the rest is lettered, 0 to 1 (lower while a walk is shown). */
  rest: number;
  /** Stars to leave out of the lettering, e.g. ones not yet revealed. */
  hidden: (i: number) => boolean;
  insets: { top: number; right: number; bottom: number; left: number };
}

const INK: Rgb = [206, 216, 238];
const widthCache = new Map<string, number>();

function charWidth(ctx: CanvasRenderingContext2D, font: string, ch: string): number {
  const key = `${font}|${ch}`;
  let w = widthCache.get(key);
  if (w === undefined) {
    w = ctx.measureText(ch).width;
    widthCache.set(key, w);
  }
  return w;
}

/** Draw text with letter spacing (canvas letterSpacing is not everywhere yet). Returns its width. */
function spaced(ctx: CanvasRenderingContext2D, font: string, text: string, x: number, y: number, spacing: number, draw = true): number {
  let width = 0;
  for (const ch of text) width += charWidth(ctx, font, ch) + spacing;
  width -= spacing;
  if (!draw) return width;
  let cx = x - width / 2;
  for (const ch of text) {
    ctx.fillText(ch, cx, y);
    cx += charWidth(ctx, font, ch) + spacing;
  }
  return width;
}

class Occupancy {
  private boxes: [number, number, number, number][] = [];
  hits(x0: number, y0: number, x1: number, y1: number): boolean {
    for (const b of this.boxes) if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) return true;
    return false;
  }
  add(x0: number, y0: number, x1: number, y1: number) {
    this.boxes.push([x0, y0, x1, y1]);
  }
}

function symbolPath(ctx: CanvasRenderingContext2D, shape: StarSymbol, x: number, y: number, r: number) {
  switch (shape) {
    case "circle":
    case "ring":
      ctx.moveTo(x + r, y);
      ctx.arc(x, y, r, 0, Math.PI * 2);
      break;
    case "square":
      ctx.rect(x - r * 0.85, y - r * 0.85, r * 1.7, r * 1.7);
      break;
    case "diamond":
      ctx.moveTo(x, y - r * 1.2);
      ctx.lineTo(x + r, y);
      ctx.lineTo(x, y + r * 1.2);
      ctx.lineTo(x - r, y);
      ctx.closePath();
      break;
    case "triangle":
      ctx.moveTo(x, y - r * 1.1);
      ctx.lineTo(x + r, y + r * 0.7);
      ctx.lineTo(x - r, y + r * 0.7);
      ctx.closePath();
      break;
    case "hexagon":
      for (let i = 0; i < 6; i++) {
        const a = (Math.PI / 3) * i + Math.PI / 6;
        if (i === 0) ctx.moveTo(x + r * Math.cos(a), y + r * Math.sin(a));
        else ctx.lineTo(x + r * Math.cos(a), y + r * Math.sin(a));
      }
      ctx.closePath();
      break;
    case "none":
      break;
  }
}

export function drawLettering(f: LetterFrame): void {
  const { ctx, scene, w, h, dpr, tx, ty, k, zoom } = f;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (f.alpha <= 0.001 || !scene.stars.length) return;
  const sx = (i: number) => scene.xy[i * 2]! * k + tx;
  const sy = (i: number) => scene.xy[i * 2 + 1]! * k + ty;
  const onScreen = (x: number, y: number, pad: number) => x > -pad && y > -pad && x < w + pad && y < h + pad;
  const occ = new Occupancy();
  // Keep the edges of the view, where controls sit, clear of lettering.
  const ins = f.insets;
  const inside = (x0: number, y0: number, x1: number, y1: number) =>
    x0 > ins.left + 6 && x1 < w - ins.right - 6 && y0 > ins.top + 4 && y1 < h - ins.bottom - 4;
  const free = (x0: number, y0: number, x1: number, y1: number) => inside(x0, y0, x1, y1) && !occ.hits(x0, y0, x1, y1);
  const names = new Occupancy();
  const sizeK = Math.pow(Math.min(3, Math.max(0.6, zoom)), 0.4);
  ctx.textBaseline = "middle";
  ctx.shadowColor = "rgba(5, 6, 11, 0.95)";

  // Stars take up room first, so letters sit beside them, not on them.
  for (let i = 0; i < scene.stars.length; i++) {
    if (scene.mag[i]! < 0.45 || f.hidden(i)) continue;
    const x = sx(i);
    const y = sy(i);
    if (!onScreen(x, y, 20)) continue;
    const r = 2 + scene.mag[i]! * 2.5 * sizeK;
    occ.add(x - r, y - r, x + r, y + r);
  }

  // 1. The finder's reticle on the selected star.
  if (f.selected >= 0 && !f.hidden(f.selected)) {
    const x = sx(f.selected);
    const y = sy(f.selected);
    const r = 9 + scene.mag[f.selected]! * 4 * sizeK;
    ctx.save();
    ctx.globalAlpha = f.alpha;
    ctx.strokeStyle = "rgba(226, 234, 252, 0.6)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    for (const [ddx, ddy] of [
      [0, -1],
      [1, 0],
      [0, 1],
      [-1, 0],
    ] as const) {
      ctx.moveTo(x + ddx * (r + 3), y + ddy * (r + 3));
      ctx.lineTo(x + ddx * (r + 9), y + ddy * (r + 9));
    }
    ctx.stroke();
    ctx.restore();
    occ.add(x - r - 9, y - r - 9, x + r + 9, y + r + 9);
  }

  // 2. Chart symbols when zoomed in, so colour is never the only way to tell kinds apart.
  if (zoom >= 2.2) {
    const a = Math.min(1, (zoom - 2.2) / 0.8) * 0.34 * f.alpha;
    ctx.save();
    ctx.lineWidth = 0.8;
    let drawn = 0;
    for (let i = 0; i < scene.stars.length && drawn < 900; i++) {
      const kind = scene.kinds[i]!;
      if (kind.symbol === "none" || f.hidden(i)) continue;
      const x = sx(i);
      const y = sy(i);
      if (!onScreen(x, y, 12)) continue;
      ctx.strokeStyle = css(kind.rgb, a);
      ctx.beginPath();
      symbolPath(ctx, kind.symbol, x, y, 4.5 + scene.mag[i]! * 3 * sizeK);
      ctx.stroke();
      drawn += 1;
    }
    ctx.restore();
  }

  // 3. Constellation names, in spaced italic capitals under their hub.
  const conSize = Math.round(Math.max(11, Math.min(15, 12 * Math.pow(zoom, 0.18))));
  const conFont = `italic 400 ${conSize}px ${f.display}`;
  ctx.font = conFont;
  ctx.textAlign = "left";
  const cons: number[] = [];
  for (let i = 0; i < scene.stars.length; i++) if (scene.kinds[i]!.lettering === "constellation" && !f.hidden(i)) cons.push(i);
  cons.sort((a, b) => scene.mag[b]! - scene.mag[a]!);
  for (const i of cons) {
    const name = (scene.stars[i]!.name ?? scene.stars[i]!.id).toUpperCase();
    const x = sx(i);
    const y = sy(i) + 17 + scene.mag[i]! * 5 * sizeK;
    if (!onScreen(x, y, 200)) continue;
    const spacing = conSize * 0.2;
    const width = spaced(ctx, conFont, name, x, y, spacing, false);
    const box: [number, number, number, number] = [x - width / 2 - 4, y - conSize * 0.6, x + width / 2 + 4, y + conSize * 0.6];
    const strong = i === f.hovered || i === f.selected || f.must.has(i);
    // A constellation's name may run over its own stars, as on a printed chart; it only gives way to
    // another name and to the edges of the view.
    if (!strong && (!inside(...box) || names.hits(...box))) continue;
    names.add(...box);
    occ.add(...box);
    ctx.globalAlpha = f.alpha * (strong ? 0.9 : 0.46 * f.rest + 0.12);
    ctx.fillStyle = css(INK, 1);
    // A tight dark edge, so a name stays legible where it crosses a star or a line.
    ctx.shadowBlur = 6;
    spaced(ctx, conFont, name, x, y, spacing);
  }

  // 4. Designations: the stars that must be named, then the brightest that fit, more as you zoom in.
  const desSize = 9;
  const desFont = `500 ${desSize}px ${f.mono}`;
  ctx.font = desFont;
  ctx.textAlign = "left";
  ctx.shadowBlur = 5;
  const budget = Math.round(Math.max(6, Math.min(110, ((w * h) / 42000) * Math.pow(zoom, 1.25))));
  const order: number[] = [];
  for (const i of f.must.keys()) order.push(i);
  if (f.hovered >= 0) order.unshift(f.hovered);
  if (f.selected >= 0) order.unshift(f.selected);
  const rest: number[] = [];
  for (let i = 0; i < scene.stars.length; i++) {
    if (scene.kinds[i]!.lettering !== "designation" || f.must.has(i) || f.hidden(i)) continue;
    rest.push(i);
  }
  rest.sort((a, b) => scene.mag[b]! - scene.mag[a]!);
  const seen = new Set<number>();
  let shown = 0;
  for (const i of [...order, ...rest]) {
    if (seen.has(i)) continue;
    seen.add(i);
    const forced = i === f.hovered || i === f.selected || f.must.has(i);
    if (!forced && (shown >= budget || f.rest <= 0.02)) break;
    const kind = scene.kinds[i]!;
    if (kind.lettering === "constellation") continue;
    const text = scene.stars[i]!.designation ?? scene.stars[i]!.id;
    const x = sx(i);
    const y = sy(i);
    if (!onScreen(x, y, 40)) continue;
    const off = 4.5 + scene.mag[i]! * 3 * sizeK;
    const tw = ctx.measureText(text).width;
    // Try right, then left, then above, then below.
    const spots: [number, number][] = [
      [x + off, y],
      [x - off - tw, y],
      [x - tw / 2, y - off - 5],
      [x - tw / 2, y + off + 5],
    ];
    let placed: [number, number] | null = null;
    for (const [px, py] of spots) {
      if (free(px - 2, py - 6, px + tw + 2, py + 6)) {
        placed = [px, py];
        break;
      }
    }
    if (!placed && forced) placed = spots[0]!;
    if (!placed) continue;
    occ.add(placed[0] - 2, placed[1] - 6, placed[0] + tw + 2, placed[1] + 6);
    const strength = forced ? Math.max(0.5, (f.must.get(i) ?? 1) * 0.85) : (0.24 + scene.mag[i]! * 0.28) * f.rest;
    const tint: Rgb = [
      Math.round((kind.rgb[0] + INK[0] * 2) / 3),
      Math.round((kind.rgb[1] + INK[1] * 2) / 3),
      Math.round((kind.rgb[2] + INK[2] * 2) / 3),
    ];
    ctx.globalAlpha = f.alpha * Math.min(1, strength);
    ctx.fillStyle = css(tint, 1);
    ctx.fillText(text, placed[0], placed[1]);
    if (!forced) shown += 1;
  }

  // 5. Line names along a walk, small and upright at each line's middle.
  if (f.lineNames.length) {
    const lf = `500 8.5px ${f.mono}`;
    ctx.font = lf;
    ctx.textAlign = "left";
    ctx.shadowBlur = 6;
    for (const { link, alpha } of f.lineNames) {
      const a = scene.ends[link * 2]!;
      const b = scene.ends[link * 2 + 1]!;
      const ddx = sx(b) - sx(a);
      const ddy = sy(b) - sy(a);
      const dl = Math.hypot(ddx, ddy) || 1;
      // Beside the line, on its upper side, never across it.
      const side = ddx / dl >= 0 ? 1 : -1;
      const x = (sx(a) + sx(b)) / 2 + (ddy / dl) * 9 * side;
      const y = (sy(a) + sy(b)) / 2 - (ddx / dl) * 9 * side;
      if (!onScreen(x, y, 60)) continue;
      const text = scene.links[link]!.kind.replace(/_/g, " ");
      const width = spaced(ctx, lf, text, x, y, 1.1, false);
      if (dl < width * 0.9) continue;
      const box: [number, number, number, number] = [x - width / 2 - 3, y - 6, x + width / 2 + 3, y + 6];
      if (occ.hits(...box)) continue;
      occ.add(...box);
      ctx.globalAlpha = f.alpha * alpha * (f.lineInk ? f.lineInk[1] : 0.8);
      ctx.fillStyle = f.lineInk ? css(f.lineInk[0], 1) : "rgba(190, 206, 240, 1)";
      spaced(ctx, lf, text, x, y, 1.1);
    }
  }
  ctx.globalAlpha = 1;
  ctx.shadowBlur = 0;
}
