import { cachedLayout, css, layoutInWorker, NightSky, regionOutline, SKY_RGB, type NightSkyHandle, type Rgb, type SkyHit, type SkyLayout, type SkyLink, type SkyStar, type SkyView, type SkyWalk } from "@manideep/night-sky";
import { AtlasBorders, INK_3C, StarCard, type AtlasRegion } from "@manideep/sky-panels";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { GraphEdge, GraphNode } from "../lib/api";
import { keyOf } from "../lib/format";
import { LINK_KINDS, STAR_KINDS, starCss } from "./sky";

// The graph as a night sky, drawn by the night-sky package: the dark of a clear night, nodes as stars
// in it, edges as faint star chart lines, and a walk drawing itself as a constellation.
//
// The layout is computed once from the whole graph, so every star keeps its place whichever
// viewpoint is shown. A viewpoint that cannot see everything gets only the stars inside its grant:
// nothing outside is drawn, not even dimmed. A layout seen before comes from the cache at once; a new
// one is worked out in the package's Web Worker, and the sky shows its stars when it arrives.

/** A star's short name on the chart: the node's key, and for a doc only its file name. */
const designation = (id: string) => {
  const key = keyOf(id);
  const file = key.slice(key.lastIndexOf("/") + 1);
  return file.replace(/\.(md|txt|rst)$/, "") || key;
};

export const edgeKey = (from: string, type: string, to: string) => `${from}|${type}|${to}`;

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** Draw only what is inside the grant. */
  scoped: boolean;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  walk: SkyWalk | null;
  onWalkProgress?: (p: { step: number; steps: number; done: boolean }) => void;
  /** The star an agent's view rises from. */
  revealFrom: string | null;
  /** How bright the field stars behind the graph are: lower for an agent's view, so its own stars lead. */
  skyGain: number;
  /** Center a node. `reveal` only pans, and only when the node is out of view. */
  focus: { id: string; seq: number; reveal?: boolean } | null;
  flash: { ids: string[]; seq: number } | null;
  insets: { top: number; right: number; bottom: number; left: number };
  summary: string;
  /** Regions to bound with star-atlas borders (Mani's 1C), each in its own hue. */
  regions?: readonly { id: string; name: string; rgb: Rgb; members: readonly string[] }[];
  /** A small card beside the selected star (Mani's 4A), or null for none. */
  card?: ReactNode;
  cardLabel?: string;
}

const SKY_LAYOUT = { seed: 11, storageKey: "edgewise:sky" };
const NOTHING: { stars: SkyStar[]; links: SkyLink[] } = { stars: [], links: [] };
const NO_LAYOUT: SkyLayout = new Map();

export default function GraphCanvas(p: Props) {
  const sky = useRef<NightSkyHandle>(null);

  // Every node and edge the page has, in one fixed layout. The owner's API sends the same nodes for
  // every viewpoint, so switching viewpoints hits the cache and nothing moves. A link is sent only its
  // grant's part of the graph, so its sky is laid out from that part alone and shows no gap where
  // something hidden would sit.
  const all = useMemo(() => {
    const stars: SkyStar[] = p.nodes.map((n) => ({ id: n.id, kind: n.label, name: n.title, designation: designation(n.id) }));
    const links: SkyLink[] = p.edges.map((e) => ({ id: edgeKey(e.from, e.type, e.to), from: e.from, to: e.to, kind: e.type }));
    return { stars, links };
  }, [p.nodes, p.edges]);
  const known = useMemo(() => cachedLayout(all.stars, all.links, SKY_LAYOUT), [all]);
  const [placed, setPlaced] = useState<{ all: typeof all; layout: SkyLayout } | null>(null);
  useEffect(() => {
    if (known) return;
    let live = true;
    void layoutInWorker(all.stars, all.links, SKY_LAYOUT).then((layout) => live && setPlaced({ all, layout }));
    return () => {
      live = false;
    };
  }, [all, known]);
  const layout = known ?? (placed?.all === all ? placed.layout : null);

  const shown = useMemo(() => {
    if (!layout) return NOTHING;
    if (!p.scoped) return all;
    const inNodes = new Set(p.nodes.filter((n) => n.in_scope).map((n) => n.id));
    const inEdges = new Set(p.edges.filter((e) => e.in_scope).map((e) => edgeKey(e.from, e.type, e.to)));
    return {
      stars: all.stars.filter((s) => inNodes.has(s.id)),
      links: all.links.filter((l) => inEdges.has(l.id) && inNodes.has(l.from) && inNodes.has(l.to)),
    };
  }, [all, layout, p.scoped, p.nodes, p.edges]);

  const byId = useMemo(() => new Map(p.nodes.map((n) => [n.id, n])), [p.nodes]);

  // The view, for the overlays: the borders and the card follow the stars through pan and zoom.
  const [view, setView] = useState<SkyView | null>(null);

  // Each region's border, worked out once per layout and region from every placed star, so it bounds
  // the region's stars and keeps every other star outside.
  const atlas = useMemo((): AtlasRegion[] => {
    if (!layout || !p.regions?.length) return [];
    const ids = all.stars.map((s) => s.id).filter((id) => layout.has(id));
    const xy = new Float32Array(ids.length * 2);
    ids.forEach((id, i) => {
      const at = layout.get(id)!;
      xy[i * 2] = at.x;
      xy[i * 2 + 1] = at.y;
    });
    return p.regions.map((r) => {
      const inside = new Set(r.members);
      return { id: r.id, name: r.name, rgb: r.rgb, lines: regionOutline(xy, ids.length, (i) => inside.has(ids[i]!)) };
    });
  }, [all, layout, p.regions]);

  // Borders are a map of the whole sky: they fade out as you zoom in past 1.2 times the fitted view
  // (gone by twice it), where they would break into pieces round single stars, and step back
  // while a walk is shown.
  const fitK = useMemo(() => {
    if (!layout || !view) return 0;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const q of layout.values()) {
      x0 = Math.min(x0, q.x);
      y0 = Math.min(y0, q.y);
      x1 = Math.max(x1, q.x);
      y1 = Math.max(y1, q.y);
    }
    // The sky's own fit: the free area less its margin (8% of the shorter side and 24 px).
    const aw = Math.max(80, view.w - p.insets.left - p.insets.right);
    const ah = Math.max(80, view.h - p.insets.top - p.insets.bottom);
    const pad = Math.min(aw, ah) * 0.08 + 24;
    return Math.min((aw - pad * 2) / Math.max(1, x1 - x0), (ah - pad * 2) / Math.max(1, y1 - y0));
  }, [layout, view?.w, view?.h, p.insets.left, p.insets.right, p.insets.top, p.insets.bottom]);
  const atlasAlpha = !view || !fitK ? 1 : Math.max(0, Math.min(1, (2 - view.k / fitK) / 0.8)) * (p.walk ? 0.5 : 1);
  const shownAtlas = useMemo(() => atlas.map((r) => ({ ...r, alpha: atlasAlpha })), [atlas, atlasAlpha]);

  const at = useMemo(() => {
    if (!view || !p.selectedId || !p.card || !layout) return null;
    const q = layout.get(p.selectedId);
    if (!q) return null;
    const x = q.x * view.k + view.tx,
      y = q.y * view.k + view.ty;
    // A star panned out of view takes its card with it.
    return x < 0 || y < 0 || x > view.w || y > view.h ? null : { x, y };
  }, [view, p.selectedId, p.card, layout]);
  const closeCard = useCallback(() => p.onSelect(null), [p.onSelect]);

  useEffect(() => {
    if (p.focus) sky.current?.focus(p.focus.id, p.focus.reveal ? { reveal: true } : {});
  }, [p.focus?.seq]);

  useEffect(() => {
    if (p.flash) sky.current?.flash(p.flash.ids);
  }, [p.flash?.seq]);

  const tooltip = (hit: SkyHit) => {
    if (hit.type === "star") {
      const n = byId.get(hit.star.id);
      const label = n?.label ?? hit.star.kind;
      return (
        <div className="graph-tooltip sky-tooltip">
          <span className="tt-sub">
            <span style={{ color: starCss(label, 0.95) }}>{label}</span>
            <span>{designation(hit.star.id)}</span>
          </span>
          <span className="tt-title">{n?.title ?? hit.star.id}</span>
        </div>
      );
    }
    return (
      <div className="graph-tooltip sky-tooltip">
        <span className="tt-sub">{hit.link.kind}</span>
        <span className="tt-title">
          {designation(hit.from.id)} to {designation(hit.to.id)}
        </span>
      </div>
    );
  };

  return (
    <NightSky
      ref={sky}
      className="graph-canvas-wrap"
      stars={shown.stars}
      links={shown.links}
      layout={layout ?? NO_LAYOUT}
      kinds={STAR_KINDS}
      linkKinds={LINK_KINDS}
      seed={11}
      selected={p.selectedId}
      onSelect={p.onSelect}
      renderTooltip={tooltip}
      revealFrom={p.revealFrom}
      skyGain={p.skyGain}
      walk={p.walk}
      walkInk={INK_3C}
      onView={setView}
      onWalkProgress={p.onWalkProgress}
      insets={p.insets}
      fonts={{ display: "'Instrument Serif', Georgia, serif", mono: "'JetBrains Mono', ui-monospace, Menlo, monospace" }}
      label="Graph of the store as a night sky. Arrow keys pan, plus and minus zoom, 0 fits the graph."
      description={p.summary}
      style={{ position: "absolute", inset: 0, background: css(SKY_RGB) }}
    >
      {atlas.length > 0 && atlasAlpha > 0.01 && <AtlasBorders regions={shownAtlas} view={view} clear={{ top: p.insets.top, right: p.insets.right, bottom: p.insets.bottom }} />}
      {p.card && (
        <StarCard
          at={at}
          box={{ w: view?.w ?? 0, h: view?.h ?? 0 }}
          onClose={closeCard}
          outside={false}
          label={p.cardLabel}
          placement={{ clear: { top: p.insets.top, right: p.insets.right, bottom: p.insets.bottom } }}
          className="star-card"
        >
          {p.card}
        </StarCard>
      )}
      <div className="zoom-controls" role="group" aria-label="Zoom">
        <button type="button" className="icon-btn" onClick={() => sky.current?.zoomBy(1.3)} aria-label="Zoom in" title="Zoom in">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
        <button type="button" className="icon-btn" onClick={() => sky.current?.zoomBy(1 / 1.3)} aria-label="Zoom out" title="Zoom out">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
        <button type="button" className="icon-btn" onClick={() => sky.current?.fit(true)} aria-label="Fit the whole graph" title="Fit the whole graph">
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
    </NightSky>
  );
}
