// How a walk's lines are inked, and where a star lands on screen. Pure, so the defaults can be held to
// the look the sky had before either was a prop.

import type { Rgb, SkyView, WalkInk } from "./types.ts";

/** The walk's default ink: pale blue for the lines walked, warm gold for the answer's path. */
export const WALKED: Rgb = [168, 188, 232];
export const PATH: Rgb = [250, 222, 172];
/** Line names along a walk, by default. */
export const LINE_NAME: Rgb = [190, 206, 240];
export const LINE_NAME_ALPHA = 0.8;

export interface LineStyle {
  rgb: Rgb;
  alpha: number;
  width: number;
}

/**
 * One walk line's colour, alpha and width. `onPath`: the line is on the answer's path and its turn
 * has come; `ignite`: 0 to 1, how far its path colour has come in; `faded`: the path is showing and
 * this line is not on it. Without `ink`, the sky's own look.
 */
export function walkLineStyle(onPath: boolean, ignite: number, faded: boolean, ink?: WalkInk | null): LineStyle {
  if (!ink) {
    return { rgb: onPath ? PATH : WALKED, alpha: faded ? 0.3 : 0.46 + ignite * 0.3, width: 0.9 + ignite * 0.3 };
  }
  const [walkedRgb, walkedA] = ink.walked;
  const [pathRgb, pathA] = ink.path;
  return {
    rgb: onPath ? pathRgb : walkedRgb,
    // Lines off the path fade back as the default look fades them: to about two thirds.
    alpha: faded ? walkedA * (0.3 / 0.46) : walkedA + ignite * (pathA - walkedA),
    width: ink.width + ignite * (ink.pathWidth - ink.width),
  };
}

/** The colour and alpha of the names along a walk's lines. */
export function lineNameInk(ink?: WalkInk | null): readonly [Rgb, number] {
  return ink ? ink.label : [LINE_NAME, LINE_NAME_ALPHA];
}

/** Where a layout point is drawn, in CSS pixels from the sky's top left. */
export function toScreen(view: SkyView, x: number, y: number): { x: number; y: number } {
  return { x: x * view.k + view.tx, y: y * view.k + view.ty };
}

/** Whether two views differ enough to tell the page (a hundredth of a pixel, or any change of size). */
export function viewChanged(a: SkyView | null, b: SkyView): boolean {
  if (!a) return true;
  return (
    a.w !== b.w ||
    a.h !== b.h ||
    a.dpr !== b.dpr ||
    Math.abs(a.tx - b.tx) > 0.01 ||
    Math.abs(a.ty - b.ty) > 0.01 ||
    Math.abs(a.k - b.k) > 1e-6 * Math.max(1, Math.abs(a.k))
  );
}
