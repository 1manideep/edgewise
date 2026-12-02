import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { GraphEdge, GraphNode } from "../lib/api";
import { keyOf } from "../lib/format";
import { edgeStyle, INK, labelStyle, tracePath } from "../lib/visual";

// The graph, drawn on a canvas with d3-force doing the layout. 285 nodes and 612 edges draw in well
// under a frame. The layout is computed once (d3-force is deterministic for the same input), then the
// simulation only wakes up while a node is dragged. Changing the viewpoint changes only the in-scope
// flags, so nodes keep their places.

export interface GraphHighlight {
  pathNodes: Set<string>;
  pathEdges: Set<string>;
  walkedNodes: Set<string>;
  walkedEdges: Set<string>;
}

export const edgeKey = (from: string, type: string, to: string) => `${from}|${type}|${to}`;

interface SimNode extends SimulationNodeDatum {
  /** 0 at the middle of the graph, 1 at its edge: when the node appears in the opening reveal. */
  order?: number;
  id: string;
  label: string;
  title: string;
  r: number;
  inScope: boolean;
}

interface SimLink extends SimulationLinkDatum<SimNode> {
  source: SimNode;
  target: SimNode;
  type: string;
  key: string;
  inScope: boolean;
}

interface View {
  x: number;
  y: number;
  k: number;
}

interface Hover {
  kind: "node" | "edge";
  id: string;
  x: number;
  y: number;
  title: string;
  sub: string;
  outside: boolean;
}

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
  scoped: boolean;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  highlight: GraphHighlight | null;
  /** Center a node. `reveal` only pans, and only when the node is out of view. */
  focus: { id: string; seq: number; reveal?: boolean } | null;
  flash: { ids: string[]; seq: number } | null;
  /** Pixels on the right covered by the node panel, so focus centers in what is left. */
  rightInset: number;
  /** Pixels at the top covered by the walk banner. */
  topInset: number;
  summary: string;
}

const MIN_K = 0.15;
const MAX_K = 8;
const HULL_COLOR = INK.glow;
const FLASH_MS = 2600;
// The opening reveal: nodes rise from the middle out, then the edges, then the labels.
const REVEAL_MS = 1500;
// A shown walk: walked edges fade in, then the answer path draws itself one edge at a time.
const TRACE_DELAY = 380;
const TRACE_EDGE_MS = 420;
const TRACE_GAP = 240;
const LABEL_FONT = "500 10.5px 'JetBrains Mono', ui-monospace, Menlo, monospace";
const PROJECT_FONT = "italic 400 17px 'Instrument Serif', Georgia, serif";

const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
// The house easing, cubic-bezier(0.32, 0.72, 0, 1), close enough for a canvas.
const easeArc = (t: number) => 1 - Math.pow(1 - clamp01(t), 3.4);

const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

function linkDistance(l: SimLink): number {
  switch (l.type) {
    case "IN_PROJECT":
      return 90;
    case "ASSIGNED_TO":
    case "REPORTED_BY":
    case "DECIDED_BY":
      return 70;
    default:
      return 34;
  }
}

function segDist(px: number, py: number, ax: number, ay: number, bx: number, by: number): number {
  const dx = bx - ax;
  const dy = by - ay;
  const len = dx * dx + dy * dy;
  let t = len ? ((px - ax) * dx + (py - ay) * dy) / len : 0;
  t = Math.max(0, Math.min(1, t));
  const cx = ax + t * dx;
  const cy = ay + t * dy;
  return Math.hypot(px - cx, py - cy);
}

export default function GraphCanvas(props: Props) {
  const { nodes, edges, scoped, selectedId, onSelect, highlight, focus, flash, rightInset, topInset, summary } = props;
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const hullRef = useRef<HTMLCanvasElement | null>(null);
  const simRef = useRef<Simulation<SimNode, SimLink> | null>(null);
  const nodesRef = useRef<SimNode[]>([]);
  const linksRef = useRef<SimLink[]>([]);
  const byIdRef = useRef<Map<string, SimNode>>(new Map());
  const structureRef = useRef("");
  const viewRef = useRef<View>({ x: 0, y: 0, k: 1 });
  const sizeRef = useRef({ w: 0, h: 0, dpr: 1 });
  const fittedRef = useRef(false);
  const frameRef = useRef(0);
  const flashesRef = useRef<Map<string, number>>(new Map());
  const hoverRef = useRef<Hover | null>(null);
  const animRef = useRef(0);
  const revealRef = useRef(0);
  const traceRef = useRef(0);
  const [hover, setHover] = useState<Hover | null>(null);
  const [ready, setReady] = useState(false);
  const summaryId = useId();

  // Values the draw function reads without re-creating itself.
  const live = useRef({ scoped, selectedId, highlight });
  live.current = { scoped, selectedId, highlight };

  const draw = useCallback(() => {
    frameRef.current = 0;
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const { w, h, dpr } = sizeRef.current;
    if (!w || !h) return;
    const { x: tx, y: ty, k } = viewRef.current;
    const { scoped: isScoped, selectedId: sel, highlight: hl } = live.current;
    const simNodes = nodesRef.current;
    const simLinks = linksRef.current;
    const now = performance.now();
    const rp = revealRef.current ? clamp01((now - revealRef.current) / REVEAL_MS) : 1;
    const nodeScale = (n: SimNode) => (rp >= 1 ? 1 : easeArc((rp - (n.order ?? 0) * 0.5) / 0.4));
    const edgeIn = rp >= 1 ? 1 : easeArc((rp - 0.3) / 0.6);
    const labelIn = rp >= 1 ? 1 : easeArc((rp - 0.62) / 0.38);
    const tp = traceRef.current ? now - traceRef.current - TRACE_DELAY : Infinity;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    // 1. The region the scope can reach: a soft hull behind the in-scope nodes, with holes where
    // the nodes it cannot see sit.
    if (isScoped) {
      let hull = hullRef.current;
      if (!hull) {
        hull = document.createElement("canvas");
        hullRef.current = hull;
      }
      const s = 0.5;
      const hw = Math.max(1, Math.ceil(w * s));
      const hh = Math.max(1, Math.ceil(h * s));
      if (hull.width !== hw || hull.height !== hh) {
        hull.width = hw;
        hull.height = hh;
      }
      const hctx = hull.getContext("2d");
      if (hctx) {
        hctx.setTransform(1, 0, 0, 1, 0, 0);
        hctx.clearRect(0, 0, hw, hh);
        hctx.setTransform(k * s, 0, 0, k * s, tx * s, ty * s);
        // Generous discs merge into one region; the blur below turns their bumps into a soft edge.
        const rw = Math.max(30, 16 / k);
        const blur = Math.max(10, Math.min(28, rw * k * 0.55));
        hctx.fillStyle = HULL_COLOR;
        hctx.beginPath();
        for (const n of simNodes) {
          if (!n.inScope) continue;
          const rr = rw + n.r;
          hctx.moveTo((n.x ?? 0) + rr, n.y ?? 0);
          hctx.arc(n.x ?? 0, n.y ?? 0, rr, 0, Math.PI * 2);
        }
        hctx.fill();
        hctx.globalCompositeOperation = "destination-out";
        hctx.beginPath();
        for (const n of simNodes) {
          if (n.inScope) continue;
          const rr = rw * 0.45 + n.r;
          hctx.moveTo((n.x ?? 0) + rr, n.y ?? 0);
          hctx.arc(n.x ?? 0, n.y ?? 0, rr, 0, Math.PI * 2);
        }
        hctx.fill();
        hctx.globalCompositeOperation = "source-over";
        ctx.save();
        ctx.filter = `blur(${blur.toFixed(1)}px)`;
        ctx.globalAlpha = 0.13;
        ctx.drawImage(hull, 0, 0, w, h);
        ctx.restore();
      }
    }

    ctx.setTransform(dpr * k, 0, 0, dpr * k, dpr * tx, dpr * ty);

    // 2. Edges, batched by type and by whether the scope allows them.
    const byType = new Map<string, SimLink[]>();
    for (const l of simLinks) {
      const arr = byType.get(l.type);
      if (arr) arr.push(l);
      else byType.set(l.type, [l]);
    }
    const dimmed = Boolean(hl);
    // Without a scope every edge is drawn once at full strength; with one, the edges it cannot
    // follow are drawn first and faint, then the ones it can.
    const passes: ("all" | "out" | "in")[] = isScoped ? ["out", "in"] : ["all"];
    for (const [type, list] of byType) {
      const st = edgeStyle(type);
      ctx.setLineDash(st.dash.map((d) => d / k));
      ctx.lineWidth = st.width / k;
      for (const pass of passes) {
        const members = pass === "all" ? list : list.filter((l) => l.inScope === (pass === "in"));
        if (!members.length) continue;
        let alpha = st.alpha * (pass === "out" ? 0.2 : 1) * edgeIn;
        if (dimmed) alpha *= 0.45;
        ctx.strokeStyle = `rgba(${INK.line}, ${alpha})`;
        ctx.beginPath();
        for (const l of members) {
          ctx.moveTo(l.source.x ?? 0, l.source.y ?? 0);
          ctx.lineTo(l.target.x ?? 0, l.target.y ?? 0);
        }
        ctx.stroke();
        if (st.arrow && k >= 0.55) {
          ctx.setLineDash([]);
          ctx.fillStyle = ctx.strokeStyle;
          ctx.beginPath();
          const len = 6 / k;
          for (const l of members) {
            const sx = l.source.x ?? 0;
            const sy = l.source.y ?? 0;
            const ex = l.target.x ?? 0;
            const ey = l.target.y ?? 0;
            const a = Math.atan2(ey - sy, ex - sx);
            const tipX = ex - Math.cos(a) * (l.target.r + 1.5 / k);
            const tipY = ey - Math.sin(a) * (l.target.r + 1.5 / k);
            ctx.moveTo(tipX, tipY);
            ctx.lineTo(tipX - Math.cos(a - 0.45) * len, tipY - Math.sin(a - 0.45) * len);
            ctx.lineTo(tipX - Math.cos(a + 0.45) * len, tipY - Math.sin(a + 0.45) * len);
            ctx.closePath();
          }
          ctx.fill();
          ctx.setLineDash(st.dash.map((d) => d / k));
        }
      }
    }
    ctx.setLineDash([]);

    // 3. A selected walk: the edges it walked fade in, then its answer path draws itself on top,
    // one edge after another, in paper white with a violet glow.
    let tracing = false;
    if (hl) {
      ctx.lineCap = "round";
      const walkedIn = clamp01(tp / 500);
      ctx.strokeStyle = `rgba(${INK.line}, ${0.4 * walkedIn})`;
      ctx.lineWidth = 1.5 / k;
      ctx.beginPath();
      for (const l of simLinks) {
        if (!hl.walkedEdges.has(l.key) || hl.pathEdges.has(l.key)) continue;
        ctx.moveTo(l.source.x ?? 0, l.source.y ?? 0);
        ctx.lineTo(l.target.x ?? 0, l.target.y ?? 0);
      }
      ctx.stroke();
      const byKey = new Map<string, SimLink>();
      for (const l of simLinks) if (hl.pathEdges.has(l.key)) byKey.set(l.key, l);
      const path = new Path2D();
      let i = 0;
      for (const key of hl.pathEdges) {
        const l = byKey.get(key);
        if (!l) continue;
        const f = clamp01((tp - i * TRACE_GAP) / TRACE_EDGE_MS);
        i += 1;
        if (f < 1) tracing = true;
        if (f <= 0) continue;
        const sx = l.source.x ?? 0;
        const sy = l.source.y ?? 0;
        const e = easeArc(f);
        path.moveTo(sx, sy);
        path.lineTo(sx + ((l.target.x ?? 0) - sx) * e, sy + ((l.target.y ?? 0) - sy) * e);
      }
      ctx.strokeStyle = `rgba(${INK.glowRgb}, 0.32)`;
      ctx.lineWidth = 10 / k;
      ctx.stroke(path);
      ctx.strokeStyle = INK.paper;
      ctx.lineWidth = 2.2 / k;
      ctx.stroke(path);
      ctx.lineCap = "butt";
    }

    // 4. Nodes, batched by label and scope.
    const groups = new Map<string, SimNode[]>();
    for (const n of simNodes) {
      const g = `${n.label}|${isScoped && !n.inScope ? "out" : "in"}`;
      const arr = groups.get(g);
      if (arr) arr.push(n);
      else groups.set(g, [n]);
    }
    for (const [g, list] of groups) {
      const [label, where] = g.split("|") as [string, string];
      const st = labelStyle(label);
      const out = where === "out";
      ctx.globalAlpha = out ? 0.2 : dimmed ? 0.55 : 1;
      ctx.beginPath();
      for (const n of list) {
        const s = nodeScale(n);
        if (s > 0.02) tracePath(ctx, st.shape, n.x ?? 0, n.y ?? 0, n.r * s);
      }
      if (st.shape === "ring") {
        ctx.lineWidth = 3.2 / k;
        ctx.strokeStyle = INK.surface;
        ctx.stroke();
        ctx.lineWidth = 1.7 / k;
        ctx.strokeStyle = st.color;
        ctx.stroke();
      } else {
        ctx.fillStyle = st.color;
        ctx.fill();
        ctx.lineWidth = 1.2 / k;
        ctx.strokeStyle = INK.surface;
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;

    // 5. Walked and path nodes, the selection, the hover and live flashes, as rings.
    const ring = (n: SimNode, gap: number, width: number, color: string) => {
      const st = labelStyle(n.label);
      ctx.beginPath();
      tracePath(ctx, st.shape === "ring" ? "circle" : st.shape, n.x ?? 0, n.y ?? 0, n.r + gap / k);
      ctx.lineWidth = width / k;
      ctx.strokeStyle = color;
      ctx.stroke();
    };
    if (hl) {
      const ringIn = clamp01(tp / 600);
      for (const n of simNodes) {
        const st = labelStyle(n.label);
        if (hl.pathNodes.has(n.id) || hl.walkedNodes.has(n.id)) {
          // Redraw at full strength over the dimmed layer.
          ctx.beginPath();
          tracePath(ctx, st.shape, n.x ?? 0, n.y ?? 0, n.r);
          if (st.shape === "ring") {
            ctx.lineWidth = 1.9 / k;
            ctx.strokeStyle = st.color;
            ctx.stroke();
          } else {
            ctx.fillStyle = st.color;
            ctx.fill();
          }
        }
        ctx.globalAlpha = ringIn;
        if (hl.pathNodes.has(n.id)) {
          ring(n, 5, 6, `rgba(${INK.glowRgb}, 0.3)`);
          ring(n, 3.5, 2, INK.paper);
        } else if (hl.walkedNodes.has(n.id)) ring(n, 2.5, 1.2, `rgba(${INK.line}, 0.5)`);
        ctx.globalAlpha = 1;
      }
    }
    const hov = hoverRef.current;
    if (hov?.kind === "node") {
      const n = byIdRef.current.get(hov.id);
      if (n) ring(n, 3, 1.5, `rgba(${INK.line}, 0.8)`);
    }
    if (sel) {
      const n = byIdRef.current.get(sel);
      if (n) {
        ring(n, 6, 8, `rgba(${INK.glowRgb}, 0.3)`);
        ring(n, 3.5, 2, INK.paper);
      }
    }
    let flashing = false;
    for (const [id, until] of flashesRef.current) {
      const left = until - now;
      if (left <= 0) {
        flashesRef.current.delete(id);
        continue;
      }
      const n = byIdRef.current.get(id);
      if (!n) continue;
      flashing = true;
      const p = 1 - left / FLASH_MS;
      const cyc = (p * 2) % 1;
      ctx.globalAlpha = (1 - cyc) * (1 - p * 0.6);
      ring(n, 3 + cyc * 16, 2, INK.paper);
      ctx.globalAlpha = 1;
    }

    // 6. Labels, in screen space so text stays sharp at every zoom.
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = LABEL_FONT;
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    // Labels go in priority order (selection and hover, the answer path, projects, walked nodes,
    // then everything when zoomed in); a label that would overlap one already placed moves to the
    // left of its node, and is skipped if that overlaps too.
    const showAll = k >= 2.1;
    const tiers: { n: SimNode; tier: number }[] = [];
    for (const n of simNodes) {
      let tier = -1;
      if (n.id === sel || n.id === hov?.id) tier = 0;
      else if (hl?.pathNodes.has(n.id)) tier = 1;
      else if (n.label === "Project") tier = 2;
      else if (hl?.walkedNodes.has(n.id) && k >= 1.1) tier = 3;
      else if (showAll && (!isScoped || n.inScope)) tier = 4;
      if (tier >= 0) tiers.push({ n, tier });
    }
    tiers.sort((a, b) => a.tier - b.tier);
    const placed: [number, number, number, number][] = [];
    const hits = (x0: number, y0: number, x1: number, y1: number) =>
      placed.some(([a0, b0, a1, b1]) => x0 < a1 && x1 > a0 && y0 < b1 && y1 > b0);
    for (const { n, tier } of tiers) {
      const isProject = n.label === "Project";
      const emphasized = tier <= 1 || tier === 3;
      const sx = (n.x ?? 0) * k + tx;
      const sy = (n.y ?? 0) * k + ty;
      if (sx < -200 || sy < -20 || sx > w + 20 || sy > h + 20) continue;
      const text = isProject ? n.title : keyOf(n.id);
      ctx.font = isProject ? PROJECT_FONT : LABEL_FONT;
      const tw = ctx.measureText(text).width;
      const off = n.r * k + (isProject ? 8 : 6);
      let lx = sx + off;
      if (hits(lx - 2, sy - 8, lx + tw + 2, sy + 8)) {
        lx = sx - off - tw;
        if (hits(lx - 2, sy - 8, lx + tw + 2, sy + 8) && tier > 0) continue;
      }
      placed.push([lx - 2, sy - 8, lx + tw + 2, sy + 8]);
      const outside = isScoped && !n.inScope;
      ctx.globalAlpha = (outside && !emphasized ? 0.4 : 1) * (tier <= 1 ? 1 : labelIn);
      ctx.lineWidth = 4;
      ctx.strokeStyle = "rgba(18, 18, 20, 0.92)";
      ctx.strokeText(text, lx, sy);
      ctx.fillStyle = emphasized ? INK.paper : isProject ? "#ece7dc" : `rgba(${INK.line}, 0.74)`;
      ctx.fillText(text, lx, sy);
    }
    ctx.globalAlpha = 1;

    if (flashing || tracing || rp < 1) requestDrawRef.current();
  }, []);

  const requestDrawRef = useRef(() => {});
  requestDrawRef.current = () => {
    if (!frameRef.current) frameRef.current = requestAnimationFrame(draw);
  };
  const requestDraw = useCallback(() => requestDrawRef.current(), []);

  const fit = useCallback(
    (animate: boolean) => {
      const list = nodesRef.current;
      const { w, h } = sizeRef.current;
      if (!list.length || !w || !h) return;
      let x0 = Infinity;
      let y0 = Infinity;
      let x1 = -Infinity;
      let y1 = -Infinity;
      for (const n of list) {
        x0 = Math.min(x0, (n.x ?? 0) - n.r);
        y0 = Math.min(y0, (n.y ?? 0) - n.r);
        x1 = Math.max(x1, (n.x ?? 0) + n.r);
        y1 = Math.max(y1, (n.y ?? 0) + n.r);
      }
      const pad = w < 600 ? 16 : 48;
      const availW = Math.max(100, w - rightInsetRef.current);
      // Leave room for what floats over the top of the stage (the toolbar, a walk banner).
      const top = Math.min(topInsetRef.current, h / 2);
      const availH = Math.max(100, h - top);
      const k = Math.min(MAX_K, Math.max(MIN_K, Math.min((availW - pad * 2) / (x1 - x0), (availH - pad * 2) / (y1 - y0))));
      const target = { k, x: availW / 2 - ((x0 + x1) / 2) * k, y: top + availH / 2 - ((y0 + y1) / 2) * k };
      animateTo(target, animate);
    },
    // animateTo only reads refs, so the first one stays correct.
    [],
  );

  const rightInsetRef = useRef(rightInset);
  rightInsetRef.current = rightInset;
  const topInsetRef = useRef(topInset);
  topInsetRef.current = topInset;

  const animateTo = (target: View, animate: boolean) => {
    cancelAnimationFrame(animRef.current);
    if (!animate || reducedMotion()) {
      viewRef.current = target;
      requestDraw();
      return;
    }
    const from = { ...viewRef.current };
    const t0 = performance.now();
    const dur = 480;
    const step = () => {
      const p = Math.min(1, (performance.now() - t0) / dur);
      const e = 1 - Math.pow(1 - p, 3);
      viewRef.current = {
        k: from.k + (target.k - from.k) * e,
        x: from.x + (target.x - from.x) * e,
        y: from.y + (target.y - from.y) * e,
      };
      draw();
      if (p < 1) animRef.current = requestAnimationFrame(step);
    };
    animRef.current = requestAnimationFrame(step);
  };

  const zoomBy = (factor: number, cx?: number, cy?: number) => {
    const { w, h } = sizeRef.current;
    const v = viewRef.current;
    const px = cx ?? (w - rightInsetRef.current) / 2;
    const py = cy ?? h / 2;
    const k = Math.min(MAX_K, Math.max(MIN_K, v.k * factor));
    const wx = (px - v.x) / v.k;
    const wy = (py - v.y) / v.k;
    viewRef.current = { k, x: px - wx * k, y: py - wy * k };
    clearHover();
    requestDraw();
  };

  const clearHover = () => {
    if (hoverRef.current) {
      hoverRef.current = null;
      setHover(null);
    }
  };

  // Build or update the simulation when the data changes.
  useLayoutEffect(() => {
    const structure = `${nodes.length}:${edges.length}:${nodes[0]?.id ?? ""}:${edges[0]?.type ?? ""}`;
    if (structure === structureRef.current && simRef.current) {
      const scopeOf = new Map(nodes.map((n) => [n.id, n.in_scope]));
      for (const n of nodesRef.current) n.inScope = scopeOf.get(n.id) ?? false;
      const edgeScope = new Map(edges.map((e) => [edgeKey(e.from, e.type, e.to), e.in_scope]));
      for (const l of linksRef.current) l.inScope = edgeScope.get(l.key) ?? false;
      requestDraw();
      return;
    }
    structureRef.current = structure;
    simRef.current?.stop();
    const old = byIdRef.current;
    const simNodes: SimNode[] = nodes.map((n) => {
      const prev = old.get(n.id);
      return {
        id: n.id,
        label: n.label,
        title: n.title,
        r: labelStyle(n.label).radius,
        inScope: n.in_scope,
        ...(prev ? { x: prev.x, y: prev.y } : {}),
      };
    });
    const byId = new Map(simNodes.map((n) => [n.id, n]));
    const simLinks: SimLink[] = [];
    for (const e of edges) {
      const s = byId.get(e.from);
      const t = byId.get(e.to);
      if (!s || !t) continue;
      simLinks.push({ source: s, target: t, type: e.type, key: edgeKey(e.from, e.type, e.to), inScope: e.in_scope });
    }
    nodesRef.current = simNodes;
    linksRef.current = simLinks;
    byIdRef.current = byId;
    const sim = forceSimulation<SimNode, SimLink>(simNodes)
      .force(
        "link",
        forceLink<SimNode, SimLink>(simLinks)
          .id((d) => d.id)
          .distance(linkDistance),
      )
      .force(
        "charge",
        forceManyBody<SimNode>()
          .strength((d) => (d.label === "Project" ? -420 : d.label === "Person" ? -160 : -38))
          .distanceMax(520),
      )
      .force("collide", forceCollide<SimNode>((d) => d.r + 2.2).iterations(2))
      .force("x", forceX<SimNode>(0).strength(0.045))
      .force("y", forceY<SimNode>(0).strength(0.06))
      .stop();
    if (!old.size) {
      sim.tick(320);
      // Order the opening reveal from the middle of the graph out.
      let cx = 0;
      let cy = 0;
      for (const n of simNodes) {
        cx += n.x ?? 0;
        cy += n.y ?? 0;
      }
      cx /= simNodes.length || 1;
      cy /= simNodes.length || 1;
      let far = 1;
      for (const n of simNodes) far = Math.max(far, Math.hypot((n.x ?? 0) - cx, (n.y ?? 0) - cy));
      for (const n of simNodes) n.order = Math.hypot((n.x ?? 0) - cx, (n.y ?? 0) - cy) / far;
      if (!reducedMotion()) revealRef.current = performance.now();
    } else sim.alpha(0.3).tick(60);
    sim.on("tick", requestDraw);
    simRef.current = sim;
    setReady(true);
    if (!fittedRef.current && sizeRef.current.w) {
      fittedRef.current = true;
      fit(false);
    }
    requestDraw();
  }, [nodes, edges, requestDraw, fit]);

  useEffect(() => () => {
    simRef.current?.stop();
    cancelAnimationFrame(frameRef.current);
    cancelAnimationFrame(animRef.current);
  }, []);

  // Size the canvas to its box, keeping the picture centered when the box changes.
  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;
    const apply = () => {
      const rect = wrap.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.round(rect.width);
      const h = Math.round(rect.height);
      const prev = sizeRef.current;
      if (w === prev.w && h === prev.h && dpr === prev.dpr) return;
      canvas.width = Math.max(1, Math.round(w * dpr));
      canvas.height = Math.max(1, Math.round(h * dpr));
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      if (prev.w && prev.h) {
        viewRef.current = {
          ...viewRef.current,
          x: viewRef.current.x + (w - prev.w) / 2,
          y: viewRef.current.y + (h - prev.h) / 2,
        };
      }
      sizeRef.current = { w, h, dpr };
      if (!fittedRef.current && nodesRef.current.length) {
        fittedRef.current = true;
        fit(false);
      }
      draw();
    };
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [draw, fit]);

  // Redraw when what is emphasized changes. A new walk traces its path again.
  useEffect(() => {
    traceRef.current = highlight && !reducedMotion() ? performance.now() : 0;
    requestDraw();
  }, [highlight, requestDraw]);
  useEffect(() => {
    requestDraw();
  }, [scoped, selectedId, requestDraw]);

  // The labels use the bundled fonts; draw again once they are loaded.
  useEffect(() => {
    const fonts = document.fonts;
    if (!fonts) return;
    Promise.all([fonts.load(LABEL_FONT), fonts.load(PROJECT_FONT)])
      .then(() => requestDraw())
      .catch(() => undefined);
  }, [requestDraw]);

  // Focus a node: center it in the free part of the stage.
  useEffect(() => {
    if (!focus) return;
    const n = byIdRef.current.get(focus.id);
    const { w, h } = sizeRef.current;
    if (!n || !w) return;
    const availW = Math.max(100, w - rightInsetRef.current);
    if (focus.reveal) {
      const v = viewRef.current;
      const sx = (n.x ?? 0) * v.k + v.x;
      const sy = (n.y ?? 0) * v.k + v.y;
      if (sx > 40 && sx < availW - 40 && sy > 40 && sy < h - 40) return;
      animateTo({ k: v.k, x: availW / 2 - (n.x ?? 0) * v.k, y: h / 2 - (n.y ?? 0) * v.k }, false);
      return;
    }
    const k = Math.max(viewRef.current.k, 1.8);
    animateTo({ k, x: availW / 2 - (n.x ?? 0) * k, y: h / 2 - (n.y ?? 0) * k }, true);
  }, [focus]);

  // Fit a walk's nodes into view when a walk is shown.
  useEffect(() => {
    if (!highlight || !ready) return;
    const ids = new Set([...highlight.walkedNodes, ...highlight.pathNodes]);
    const list = nodesRef.current.filter((n) => ids.has(n.id));
    const { w, h } = sizeRef.current;
    if (!list.length || !w) return;
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const n of list) {
      x0 = Math.min(x0, n.x ?? 0);
      y0 = Math.min(y0, n.y ?? 0);
      x1 = Math.max(x1, n.x ?? 0);
      y1 = Math.max(y1, n.y ?? 0);
    }
    const availW = Math.max(100, w - rightInsetRef.current);
    const top = Math.min(topInsetRef.current, h / 2);
    const availH = Math.max(100, h - top);
    const pad = w < 600 ? 60 : 140;
    const k = Math.min(3, Math.max(0.6, Math.min((availW - pad) / Math.max(1, x1 - x0), (availH - pad) / Math.max(1, y1 - y0))));
    animateTo({ k, x: availW / 2 - ((x0 + x1) / 2) * k, y: top + availH / 2 - ((y0 + y1) / 2) * k }, true);
  }, [highlight, ready, topInset]);

  // Live flashes for nodes that new receipts touched.
  useEffect(() => {
    if (!flash) return;
    const until = performance.now() + (reducedMotion() ? 1200 : FLASH_MS);
    for (const id of flash.ids) flashesRef.current.set(id, until);
    requestDraw();
  }, [flash, requestDraw]);

  // Pointer handling: drag a node, pan the background, pinch or wheel to zoom, click to select.
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{
    mode: "none" | "pan" | "node" | "pinch";
    node: SimNode | null;
    startX: number;
    startY: number;
    moved: boolean;
    startView: View;
    pinchDist: number;
    pinchMid: { x: number; y: number };
  }>({ mode: "none", node: null, startX: 0, startY: 0, moved: false, startView: { x: 0, y: 0, k: 1 }, pinchDist: 0, pinchMid: { x: 0, y: 0 } });

  const local = (e: { clientX: number; clientY: number }) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    return { x: e.clientX - (rect?.left ?? 0), y: e.clientY - (rect?.top ?? 0) };
  };

  const nodeAt = (sx: number, sy: number): SimNode | null => {
    const v = viewRef.current;
    const wx = (sx - v.x) / v.k;
    const wy = (sy - v.y) / v.k;
    let best: SimNode | null = null;
    let bestD = Infinity;
    for (const n of nodesRef.current) {
      // Compare in screen pixels so small nodes stay easy to hit when zoomed out.
      const d = Math.hypot((n.x ?? 0) - wx, (n.y ?? 0) - wy) * v.k;
      if (d <= Math.max(n.r * v.k + 4, 10) && d < bestD) {
        best = n;
        bestD = d;
      }
    }
    return best;
  };

  const edgeAt = (sx: number, sy: number): SimLink | null => {
    const v = viewRef.current;
    const wx = (sx - v.x) / v.k;
    const wy = (sy - v.y) / v.k;
    let best: SimLink | null = null;
    let bestD = 5 / v.k;
    for (const l of linksRef.current) {
      const d = segDist(wx, wy, l.source.x ?? 0, l.source.y ?? 0, l.target.x ?? 0, l.target.y ?? 0);
      if (d < bestD) {
        best = l;
        bestD = d;
      }
    }
    return best;
  };

  const updateHover = (sx: number, sy: number) => {
    const isScoped = live.current.scoped;
    const n = nodeAt(sx, sy);
    let next: Hover | null = null;
    if (n) {
      next = {
        kind: "node",
        id: n.id,
        x: sx,
        y: sy,
        title: n.title,
        sub: n.label,
        outside: isScoped && !n.inScope,
      };
    } else {
      const l = edgeAt(sx, sy);
      if (l) {
        next = {
          kind: "edge",
          id: l.key,
          x: sx,
          y: sy,
          title: `${keyOf(l.source.id)}  ${l.type}  ${keyOf(l.target.id)}`,
          sub: `${l.source.label} to ${l.target.label}`,
          outside: isScoped && !l.inScope,
        };
      }
    }
    const prev = hoverRef.current;
    if (prev?.id === next?.id && prev?.kind === next?.kind) {
      if (next && prev && (Math.abs(prev.x - next.x) > 6 || Math.abs(prev.y - next.y) > 6)) {
        hoverRef.current = next;
        setHover(next);
      }
      return;
    }
    hoverRef.current = next;
    setHover(next);
    if (canvasRef.current) canvasRef.current.style.cursor = n ? "pointer" : "grab";
    requestDraw();
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    canvasRef.current?.setPointerCapture(e.pointerId);
    const g = gesture.current;
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      g.mode = "pinch";
      g.pinchDist = Math.hypot(a.x - b.x, a.y - b.y);
      g.pinchMid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      g.startView = { ...viewRef.current };
      g.moved = true;
      if (g.node) {
        g.node.fx = null;
        g.node.fy = null;
        g.node = null;
      }
      return;
    }
    const n = nodeAt(p.x, p.y);
    g.mode = n ? "node" : "pan";
    g.node = n;
    g.startX = p.x;
    g.startY = p.y;
    g.moved = false;
    g.startView = { ...viewRef.current };
    cancelAnimationFrame(animRef.current);
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const p = local(e);
    const g = gesture.current;
    if (!pointers.current.has(e.pointerId)) {
      if (e.pointerType === "mouse") updateHover(p.x, p.y);
      return;
    }
    pointers.current.set(e.pointerId, p);
    if (g.mode === "pinch" && pointers.current.size >= 2) {
      const [a, b] = [...pointers.current.values()] as [{ x: number; y: number }, { x: number; y: number }];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const sv = g.startView;
      const k = Math.min(MAX_K, Math.max(MIN_K, sv.k * (dist / Math.max(1, g.pinchDist))));
      const wx = (g.pinchMid.x - sv.x) / sv.k;
      const wy = (g.pinchMid.y - sv.y) / sv.k;
      viewRef.current = { k, x: mid.x - wx * k, y: mid.y - wy * k };
      requestDraw();
      return;
    }
    const dx = p.x - g.startX;
    const dy = p.y - g.startY;
    if (!g.moved && Math.hypot(dx, dy) < 4) return;
    if (!g.moved) {
      g.moved = true;
      clearHover();
      if (g.mode === "node" && g.node && simRef.current) {
        simRef.current.alphaTarget(0.18).restart();
      }
    }
    if (g.mode === "pan") {
      viewRef.current = { ...g.startView, x: g.startView.x + dx, y: g.startView.y + dy };
      if (canvasRef.current) canvasRef.current.style.cursor = "grabbing";
      requestDraw();
    } else if (g.mode === "node" && g.node) {
      const v = viewRef.current;
      g.node.fx = (p.x - v.x) / v.k;
      g.node.fy = (p.y - v.y) / v.k;
    }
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
      const n = nodeAt(p.x, p.y);
      onSelect(n ? n.id : null);
    }
    if (g.node) {
      g.node.fx = null;
      g.node.fy = null;
      simRef.current?.alphaTarget(0);
    }
    g.mode = "none";
    g.node = null;
    if (canvasRef.current) canvasRef.current.style.cursor = "grab";
  };

  // Wheel zoom needs a non-passive listener to stop the page from scrolling.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const scale = e.deltaMode === 1 ? 0.05 : 0.0018;
      zoomBy(Math.exp(-e.deltaY * scale), e.clientX - rect.left, e.clientY - rect.top);
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }); // re-bound each render; zoomBy reads refs only

  const onKeyDown = (e: React.KeyboardEvent<HTMLCanvasElement>) => {
    const step = 60;
    const v = viewRef.current;
    let handled = true;
    switch (e.key) {
      case "ArrowLeft":
        viewRef.current = { ...v, x: v.x + step };
        break;
      case "ArrowRight":
        viewRef.current = { ...v, x: v.x - step };
        break;
      case "ArrowUp":
        viewRef.current = { ...v, y: v.y + step };
        break;
      case "ArrowDown":
        viewRef.current = { ...v, y: v.y - step };
        break;
      case "+":
      case "=":
        zoomBy(1.25);
        break;
      case "-":
      case "_":
        zoomBy(0.8);
        break;
      case "0":
        fit(true);
        break;
      case "Escape":
        onSelect(null);
        break;
      default:
        handled = false;
    }
    if (handled) {
      e.preventDefault();
      requestDraw();
    }
  };

  return (
    <div className="graph-canvas-wrap" ref={wrapRef}>
      <canvas
        ref={canvasRef}
        className="graph-canvas"
        tabIndex={0}
        role="img"
        aria-label="Graph of the store. Arrow keys pan, plus and minus zoom, 0 fits the graph."
        aria-describedby={summaryId}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={(e) => endPointer(e, false)}
        onPointerCancel={(e) => endPointer(e, true)}
        onPointerLeave={(e) => {
          if (!pointers.current.has(e.pointerId)) clearHover();
        }}
        onKeyDown={onKeyDown}
      />
      <p id={summaryId} className="sr-only">
        {summary}
      </p>
      {hover && (
        <div
          className="graph-tooltip"
          style={{
            left: Math.min(hover.x + 14, sizeRef.current.w - 260),
            top: Math.max(8, hover.y - 12),
          }}
          aria-hidden="true"
        >
          <span className="tt-sub">
            {hover.sub}
            {hover.outside && <span className="tt-out">Outside this grant</span>}
          </span>
          <span className="tt-title">{hover.title}</span>
        </div>
      )}
      <div className="zoom-controls" role="group" aria-label="Zoom">
        <button type="button" className="icon-btn" onClick={() => zoomBy(1.3)} aria-label="Zoom in" title="Zoom in">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
        <button type="button" className="icon-btn" onClick={() => zoomBy(1 / 1.3)} aria-label="Zoom out" title="Zoom out">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
        <button type="button" className="icon-btn" onClick={() => fit(true)} aria-label="Fit the whole graph" title="Fit the whole graph">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path
              d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      </div>
    </div>
  );
}
