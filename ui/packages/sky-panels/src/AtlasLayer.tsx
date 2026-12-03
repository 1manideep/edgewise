// Star-atlas borders and the card beside a star: two overlays for a graph drawn as a sky. Both follow
// the sky through a view transform (`SkyView`) and draw nothing of the sky itself. The look is props.

import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { atlasName, cardSpot, nameSpots, type CardOptions, type Clear, type Line, type SkyView } from "./atlas.ts";

export type Rgb = readonly [number, number, number];

export interface AtlasRegion {
  id: string;
  name: string;
  /** The region's hue: its agent's colour. */
  rgb: Rgb;
  /** Its border, in world units (night-sky's `regionOutline`). */
  lines: readonly Line[];
  /** 0 to 1; 0 hides it. */
  alpha?: number;
}

/** How the borders and names look. Every field has a default: the printed-atlas look Mani picked (1C). */
export interface AtlasLook {
  /** Dash and gap, in CSS pixels. */
  dash?: readonly [number, number];
  width?: number;
  /** Border alpha, times each region's own. */
  alpha?: number;
  /** Names: a canvas font, their alpha, or false for no names. */
  font?: string;
  nameAlpha?: number;
  names?: boolean;
}

export const ATLAS_1C: Required<AtlasLook> = {
  dash: [1.4, 2.8],
  width: 1,
  alpha: 0.72,
  font: "italic 400 13px 'Instrument Serif', Georgia, serif",
  nameAlpha: 0.75,
  names: true,
};

export interface AtlasBordersProps {
  regions: readonly AtlasRegion[];
  /** The sky's current view; the borders redraw whenever it changes. */
  view: SkyView | null;
  look?: AtlasLook;
  /** Room kept clear of names: your own bars over the sky. */
  clear?: Clear;
  className?: string;
  style?: CSSProperties;
}

const rgba = (c: Rgb, a: number) => `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${Math.max(0, Math.min(1, a))})`;

/** A canvas laid over the sky that draws each region's border as a dotted atlas line, and its name. */
export function AtlasBorders({ regions, view, look, clear, className, style }: AtlasBordersProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0, dpr: 1 });
  const L = { ...ATLAS_1C, ...look };
  useLayoutEffect(() => {
    const c = ref.current;
    if (!c) return;
    const ro = new ResizeObserver(() => {
      const r = c.getBoundingClientRect();
      setSize({ w: r.width, h: r.height, dpr: Math.min(2, window.devicePixelRatio || 1) });
    });
    ro.observe(c);
    return () => ro.disconnect();
  }, []);
  useEffect(() => {
    const c = ref.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx || !size.w) return;
    c.width = Math.round(size.w * size.dpr);
    c.height = Math.round(size.h * size.dpr);
    ctx.setTransform(size.dpr, 0, 0, size.dpr, 0, 0);
    ctx.clearRect(0, 0, size.w, size.h);
    if (!view) return;
    ctx.lineWidth = L.width;
    ctx.setLineDash([...L.dash]);
    for (const r of regions) {
      const a = (r.alpha ?? 1) * L.alpha;
      if (a <= 0.01) continue;
      ctx.strokeStyle = rgba(r.rgb, a);
      for (const l of r.lines) {
        ctx.beginPath();
        for (let j = 0; j < l.length; j += 2) {
          const x = l[j]! * view.k + view.tx,
            y = l[j + 1]! * view.k + view.ty;
          if (j) ctx.lineTo(x, y);
          else ctx.moveTo(x, y);
        }
        ctx.stroke();
      }
    }
    ctx.setLineDash([]);
    if (!L.names) return;
    ctx.font = L.font;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    const shown = regions.filter((r) => (r.alpha ?? 1) > 0.01);
    const spots = nameSpots(
      shown.map((r) => ({ id: r.id, text: atlasName(r.name), lines: r.lines })),
      view,
      size,
      { measure: (t) => ctx.measureText(t).width, clear },
    );
    const byId = new Map(shown.map((r) => [r.id, r]));
    for (const s of spots) {
      const r = byId.get(s.id)!;
      ctx.fillStyle = rgba(r.rgb, (r.alpha ?? 1) * L.nameAlpha);
      ctx.fillText(atlasName(r.name), s.x, s.y);
    }
  });
  return (
    <canvas
      ref={ref}
      aria-hidden="true"
      className={["sp-atlas", className].filter(Boolean).join(" ")}
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none", ...style }}
    />
  );
}

export interface StarCardProps {
  /** The star's place on screen, in the sky's CSS pixels, or null for no card. */
  at: { x: number; y: number } | null;
  /** The sky's size, so the card stays inside it. */
  box: { w: number; h: number };
  onClose: () => void;
  children: ReactNode;
  /**
   * Close on a click outside the card. Defaults to true. Pass false when the page under the card already
   * clears the selection on a click of its own (a sky that deselects on a click of empty sky), so a drag
   * to pan keeps the card with its star.
   */
  outside?: boolean;
  placement?: CardOptions;
  /** A free name for the card's look, written to `data-look`. */
  look?: string;
  label?: string;
  className?: string;
}

/**
 * A small card beside a star (Mani's 4A). It sits to the star's right, or left, or under it; follows the
 * star as the sky moves; and closes on Escape or a click outside it. Unstyled: the page gives `.sp-card`
 * its look.
 */
export function StarCard({ at, box, onClose, children, outside = true, placement, look, label, className }: StarCardProps) {
  const ref = useRef<HTMLDivElement>(null);
  const [card, setCard] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setCard({ w: el.offsetWidth, h: el.offsetHeight }));
    ro.observe(el);
    return () => ro.disconnect();
  }, [at === null]);
  useEffect(() => {
    if (!at) return;
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    // A click outside the card closes it, except the click that opened it: listen from the next tick.
    const click = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const t = outside ? window.setTimeout(() => document.addEventListener("click", click), 0) : 0;
    document.addEventListener("keydown", key);
    return () => {
      window.clearTimeout(t);
      document.removeEventListener("click", click);
      document.removeEventListener("keydown", key);
    };
  }, [at === null, onClose, outside]);
  if (!at) return null;
  const spot = cardSpot(at, card, box, placement);
  return (
    <div
      ref={ref}
      role="dialog"
      aria-label={label}
      className={["sp-card", className].filter(Boolean).join(" ")}
      data-look={look}
      data-side={spot.side}
      style={{ position: "absolute", left: spot.left, top: spot.top, visibility: card.w ? "visible" : "hidden" }}
    >
      {children}
    </div>
  );
}

/** Walk ink as night-sky's `walkInk` prop takes it (rgb and alpha per part, line widths). */
export interface WalkInk {
  walked: readonly [Rgb, number];
  path: readonly [Rgb, number];
  label: readonly [Rgb, number];
  width: number;
  pathWidth: number;
}

/** Mani's 3C: pale blue ink like a printed chart; the answer's lines brighter and a touch whiter. */
export const INK_3C: WalkInk = {
  walked: [[150, 178, 222], 0.45],
  path: [[200, 220, 252], 0.95],
  label: [[160, 186, 228], 0.85],
  width: 0.8,
  pathWidth: 1.15,
};
