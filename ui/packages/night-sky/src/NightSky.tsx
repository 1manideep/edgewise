// <NightSky>: a graph drawn as a night sky. It owns the canvas, the frame loop and the gestures; the
// renderer draws, the scene holds the arrays, the lettering writes on a 2D canvas over the top.
//
// The frame loop runs while something moves (twinkle, the opening, a walk, a pan) and stops when
// nothing does. With reduced motion there is no twinkle, no opening and no replay: every frame is drawn
// only when something changes.

import { useEffect, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode, type Ref } from "react";
import { css } from "./color.ts";
import { SkyRenderer, STAR_STATE, LINE_FLOATS } from "./gl/renderer.ts";
import { lineNameInk, toScreen as project, viewChanged, walkLineStyle } from "./ink.ts";
import { drawLettering } from "./labels.ts";
import { cachedLayout, layoutInWorker, layoutKey, type LayoutOptions } from "./layout.ts";
import { offThread, type Field } from "./offthread.ts";
import {
  buildField,
  buildScene,
  crowding,
  linkNear,
  revealOrder,
  SKY_RGB,
  starNear,
  writeLine,
  type Scene,
} from "./scene.ts";
import type {
  LinkKind,
  NightSkyHandle,
  Rgb,
  SkyFonts,
  SkyHit,
  SkyInsets,
  SkyLayout,
  SkyLink,
  SkyRegion,
  SkyStar,
  SkyStats,
  SkyView,
  SkyWalk,
  StarKind,
  WalkInk,
} from "./types.ts";
import { flare, lineProgress, planWalk, stepsDone, type WalkPlan } from "./walk.ts";

export interface NightSkyProps {
  stars: readonly SkyStar[];
  links: readonly SkyLink[];
  /** How each kind of star looks, by `SkyStar.kind`. */
  kinds?: Record<string, StarKind>;
  /** How each kind of link looks, by `SkyLink.kind`. */
  linkKinds?: Record<string, LinkKind>;
  /**
   * Where each star sits. Leave out to lay out `stars` and `links` here. Pass a layout of a larger graph
   * to keep every star where it is when you show a part of it: a star missing from `stars` is simply
   * not drawn, and leaves nothing behind.
   */
  layout?: SkyLayout;
  layoutOptions?: LayoutOptions;
  /** Seeds the painted sky and its field of stars. */
  seed?: number;
  selected?: string | null;
  onSelect?: (id: string | null) => void;
  onHover?: (hit: SkyHit | null) => void;
  /** What to show beside the pointer. Defaults to the star's name and kind. Return null for nothing. */
  renderTooltip?: (hit: SkyHit) => ReactNode;
  /**
   * @deprecated No longer drawn: a dark night sky has no coloured haze. Still accepted, so code written
   * for earlier versions keeps working.
   */
  regions?: readonly SkyRegion[];
  /** Light the stars outward from this one, along links, instead of brightest first. */
  revealFrom?: string | null;
  walk?: SkyWalk | null;
  /** How the walk is inked. Leave out for the sky's own pale blue lines and gold path. */
  walkInk?: WalkInk | null;
  /**
   * Called with the view whenever it changes (pan, zoom, resize), at most once a frame: what overlays of
   * your own need to follow the stars. A layout point (x, y) is drawn at (x·k + tx, y·k + ty).
   */
  onView?: (view: SkyView) => void;
  onWalkProgress?: (progress: { step: number; steps: number; done: boolean }) => void;
  /** Move the view to the walk's stars when a walk starts. Defaults to true. */
  frameWalk?: boolean;
  /** Room taken by your own controls over the sky, kept clear when fitting and lettering. */
  insets?: SkyInsets;
  /**
   * @deprecated No longer drawn: the sky is the dark of a clear night, with no band across it. Still
   * accepted, so code written for earlier versions keeps working.
   */
  milkyWay?: number;
  /** Brightness of the field stars behind the graph, 0 to 1. The dark of the sky stays the same. Changes fade. */
  skyGain?: number;
  /** Force reduced motion on or off. Defaults to the user's setting. */
  reducedMotion?: boolean;
  fonts?: SkyFonts;
  /** The canvas's accessible name. */
  label?: string;
  /** A longer text description for screen readers. */
  description?: string;
  className?: string;
  style?: CSSProperties;
  ref?: Ref<NightSkyHandle>;
  /** Your own controls, drawn over the sky. */
  children?: ReactNode;
}

const DEFAULT_FONTS = {
  display: "'Instrument Serif', 'Cormorant Garamond', Georgia, serif",
  mono: "'JetBrains Mono', ui-monospace, Menlo, monospace",
};
const SKY_MS = 1400;
const STARS_MS = 3200;
const PARALLAX = 0.03;
const MIN_ZOOM = 0.35;
const MAX_ZOOM = 9;
const LIT: Rgb = [200, 214, 244];
// The width of a star's core, in CSS pixels: a sharp point on any screen, never under 0.85 of a device
// pixel, so on a plain screen a faint star is a soft speck, not a single dim pixel.
const SIGMA = 0.6;
const sigmaFor = (dpr: number) => Math.max(SIGMA, 0.85 / dpr);
const SKY = [SKY_RGB[0] / 255, SKY_RGB[1] / 255, SKY_RGB[2] / 255] as const;

/** The field of background stars for a size, made in the worker; on the page where no worker runs. */
const fieldFor = (seed: number, w: number, h: number): Promise<Field> =>
  offThread({ type: "field", seed, w, h }).catch(() => buildField(seed, w, h));

/** No stars placed yet: the sky opens with its field while the layout is worked out. */
const EMPTY_LAYOUT: SkyLayout = new Map();
const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
const sameStars = (a: { stars: readonly { id: string }[] }, b: { stars: readonly { id: string }[] }) =>
  a.stars.length === b.stars.length && a.stars.every((s, i) => s.id === b.stars[i]!.id);
// A sky with thousands of lines would turn into a net; past a few hundred, each line gets fainter so
// the whole reads as a chart, and the lit ones still stand out.
const lineDensity = (links: number) => Math.max(0.3, Math.min(1, Math.sqrt(500 / Math.max(1, links))));
const smooth = (a: number, b: number, v: number) => {
  const t = clamp01((v - a) / (b - a));
  return t * t * (3 - 2 * t);
};
// The house easing, cubic-bezier(0.32, 0.72, 0, 1), close enough for a camera.
const ease = (t: number) => 1 - Math.pow(1 - clamp01(t), 3.4);

interface View {
  x: number;
  y: number;
  k: number;
}

function usePrefersReducedMotion(forced: boolean | undefined): boolean {
  const query = "(prefers-reduced-motion: reduce)";
  const [pref, setPref] = useState(() => (typeof window !== "undefined" ? (window.matchMedia?.(query).matches ?? false) : false));
  useEffect(() => {
    const m = window.matchMedia?.(query);
    if (!m) return;
    const on = () => setPref(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return forced ?? pref;
}

export function NightSky(props: NightSkyProps) {
  const {
    stars,
    links,
    kinds,
    linkKinds,
    layoutOptions,
    seed = 7,
    selected = null,
    revealFrom = null,
    walk = null,
    label = "A graph drawn as a night sky. Arrow keys pan, plus and minus zoom, 0 fits.",
    description,
    className,
    style,
    ref,
    children,
  } = props;
  const reduced = usePrefersReducedMotion(props.reducedMotion);
  const descId = useId();
  const wrapRef = useRef<HTMLDivElement>(null);
  const glRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLCanvasElement>(null);
  const rRef = useRef<SkyRenderer | null>(null);
  const [glVersion, setGlVersion] = useState(0);
  const [failed, setFailed] = useState<string | null>(null);
  const sceneRef = useRef<Scene | null>(null);
  const [sceneVersion, setSceneVersion] = useState(0);
  const viewRef = useRef<View>({ x: 0, y: 0, k: 1 });
  const fitKRef = useRef(1);
  const sizeRef = useRef({ w: 0, h: 0, dpr: 1 });
  const stateRef = useRef<Float32Array>(new Float32Array(0));
  const orderRef = useRef<Float32Array>(new Float32Array(0));
  const skyStartRef = useRef(0);
  const uploadedRef = useRef<SkyRenderer | null>(null);
  const starsStartRef = useRef(0);
  const originRef = useRef<{ x: number; y: number } | null>(null);
  const walkRef = useRef<{ plan: WalkPlan; start: number; walk: SkyWalk; stars: Map<number, number>; links: [number, number, number][]; path: Set<number> } | null>(null);
  const flashRef = useRef(new Map<number, number>());
  const hoverRef = useRef<{ star: number; link: number }>({ star: -1, link: -1 });
  const [hover, setHover] = useState<SkyHit | null>(null);
  const tweenRef = useRef<{ from: View; to: View; t0: number; ms: number } | null>(null);
  const frameRef = useRef(0);
  const lastDrawRef = useRef(0);
  const lastInputRef = useRef(0);
  const dirtyRef = useRef({ state: true, lit: true, text: true });
  const statsRef = useRef({ frames: [] as number[], cost: 0, costN: 0 });
  const gainRef = useRef({ sky: props.skyGain ?? 1, target: props.skyGain ?? 1 });
  const progressRef = useRef(-1);
  const userMovedRef = useRef(false);
  const fittedRef = useRef(false);
  const fonts = { ...DEFAULT_FONTS, ...props.fonts };

  // The latest props, read by the frame loop without restarting it.
  const live = useRef(props);
  live.current = props;
  const reducedRef = useRef(reduced);
  reducedRef.current = reduced;
  const fontsRef = useRef(fonts);
  fontsRef.current = fonts;
  gainRef.current.target = props.skyGain ?? 1;

  const insets = useMemo(
    () => ({ top: props.insets?.top ?? 0, right: props.insets?.right ?? 0, bottom: props.insets?.bottom ?? 0, left: props.insets?.left ?? 0 }),
    [props.insets?.top, props.insets?.right, props.insets?.bottom, props.insets?.left],
  );
  const insetsRef = useRef(insets);
  insetsRef.current = insets;

  // Kinds are compared by value, so passing a fresh object each render does not rebuild the sky.
  const kindsKey = JSON.stringify(kinds ?? {});
  const linkKindsKey = JSON.stringify(linkKinds ?? {});
  // The layout: given, already known, or worked out in a worker. Until a new one arrives the sky keeps
  // what it shows (or, at first, shows the field alone), and the page's thread is never held up.
  const optionsKey = JSON.stringify(layoutOptions ?? {});
  const wantKey = useMemo(
    () => (props.layout ? null : layoutKey(stars, links, layoutOptions)),
    [props.layout, props.layout ? null : stars, props.layout ? null : links, optionsKey],
  );
  const known = useMemo(
    () => props.layout ?? cachedLayout(stars, links, layoutOptions),
    [props.layout, wantKey],
  );
  const [placed, setPlaced] = useState<{ key: string; layout: SkyLayout } | null>(null);
  useEffect(() => {
    if (known || wantKey === null) return;
    let alive = true;
    void layoutInWorker(stars, links, layoutOptions).then((l) => {
      if (alive) setPlaced({ key: wantKey, layout: l });
    });
    return () => {
      alive = false;
    };
  }, [known, wantKey]);
  const pending = !known && placed?.key !== wantKey;
  const layout: SkyLayout = known ?? (placed?.key === wantKey ? placed.layout : EMPTY_LAYOUT);
  const layoutBounds = useMemo(() => {
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const p of layout.values()) {
      x0 = Math.min(x0, p.x);
      y0 = Math.min(y0, p.y);
      x1 = Math.max(x1, p.x);
      y1 = Math.max(y1, p.y);
    }
    return Number.isFinite(x0) ? { x0, y0, x1, y1 } : { x0: -1, y0: -1, x1: 1, y1: 1 };
  }, [layout]);

  const request = useRef(() => {});

  // ------------------------------------------------------------------------------------------------
  // The camera.

  const freeArea = () => {
    const { w, h } = sizeRef.current;
    const i = insetsRef.current;
    const aw = Math.max(80, w - i.left - i.right);
    const ah = Math.max(80, h - i.top - i.bottom);
    return { cx: i.left + aw / 2, cy: i.top + ah / 2, aw, ah };
  };

  const fitView = (b: { x0: number; y0: number; x1: number; y1: number }, padFrac = 0.08, maxK = MAX_ZOOM): View => {
    const { cx, cy, aw, ah } = freeArea();
    const pad = Math.min(aw, ah) * padFrac + 24;
    const k = Math.max(0.0001, Math.min(maxK, (aw - pad * 2) / Math.max(1, b.x1 - b.x0), (ah - pad * 2) / Math.max(1, b.y1 - b.y0)));
    return { k, x: cx - ((b.x0 + b.x1) / 2) * k, y: cy - ((b.y0 + b.y1) / 2) * k };
  };

  const updateFitK = () => {
    fitKRef.current = fitView(layoutBounds).k;
  };

  const animateTo = (to: View, ms = 760) => {
    if (reducedRef.current) {
      viewRef.current = to;
      tweenRef.current = null;
    } else {
      tweenRef.current = { from: { ...viewRef.current }, to, t0: performance.now(), ms };
    }
    dirtyRef.current.text = true;
    request.current();
  };

  const clampK = (k: number) => Math.max(fitKRef.current * MIN_ZOOM, Math.min(fitKRef.current * MAX_ZOOM, k));

  const zoomAt = (factor: number, sx?: number, sy?: number) => {
    const v = tweenRef.current?.to ?? viewRef.current;
    const { cx, cy } = freeArea();
    const px = sx ?? cx;
    const py = sy ?? cy;
    const k = clampK(v.k * factor);
    const wx = (px - v.x) / v.k;
    const wy = (py - v.y) / v.k;
    userMovedRef.current = true;
    return { k, x: px - wx * k, y: py - wy * k };
  };

  const fit = (animate = true) => {
    const scene = sceneRef.current;
    if (!scene || !sizeRef.current.w) return;
    updateFitK();
    // Fit what is drawn: a part of a larger sky is framed on its own.
    const to = fitView(scene.stars.length ? scene.bounds : layoutBounds, 0.08, fitKRef.current * 3);
    userMovedRef.current = false;
    if (animate) animateTo(to);
    else {
      viewRef.current = to;
      tweenRef.current = null;
      dirtyRef.current.text = true;
      request.current();
    }
  };

  const frameIds = (ids: readonly string[]) => {
    const scene = sceneRef.current;
    // Before the sky has a size there is nothing to frame against; the first fit frames the walk.
    if (!scene || !sizeRef.current.w) return;
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const id of ids) {
      const i = scene.index.get(id);
      if (i === undefined) continue;
      x0 = Math.min(x0, scene.xy[i * 2]!);
      y0 = Math.min(y0, scene.xy[i * 2 + 1]!);
      x1 = Math.max(x1, scene.xy[i * 2]!);
      y1 = Math.max(y1, scene.xy[i * 2 + 1]!);
    }
    if (!Number.isFinite(x0)) return;
    // A walk over a few close stars is still shown with some sky around it: at least a fifth of the
    // free width each side at the fitted zoom, and no more than 160 px, so a phone does not zoom out.
    const spanMin = Math.min(160, freeArea().aw * 0.2) / fitKRef.current;
    const mx = (x0 + x1) / 2;
    const my = (y0 + y1) / 2;
    x0 = Math.min(x0, mx - spanMin);
    x1 = Math.max(x1, mx + spanMin);
    y0 = Math.min(y0, my - spanMin * 0.6);
    y1 = Math.max(y1, my + spanMin * 0.6);
    animateTo(fitView({ x0, y0, x1, y1 }, 0.14, fitKRef.current * 4), 1100);
  };

  /** Frame the walk being drawn, if there is one and framing is on. */
  const frameActiveWalk = () => {
    const wk = walkRef.current;
    if (wk && live.current.frameWalk !== false) frameIds([...wk.plan.stars.keys()]);
  };

  const focusId = (id: string, options?: { reveal?: boolean; zoom?: number }) => {
    const scene = sceneRef.current;
    const i = scene?.index.get(id);
    if (!scene || i === undefined || !sizeRef.current.w) return;
    const x = scene.xy[i * 2]!;
    const y = scene.xy[i * 2 + 1]!;
    const v = viewRef.current;
    const { cx, cy, aw, ah } = freeArea();
    if (options?.reveal) {
      const sx = x * v.k + v.x;
      const sy = y * v.k + v.y;
      if (Math.abs(sx - cx) < aw / 2 - 40 && Math.abs(sy - cy) < ah / 2 - 40) return;
      animateTo({ k: v.k, x: cx - x * v.k, y: cy - y * v.k });
      return;
    }
    const k = Math.max(v.k, fitKRef.current * (options?.zoom ?? 2.2));
    animateTo({ k, x: cx - x * k, y: cy - y * k });
  };

  const stats = (): SkyStats => {
    const now = performance.now();
    const st = statsRef.current;
    return {
      fps: st.frames.filter((t) => now - t <= 1000).length,
      frameMs: st.costN ? st.cost / st.costN : 0,
      stars: sceneRef.current?.stars.length ?? 0,
      links: sceneRef.current?.links.length ?? 0,
      fieldStars: fieldCountRef.current,
      renderer: rRef.current?.name ?? "none",
    };
  };
  const fieldCountRef = useRef(0);

  const startWalk = () => {
    const w = walkRef.current;
    if (!w) return;
    w.start = performance.now();
    progressRef.current = -1;
    dirtyRef.current.state = true;
    request.current();
  };

  useImperativeHandle(ref, () => ({
    zoomBy: (f) => animateTo(zoomAt(f), 380),
    fit: (animate = true) => fit(animate),
    focus: focusId,
    frame: frameIds,
    flash: (ids) => {
      const scene = sceneRef.current;
      if (!scene) return;
      const until = performance.now() + (reducedRef.current ? 1200 : 2400);
      for (const id of ids) {
        const i = scene.index.get(id);
        if (i !== undefined) flashRef.current.set(i, until);
      }
      dirtyRef.current.state = true;
      request.current();
    },
    replay: startWalk,
    stats,
    toScreen: (id) => {
      const scene = sceneRef.current;
      const i = scene?.index.get(id);
      if (!scene || i === undefined || !sizeRef.current.w) return null;
      return project(viewOf(), scene.xy[i * 2]!, scene.xy[i * 2 + 1]!);
    },
  }));

  // A new ink redraws the walk's lines and their names, nothing else.
  const inkKey = JSON.stringify(props.walkInk ?? null);
  useEffect(() => {
    dirtyRef.current.lit = true;
    dirtyRef.current.text = true;
    request.current();
  }, [inkKey]);

  // ------------------------------------------------------------------------------------------------
  // The GL context.

  useLayoutEffect(() => {
    const canvas = glRef.current;
    if (!canvas) return;
    const make = () => {
      const gl = canvas.getContext("webgl2", {
        alpha: false,
        antialias: false,
        depth: false,
        stencil: false,
        premultipliedAlpha: true,
        powerPreference: "high-performance",
      });
      if (!gl) {
        setFailed("This view needs WebGL 2, which this browser does not offer.");
        return;
      }
      try {
        rRef.current = new SkyRenderer(gl);
        // A new renderer starts with no size and no sky, so the size effect must run in full again.
        sizeRef.current = { w: 0, h: 0, dpr: 1 };
        setFailed(null);
        setGlVersion((v) => v + 1);
      } catch (e) {
        setFailed(e instanceof Error ? e.message : String(e));
      }
    };
    const lost = (e: Event) => {
      e.preventDefault();
      rRef.current = null;
      cancelAnimationFrame(frameRef.current);
      frameRef.current = 0;
    };
    const restored = () => {
      make();
    };
    canvas.addEventListener("webglcontextlost", lost);
    canvas.addEventListener("webglcontextrestored", restored);
    make();
    return () => {
      canvas.removeEventListener("webglcontextlost", lost);
      canvas.removeEventListener("webglcontextrestored", restored);
      cancelAnimationFrame(frameRef.current);
      frameRef.current = 0;
      rRef.current?.dispose();
      rRef.current = null;
    };
  }, []);

  // ------------------------------------------------------------------------------------------------
  // Size: the drawing buffers follow the box; the field of stars is made again once the size settles.

  const paintTimer = useRef(0);
  const paintedRef = useRef(false);
  const fieldToken = useRef(0);
  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    const text = textRef.current;
    if (!wrap || !text || !rRef.current) return;
    // The field is made in the worker and lands a frame or two later; the newest request wins.
    const paint = () => {
      const r = rRef.current;
      if (!r) return;
      const { w, h } = sizeRef.current;
      const tw = w + r.skyMargin * 2;
      const th = h + r.skyMargin * 2;
      paintedRef.current = true;
      const token = ++fieldToken.current;
      void fieldFor(seed, tw, th).then((f) => {
        if (token !== fieldToken.current || rRef.current !== r) return;
        r.setField(f.data, f.count);
        fieldCountRef.current = f.count;
        request.current();
      });
    };
    const apply = () => {
      const r = rRef.current;
      if (!r) return;
      const rect = wrap.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.round(rect.width));
      const h = Math.max(1, Math.round(rect.height));
      const prev = sizeRef.current;
      if (w === prev.w && h === prev.h && dpr === prev.dpr) {
        if (!paintedRef.current && w > 1) paint();
        return;
      }
      if (prev.w && prev.h) {
        viewRef.current = { ...viewRef.current, x: viewRef.current.x + (w - prev.w) / 2, y: viewRef.current.y + (h - prev.h) / 2 };
      }
      sizeRef.current = { w, h, dpr };
      r.resize(w, h, dpr);
      text.width = Math.round(w * dpr);
      text.height = Math.round(h * dpr);
      updateFitK();
      if (!fittedRef.current && sceneRef.current?.stars.length) {
        fittedRef.current = true;
        fit(false);
        frameActiveWalk();
      }
      dirtyRef.current.text = true;
      // The first field is made at once; after that, only when the size has settled, so dragging a
      // window edge stays smooth (the old field is stretched meanwhile).
      window.clearTimeout(paintTimer.current);
      if (!paintedRef.current) paint();
      else paintTimer.current = window.setTimeout(paint, 160);
      draw(performance.now());
    };
    // A new renderer or a new seed needs its field made again.
    paintedRef.current = false;
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(wrap);
    return () => {
      ro.disconnect();
      window.clearTimeout(paintTimer.current);
    };
  }, [glVersion, seed]);

  // ------------------------------------------------------------------------------------------------
  // Data: the scene, rebuilt when the stars, links, layout or looks change.

  useLayoutEffect(() => {
    const r = rRef.current;
    if (!r) return;
    // A new layout still on its way: keep the stars already shown until it lands.
    if (pending && sceneRef.current && uploadedRef.current === r) return;
    const scene = buildScene(stars, links, layout, JSON.parse(kindsKey), JSON.parse(linkKindsKey));
    const prev = sceneRef.current;
    sceneRef.current = scene;
    uploadedRef.current = r;
    r.setStars(scene.statics, scene.stars.length);
    r.setBaseLines(scene.baseLines, scene.links.length);
    stateRef.current = new Float32Array(scene.stars.length * STAR_STATE);
    orderRef.current = revealOrder(scene, revealFrom);
    hoverRef.current = { star: -1, link: -1 };
    setHover(null);
    flashRef.current.clear();
    const now = performance.now();
    if (!prev) skyStartRef.current = now;
    // A new set of stars rises out of the dark; the sky itself is already there.
    starsStartRef.current = now;
    // The first view is fitted to the first stars, not to an empty sky still waiting on its layout.
    if (!fittedRef.current && sizeRef.current.w && scene.stars.length) {
      fittedRef.current = true;
      fit(false);
      frameActiveWalk();
    } else if (fittedRef.current && prev && sizeRef.current.w && !sameStars(prev, scene)) {
      // A different set of stars (another agent's view, say) is framed on its own.
      fit(!reducedRef.current);
    }
    dirtyRef.current = { state: true, lit: true, text: true };
    setSceneVersion((v) => v + 1);
    request.current();
  }, [glVersion, stars, links, layout, pending, kindsKey, linkKindsKey]);

  // A different origin re-orders the reveal without rebuilding.
  useEffect(() => {
    const scene = sceneRef.current;
    if (!scene) return;
    orderRef.current = revealOrder(scene, revealFrom);
    dirtyRef.current.state = true;
  }, [revealFrom, sceneVersion]);

  // A walk: planned against the scene; a new walk id replays from the start.
  useEffect(() => {
    const scene = sceneRef.current;
    if (!walk || !scene) {
      walkRef.current = null;
      dirtyRef.current = { state: true, lit: true, text: true };
      request.current();
      return;
    }
    const plan = planWalk(walk, (id) => {
      const li = scene.linkIndex.get(id);
      if (li === undefined) return undefined;
      return { from: scene.links[li]!.from, to: scene.links[li]!.to };
    });
    const starsLit = new Map<number, number>();
    for (const [id, t] of plan.stars) {
      const i = scene.index.get(id);
      if (i !== undefined) starsLit.set(i, t);
    }
    const linkList: [number, number, number][] = [];
    for (const [id, l] of plan.links) {
      const li = scene.linkIndex.get(id);
      const a = scene.index.get(l.from);
      const b = scene.index.get(l.to);
      if (li !== undefined && a !== undefined && b !== undefined) linkList.push([li, a, b]);
    }
    const path = new Set<number>();
    for (const id of walk.path ?? []) {
      const li = scene.linkIndex.get(id);
      if (li !== undefined) path.add(li);
    }
    walkRef.current = { plan, start: performance.now(), walk, stars: starsLit, links: linkList, path };
    progressRef.current = -1;
    // Bring the walk into view, so its constellation is drawn where it can be seen.
    if (live.current.frameWalk !== false && starsLit.size) frameIds([...plan.stars.keys()]);
    dirtyRef.current = { state: true, lit: true, text: true };
    request.current();
  }, [walk?.id, walk?.speed, walk?.drawn, walk?.steps, walk?.path, sceneVersion]);

  useEffect(() => {
    dirtyRef.current = { state: true, lit: true, text: true };
    request.current();
  }, [selected, insets, reduced]);

  // Lettering uses web fonts; draw it again when they arrive.
  useEffect(() => {
    const f = document.fonts;
    if (!f) return;
    let alive = true;
    const again = () => {
      if (!alive) return;
      dirtyRef.current.text = true;
      request.current();
    };
    Promise.all([f.load(`italic 400 14px ${fonts.display}`), f.load(`500 10px ${fonts.mono}`)])
      .then(again)
      .catch(() => undefined);
    f.addEventListener?.("loadingdone", again);
    return () => {
      alive = false;
      f.removeEventListener?.("loadingdone", again);
    };
  }, [fonts.display, fonts.mono]);

  // ------------------------------------------------------------------------------------------------
  // The frame.

  const draw = (now: number) => {
    const r = rRef.current;
    const scene = sceneRef.current;
    const { w, h, dpr } = sizeRef.current;
    // A renderer made after a lost context has no buffers until the data effect fills it.
    if (!r || !scene || !w || uploadedRef.current !== r) return false;
    // Programs still compiling off the thread: look again next frame. The sky's opening starts when
    // they are done, so it is never cut short by the wait.
    let ready = false;
    try {
      ready = r.ready();
    } catch (e) {
      setFailed(e instanceof Error ? e.message : String(e));
      return false;
    }
    if (!ready) {
      skyStartRef.current = now;
      starsStartRef.current = now;
      return true;
    }
    const started = performance.now();
    const p = live.current;
    const red = reducedRef.current;
    const dirty = dirtyRef.current;

    // Camera tween.
    let moving = false;
    const tw = tweenRef.current;
    if (tw) {
      const t = ease((now - tw.t0) / tw.ms);
      viewRef.current = {
        k: tw.from.k * Math.pow(tw.to.k / tw.from.k, t),
        x: tw.from.x + (tw.to.x - tw.from.x) * t,
        y: tw.from.y + (tw.to.y - tw.from.y) * t,
      };
      // Keep the layout point under the centre moving in a straight line while the zoom changes.
      if (t >= 1) tweenRef.current = null;
      moving = true;
      dirty.text = true;
    }
    const v = viewRef.current;
    const zoom = v.k / fitKRef.current;

    const skyRev = red ? 1 : clamp01((now - skyStartRef.current) / SKY_MS);
    const starRev = red ? 1 : clamp01((now - starsStartRef.current) / STARS_MS);
    const revealing = skyRev < 1 || starRev < 1;

    // Far sky brightness eases toward its target.
    const g = gainRef.current;
    if (Math.abs(g.sky - g.target) > 0.002) {
      g.sky += (g.target - g.sky) * (red ? 1 : 0.08);
      moving = true;
    } else g.sky = g.target;

    // The walk's clock.
    const wk = walkRef.current;
    const wt = wk ? (red || wk.walk.drawn ? Infinity : (now - wk.start) * 1) : 0;
    const walking = Boolean(wk && wt < wk.plan.duration + 1600);
    if (wk) {
      const done = stepsDone(wk.plan, wt);
      if (done !== progressRef.current) {
        progressRef.current = done;
        p.onWalkProgress?.({ step: done, steps: wk.plan.steps.length, done: wt >= wk.plan.duration });
      }
    }

    // Flashes from live events.
    let flashing = false;
    for (const [i, until] of flashRef.current) {
      if (now > until) flashRef.current.delete(i);
      else flashing = true;
    }

    // Per-star state: boost, kept, reveal order, flare.
    const sel = p.selected != null ? (scene.index.get(p.selected) ?? -1) : -1;
    const hov = hoverRef.current;
    if (dirty.state || revealing || walking || flashing) {
      const st = stateRef.current;
      const order = orderRef.current;
      const n = scene.stars.length;
      const neigh = new Set<number>();
      if (hov.star >= 0) {
        for (const li of scene.adj[hov.star]!) neigh.add(scene.ends[li * 2] === hov.star ? scene.ends[li * 2 + 1]! : scene.ends[li * 2]!);
      }
      const pathOn = wk && wt >= wk.plan.pathAt;
      const pathStars = new Set<number>();
      if (wk && pathOn) for (const li of wk.path) pathStars.add(scene.ends[li * 2]!).add(scene.ends[li * 2 + 1]!);
      for (let i = 0; i < n; i++) {
        let boost = i === sel ? 1 : i === hov.star ? 0.85 : neigh.has(i) ? 0.3 : 0;
        let kept = 1;
        let fl = 0;
        if (wk) {
          const lit = wk.stars.get(i);
          kept = lit !== undefined && wt >= lit ? 1 : 0;
          fl = flare(lit, wt, 1);
          if (pathStars.has(i)) boost = Math.max(boost, 0.55);
        }
        const until = flashRef.current.get(i);
        if (until !== undefined) {
          const left = (until - now) / 2400;
          fl = Math.max(fl, Math.sin(Math.min(1, 1 - left) * Math.PI) * 0.9);
        }
        st[i * 4] = boost;
        st[i * 4 + 1] = kept;
        st[i * 4 + 2] = order[i] ?? 0;
        st[i * 4 + 3] = fl;
      }
      r.setStarState(st);
      dirty.state = false;
      dirty.text = true;
    }

    // Lit lines: the hovered or selected star's constellation, the hovered line, and the walk.
    if (dirty.lit || walking) {
      const lit: { li: number; a: number; b: number; rgb: Rgb; alpha: number; width: number; prog: number }[] = [];
      const lk = scene.linkKinds;
      const dashOf = (li: number) => lk[scene.links[li]!.kind]?.dash;
      const around = (star: number, alpha: number) => {
        for (const li of scene.adj[star]!) lit.push({ li, a: scene.ends[li * 2]!, b: scene.ends[li * 2 + 1]!, rgb: LIT, alpha, width: 1, prog: 1 });
      };
      if (sel >= 0) around(sel, 0.42);
      if (hov.star >= 0 && hov.star !== sel) around(hov.star, 0.5);
      if (hov.link >= 0) lit.push({ li: hov.link, a: scene.ends[hov.link * 2]!, b: scene.ends[hov.link * 2 + 1]!, rgb: LIT, alpha: 0.75, width: 1.2, prog: 1 });
      if (wk) {
        for (const [li, a, b] of wk.links) {
          const pl = wk.plan.links.get(scene.links[li]!.id);
          if (!pl) continue;
          const prog = lineProgress(pl, wt);
          if (prog <= 0) continue;
          const onPath = pl.path !== null && wt >= pl.path;
          const ignite = onPath ? clamp01((wt - pl.path!) / 380) : 0;
          const faded = Boolean(wk.path.size) && wt >= wk.plan.pathAt && !onPath;
          lit.push({ li, a, b, ...walkLineStyle(onPath, ignite, faded, live.current.walkInk), prog });
        }
      }
      const data = new Float32Array(lit.length * LINE_FLOATS);
      lit.forEach((l, i) => writeLine(data, i, scene.xy, l.a, l.b, scene.trim, l.rgb, l.alpha, l.width, l.prog < 1 ? undefined : dashOf(l.li), l.prog, 0.9));
      r.setLitLines(data, lit.length);
      dirty.lit = false;
      dirty.text = true;
    }

    // The far sky drifts a little behind the stars as you pan, from where the first fitted view put it
    // (a sky still waiting on its layout has no view yet to drift from).
    const origin = fittedRef.current ? (originRef.current ??= { x: v.x, y: v.y }) : v;
    const m = r.skyMargin;
    const dx = Math.max(-m, Math.min(m, (v.x - origin.x) * PARALLAX));
    const dy = Math.max(-m, Math.min(m, (v.y - origin.y) * PARALLAX));
    const texW = w + m * 2;
    const texH = h + m * 2;
    const twinkle = red ? 0 : 1;
    const sky = g.sky;
    r.render({
      tx: v.x,
      ty: v.y,
      k: v.k,
      time: now / 1000,
      twinkle,
      reveal: starRev,
      dim: wk ? 0.3 : 1,
      size: Math.pow(Math.min(3, Math.max(0.6, zoom)), 0.4) * crowding(scene, v.k),
      shiftX: -dx / texW,
      shiftY: -dy / texH,
      sky: SKY,
      sigma: sigmaFor(dpr),
      fieldGain: smooth(0, 1, skyRev) * (0.3 + 0.7 * sky) * (wk ? 0.75 : 1),
      lineAlpha: smooth(0.42, 0.9, starRev) * (wk ? 0.35 : 1) * lineDensity(scene.links.length),
      litAlpha: 1,
    });

    // Lettering.
    if (dirty.text || revealing || walking || flashing || moving) {
      const ctx = textRef.current?.getContext("2d");
      if (ctx) {
        const order = orderRef.current;
        const must = new Map<number, number>();
        const lineNames: { link: number; alpha: number }[] = [];
        if (wk) {
          for (const [i, t] of wk.stars) if (wt >= t) must.set(i, 0.8);
          for (const [li] of wk.links) {
            const pl = wk.plan.links.get(scene.links[li]!.id);
            if (pl && wt >= pl.t1) lineNames.push({ link: li, alpha: clamp01((wt - pl.t1) / 420) * (pl.path !== null ? 0.95 : 0.7) });
          }
        }
        for (const i of flashRef.current.keys()) must.set(i, 1);
        drawLettering({
          ctx,
          scene,
          w,
          h,
          dpr,
          tx: v.x,
          ty: v.y,
          k: v.k,
          zoom,
          alpha: smooth(0.62, 1, starRev),
          display: fontsRef.current.display,
          mono: fontsRef.current.mono,
          selected: sel,
          hovered: hov.star,
          must,
          lineNames,
          lineInk: live.current.walkInk ? lineNameInk(live.current.walkInk) : undefined,
          rest: wk ? 0.22 : 1,
          hidden: (i) => (order[i] ?? 0) + 0.1 > starRev && starRev < 1,
          insets: insetsRef.current,
        });
      }
      dirty.text = false;
    }

    const st = statsRef.current;
    st.frames.push(now);
    while (st.frames.length && now - st.frames[0]! > 1000) st.frames.shift();
    st.cost += performance.now() - started;
    st.costN += 1;
    if (st.costN > 240) {
      st.cost /= 2;
      st.costN /= 2;
    }
    tellView();
    return revealing || walking || flashing || moving || Boolean(tweenRef.current);
  };

  // The view as the page sees it, and the last one it was told of.
  const viewOf = (): SkyView => {
    const v = viewRef.current;
    const { w, h, dpr } = sizeRef.current;
    return { k: v.k, tx: v.x, ty: v.y, w, h, dpr };
  };
  const toldRef = useRef<SkyView | null>(null);
  const tellView = () => {
    const on = live.current.onView;
    if (!on || !sizeRef.current.w) return;
    const now = viewOf();
    if (!viewChanged(toldRef.current, now)) return;
    toldRef.current = now;
    on(now);
  };

  // The loop: one requestAnimationFrame at a time; it keeps going while anything moves.
  request.current = () => {
    if (frameRef.current || !rRef.current) return;
    frameRef.current = requestAnimationFrame(tick);
  };
  const tick = (now: number) => {
    frameRef.current = 0;
    if (document.hidden) return;
    const twinkling = !reducedRef.current;
    // When only the twinkle moves and no one has touched the sky for a while, 30 frames a second is
    // plenty and saves the battery.
    const idle = now - lastInputRef.current > 2000;
    const busy = Boolean(tweenRef.current) || dirtyRef.current.state || dirtyRef.current.lit || dirtyRef.current.text;
    let animating = busy;
    if (!(idle && twinkling && !busy && now - lastDrawRef.current < 30)) {
      lastDrawRef.current = now;
      animating = draw(now) || animating;
    }
    if (twinkling || animating) frameRef.current = requestAnimationFrame(tick);
  };

  useEffect(() => {
    const wake = () => {
      if (!document.hidden) request.current();
    };
    document.addEventListener("visibilitychange", wake);
    request.current();
    return () => document.removeEventListener("visibilitychange", wake);
  }, [glVersion]);

  // ------------------------------------------------------------------------------------------------
  // Gestures: drag to pan, pinch or wheel to zoom, click to select, hover to light a constellation.

  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef({ mode: "none" as "none" | "pan" | "pinch", sx: 0, sy: 0, moved: false, view: { x: 0, y: 0, k: 1 }, dist: 0, mid: { x: 0, y: 0 } });

  const local = (e: { clientX: number; clientY: number }) => {
    const rect = glRef.current?.getBoundingClientRect();
    return { x: e.clientX - (rect?.left ?? 0), y: e.clientY - (rect?.top ?? 0) };
  };

  const hitAt = (sx: number, sy: number): { star: number; link: number } => {
    const scene = sceneRef.current;
    if (!scene) return { star: -1, link: -1 };
    const v = viewRef.current;
    const x = (sx - v.x) / v.k;
    const y = (sy - v.y) / v.k;
    const star = starNear(scene, x, y, 13 / v.k);
    if (star >= 0) return { star, link: -1 };
    const link = linkNear(scene, x, y, 4 / v.k);
    return { star: -1, link };
  };

  const setHit = (h: { star: number; link: number }, sx: number, sy: number) => {
    const scene = sceneRef.current;
    if (!scene) return;
    const prev = hoverRef.current;
    if (prev.star !== h.star || prev.link !== h.link) {
      hoverRef.current = h;
      dirtyRef.current = { state: true, lit: true, text: true };
      request.current();
      if (glRef.current) glRef.current.style.cursor = h.star >= 0 ? "pointer" : "grab";
    }
    let hit: SkyHit | null = null;
    if (h.star >= 0) hit = { type: "star", star: scene.stars[h.star]!, x: sx, y: sy };
    else if (h.link >= 0) {
      const l = scene.links[h.link]!;
      hit = { type: "link", link: l, from: scene.stars[scene.ends[h.link * 2]!]!, to: scene.stars[scene.ends[h.link * 2 + 1]!]!, x: sx, y: sy };
    }
    if (prev.star !== h.star || prev.link !== h.link) live.current.onHover?.(hit);
    setHover((old) => {
      if (!hit) return null;
      if (old && old.type === hit.type && Math.abs(old.x - sx) < 4 && Math.abs(old.y - sy) < 4) {
        const same = old.type === "star" ? hit.type === "star" && old.star.id === hit.star.id : hit.type === "link" && old.link.id === hit.link.id;
        if (same) return old;
      }
      return hit;
    });
  };

  const clearHover = () => setHit({ star: -1, link: -1 }, 0, 0);

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    lastInputRef.current = performance.now();
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    glRef.current?.setPointerCapture(e.pointerId);
    const g = gesture.current;
    tweenRef.current = null;
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      g.mode = "pinch";
      g.dist = Math.hypot(a.x - b.x, a.y - b.y);
      g.mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      g.view = { ...viewRef.current };
      g.moved = true;
      return;
    }
    g.mode = "pan";
    g.sx = p.x;
    g.sy = p.y;
    g.moved = false;
    g.view = { ...viewRef.current };
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    lastInputRef.current = performance.now();
    const p = local(e);
    const g = gesture.current;
    if (!pointers.current.has(e.pointerId)) {
      if (e.pointerType === "mouse") setHit(hitAt(p.x, p.y), p.x, p.y);
      return;
    }
    pointers.current.set(e.pointerId, p);
    if (g.mode === "pinch" && pointers.current.size >= 2) {
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const sv = g.view;
      const k = clampK(sv.k * (dist / Math.max(1, g.dist)));
      const wx = (g.mid.x - sv.x) / sv.k;
      const wy = (g.mid.y - sv.y) / sv.k;
      viewRef.current = { k, x: mid.x - wx * k, y: mid.y - wy * k };
      userMovedRef.current = true;
      dirtyRef.current.text = true;
      request.current();
      return;
    }
    const dx = p.x - g.sx;
    const dy = p.y - g.sy;
    if (!g.moved && Math.hypot(dx, dy) < 4) return;
    if (!g.moved) {
      g.moved = true;
      clearHover();
      if (glRef.current) glRef.current.style.cursor = "grabbing";
    }
    viewRef.current = { ...g.view, x: g.view.x + dx, y: g.view.y + dy };
    userMovedRef.current = true;
    dirtyRef.current.text = true;
    request.current();
  };

  const endPointer = (e: React.PointerEvent<HTMLCanvasElement>, cancelled: boolean) => {
    const g = gesture.current;
    pointers.current.delete(e.pointerId);
    if (g.mode === "pinch") {
      if (pointers.current.size === 0) g.mode = "none";
      return;
    }
    if (!cancelled && !g.moved) {
      const p = local(e);
      const h = hitAt(p.x, p.y);
      const scene = sceneRef.current;
      live.current.onSelect?.(h.star >= 0 && scene ? scene.stars[h.star]!.id : null);
    }
    g.mode = "none";
    if (glRef.current) glRef.current.style.cursor = "grab";
  };

  useEffect(() => {
    const canvas = glRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      lastInputRef.current = performance.now();
      const rect = canvas.getBoundingClientRect();
      const scale = e.deltaMode === 1 ? 0.05 : 0.0022;
      const to = zoomAt(Math.exp(-e.deltaY * scale), e.clientX - rect.left, e.clientY - rect.top);
      tweenRef.current = null;
      viewRef.current = to;
      dirtyRef.current.text = true;
      request.current();
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  });

  const onKeyDown = (e: React.KeyboardEvent<HTMLCanvasElement>) => {
    const step = 70;
    const v = tweenRef.current?.to ?? viewRef.current;
    let to: View | null = null;
    switch (e.key) {
      case "ArrowLeft":
        to = { ...v, x: v.x + step };
        break;
      case "ArrowRight":
        to = { ...v, x: v.x - step };
        break;
      case "ArrowUp":
        to = { ...v, y: v.y + step };
        break;
      case "ArrowDown":
        to = { ...v, y: v.y - step };
        break;
      case "+":
      case "=":
        to = zoomAt(1.3);
        break;
      case "-":
      case "_":
        to = zoomAt(1 / 1.3);
        break;
      case "0":
        fit(true);
        e.preventDefault();
        return;
      case "Escape":
        live.current.onSelect?.(null);
        e.preventDefault();
        return;
      default:
        return;
    }
    e.preventDefault();
    userMovedRef.current = true;
    lastInputRef.current = performance.now();
    animateTo(to, 260);
  };

  // Keep the sky fitted to the free space while the surrounding controls settle, until someone moves it.
  useEffect(() => {
    if (!fittedRef.current || userMovedRef.current || walkRef.current) return;
    fit(false);
  }, [insets]);

  const tooltip = hover ? (props.renderTooltip ? props.renderTooltip(hover) : defaultTooltip(hover, sceneRef.current)) : null;
  const { w } = sizeRef.current;

  return (
    <div ref={wrapRef} className={`night-sky ${className ?? ""}`} style={{ position: "relative", overflow: "hidden", background: css(SKY_RGB), ...style }}>
      <canvas
        ref={glRef}
        tabIndex={0}
        role="img"
        aria-label={label}
        aria-describedby={description ? descId : undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={(e) => endPointer(e, false)}
        onPointerCancel={(e) => endPointer(e, true)}
        onPointerLeave={(e) => {
          if (!pointers.current.has(e.pointerId)) clearHover();
        }}
        onKeyDown={onKeyDown}
        style={{ position: "absolute", inset: 0, width: "100%", height: "100%", display: "block", touchAction: "none", cursor: "grab", outlineOffset: -3 }}
      />
      <canvas ref={textRef} aria-hidden="true" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }} />
      {description && (
        <p id={descId} style={SR_ONLY}>
          {description}
        </p>
      )}
      {failed && (
        <p role="alert" style={{ position: "absolute", left: 24, bottom: 24, margin: 0, color: "#c9d3ea", font: "14px system-ui, sans-serif" }}>
          {failed}
        </p>
      )}
      {tooltip && hover && (
        <div
          className="night-sky-tooltip"
          aria-hidden="true"
          style={{ position: "absolute", left: Math.max(8, Math.min(hover.x + 16, (w || 400) - 280)), top: Math.max(8, hover.y - 14), pointerEvents: "none" }}
        >
          {tooltip}
        </div>
      )}
      {children}
    </div>
  );
}

const SR_ONLY: CSSProperties = {
  position: "absolute",
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: "hidden",
  clip: "rect(0, 0, 0, 0)",
  whiteSpace: "nowrap",
  border: 0,
};

function defaultTooltip(hit: SkyHit, scene: Scene | null): ReactNode {
  const box: CSSProperties = {
    background: "rgba(10, 12, 20, 0.9)",
    border: "1px solid rgba(160, 184, 230, 0.18)",
    borderRadius: 8,
    padding: "6px 10px",
    color: "#e6ecfa",
    font: "13px system-ui, sans-serif",
    maxWidth: 260,
  };
  if (hit.type === "star") {
    const i = scene?.index.get(hit.star.id);
    const kind = i !== undefined ? scene!.kinds[i]! : null;
    return (
      <div style={box}>
        <div style={{ font: "11px ui-monospace, monospace", color: kind ? css(kind.rgb, 0.9) : "#aab", letterSpacing: "0.06em" }}>{kind?.name ?? hit.star.kind}</div>
        <div>{hit.star.name ?? hit.star.id}</div>
      </div>
    );
  }
  return (
    <div style={box}>
      <div style={{ font: "11px ui-monospace, monospace", color: "#aab8d8" }}>{hit.link.kind}</div>
      <div>
        {hit.from.designation ?? hit.from.id} to {hit.to.designation ?? hit.to.id}
      </div>
    </div>
  );
}
