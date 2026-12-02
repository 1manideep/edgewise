// How Edgewise's graph looks as a night sky: each label is a kind of star with a real colour
// temperature, each relationship type a kind of constellation line. The drawing itself is the
// night-sky package (packages/night-sky); this file only says what our nodes and edges are.
//
// Hottest to coolest: projects blue white (the brightest stars, lettered like constellations),
// decisions blue, tickets white, docs pale yellow, people orange, commits faint and red. The colours
// are the pale ones real stars have; colour never stands alone: each kind also has a chart symbol,
// drawn when the sky is zoomed in, and the legend names it in words.

import { css, kelvinToRgb, type LinkKind, type Rgb, type StarKind } from "@manideep/night-sky";
import { EDGE_STYLES } from "../lib/visual";

export const STAR_KINDS: Record<string, StarKind> = {
  Project: { kelvin: 11000, saturation: 1.2, base: 0.9, gain: 0.1, lettering: "constellation", symbol: "hexagon", twinkle: 0.2, name: "Project" },
  Decision: { kelvin: 16000, saturation: 1.35, base: 0.16, gain: 0.5, symbol: "diamond", name: "Decision" },
  Ticket: { kelvin: 7200, base: 0.02, gain: 0.5, symbol: "circle", name: "Ticket" },
  Doc: { kelvin: 5400, saturation: 1.4, base: 0.1, gain: 0.45, symbol: "square", name: "Doc" },
  Person: { kelvin: 4200, saturation: 1.35, base: 0.42, gain: 0.42, symbol: "triangle", name: "Person" },
  Commit: { kelvin: 3300, saturation: 1.3, base: 0, gain: 0.3, symbol: "ring", name: "Commit" },
};

const FALLBACK: StarKind = { kelvin: 7000, base: 0.15, gain: 0.6, symbol: "circle" };

export function starKind(label: string): StarKind {
  return STAR_KINDS[label] ?? FALLBACK;
}

/** The colour a label's stars are drawn in, for the legend and anywhere else that names a kind. */
export function starRgb(label: string): Rgb {
  const k = starKind(label);
  return k.color ?? kelvinToRgb(k.kelvin ?? 7000, k.saturation ?? 1);
}

export function starCss(label: string, alpha = 1): string {
  return css(starRgb(label), alpha);
}

/**
 * Lines keep the pattern each relationship type has everywhere else in the UI, drawn as faint
 * hairlines. Dash patterns with more than one dash and gap keep their first pair.
 */
export const LINK_KINDS: Record<string, LinkKind> = Object.fromEntries(
  Object.entries(EDGE_STYLES).map(([type, st]) => [
    type,
    {
      width: Math.max(0.55, Math.min(0.9, st.width * 0.6)),
      alpha: 0.02 + st.alpha * 0.1,
      ...(st.dash.length >= 2 ? { dash: [st.dash[0]! * 1.4, st.dash[1]! * 1.6] as const } : {}),
    },
  ]),
);

/** Chart lines in the legend use the sky's line colour. */
export const LINE_CSS = "rgb(150, 178, 222)";
