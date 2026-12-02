import { cachedLayout, css, layoutInWorker, NightSky, SKY_RGB, type NightSkyHandle, type SkyHit, type SkyLayout, type SkyLink, type SkyStar, type SkyWalk } from "@manideep/night-sky";
import { useEffect, useMemo, useRef, useState } from "react";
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
      onWalkProgress={p.onWalkProgress}
      insets={p.insets}
      fonts={{ display: "'Instrument Serif', Georgia, serif", mono: "'JetBrains Mono', ui-monospace, Menlo, monospace" }}
      label="Graph of the store as a night sky. Arrow keys pan, plus and minus zoom, 0 fits the graph."
      description={p.summary}
      style={{ position: "absolute", inset: 0, background: css(SKY_RGB) }}
    >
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
