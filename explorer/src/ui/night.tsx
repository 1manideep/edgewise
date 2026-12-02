// The night sky in the explorer's sky slot: the night-sky package from ui/packages/night-sky, with the main
// UI's stars, lines, layout and lettering. An agent's sky holds only what its grant lets it see, nothing
// outside, not even dimmed. A walk draws itself as a constellation, call by call, and the answer's path
// is lit last.
//
// The page loads this file on its own, after the engine is ready, and the stars are placed in a worker,
// so neither the first call nor the walk ever waits for the sky.

import {
  computeLayout,
  NightSky,
  type NightSkyHandle,
  type SkyHit,
  type SkyLayout,
  type SkyLink,
  type SkyStar,
} from "@manideep/night-sky";
import { useEffect, useMemo, useRef } from "react";
import { createRoot } from "react-dom/client";
import { LINK_KINDS, STAR_KINDS, starCss } from "../../../ui/src/components/sky.ts";
import { edgeKey, skyWalk, visibleSky } from "../app/skyview.ts";
import { fmt, keyOf, plural } from "./dom.ts";
import type { LayoutRequest } from "./layout.worker.ts";
import type { MountSky, SkyEvents, SkyScene } from "./sky.ts";

const FONTS = { display: "'Instrument Serif', Georgia, serif", mono: "'JetBrains Mono', ui-monospace, Menlo, monospace" };
const SEED = 11;

/** A star's short name on the chart: the node's key, and for a doc only its file name. */
const designation = (id: string): string => {
  const key = keyOf(id);
  const file = key.slice(key.lastIndexOf("/") + 1);
  return file.replace(/\.(md|txt|rst)$/, "") || key;
};

/** Every node and edge in the store as stars and lines, whichever grant is shown. */
function chart(scene: SkyScene): { stars: SkyStar[]; links: SkyLink[] } {
  const stars: SkyStar[] = scene.nodes.map((n) => ({ id: n.id, kind: n.label, name: n.title, designation: designation(n.id) }));
  const links: SkyLink[] = scene.edges.map((e) => ({ id: edgeKey([e.from, e.type, e.to]), from: e.from, to: e.to, kind: e.type }));
  return { stars, links };
}

/** Where every star sits, worked out in a worker; on the page itself only if the worker cannot run. */
function placeStars({ stars, links }: { stars: SkyStar[]; links: SkyLink[] }): Promise<SkyLayout> {
  return new Promise((resolve) => {
    const onPage = (): void => resolve(computeLayout(stars, links, { seed: SEED, storageKey: "edgewise:explorer-sky" }));
    let worker: Worker;
    try {
      worker = new Worker(new URL("./layout.worker.ts", import.meta.url), { type: "module" });
    } catch {
      onPage();
      return;
    }
    worker.onmessage = (e: MessageEvent<SkyLayout>) => {
      worker.terminate();
      resolve(e.data);
    };
    worker.onerror = () => {
      worker.terminate();
      onPage();
    };
    worker.postMessage({ stars, links, seed: SEED } satisfies LayoutRequest);
  });
}

function ExplorerSky({ scene, events, layout }: { scene: SkyScene; events: SkyEvents; layout: SkyLayout }) {
  const sky = useRef<NightSkyHandle>(null);
  // Every node and edge in the store, in one fixed layout, so a star keeps its place whichever grant is shown.
  const all = useMemo(() => chart(scene), [scene.nodes, scene.edges]);

  const shown = useMemo(() => {
    const v = visibleSky(scene.nodes, scene.edges);
    if (!v.partial) return { ...all, revealFrom: null, gain: 1 };
    const stars = new Set(v.nodes.map((n) => n.id));
    const links = new Set(v.edges.map((e) => edgeKey([e.from, e.type, e.to])));
    return {
      stars: all.stars.filter((s) => stars.has(s.id)),
      links: all.links.filter((l) => links.has(l.id)),
      revealFrom: v.revealFrom,
      // A partial view dims the far sky, so the grant's stars rise out of the dark.
      gain: 0.5,
    };
  }, [all, scene.nodes, scene.edges]);

  const byId = useMemo(() => new Map(scene.nodes.map((n) => [n.id, n])), [scene.nodes]);
  // One walk object per walk id: the sky replays a walk whenever it gets a new one.
  const walkId = scene.walk?.id ?? null;
  const before = useRef(walkId);
  const walk = useMemo(() => (scene.walk ? skyWalk(scene.walk, scene.walk.id === before.current) : null), [walkId]);

  useEffect(() => {
    if (scene.flash?.ids.length) sky.current?.flash(scene.flash.ids);
  }, [scene.flash?.seq]);

  useEffect(() => {
    if (scene.selected) sky.current?.focus(scene.selected, { reveal: true });
  }, [scene.selected]);

  const tooltip = (hit: SkyHit) => {
    if (hit.type === "star") {
      const n = byId.get(hit.star.id);
      const label = n?.label ?? hit.star.kind;
      return (
        <div className="sky-tooltip">
          <span className="tt-sub">
            <span style={{ color: starCss(label, 0.95) }}>{label}</span>
            <span>{designation(hit.star.id)}</span>
            {scene.seen.has(hit.star.id) ? <span>shown to the agent</span> : null}
          </span>
          <span className="tt-title">{n?.title ?? hit.star.id}</span>
        </div>
      );
    }
    return (
      <div className="sky-tooltip">
        <span className="tt-sub">{hit.link.kind}</span>
        <span className="tt-title">
          {designation(hit.from.id)} to {designation(hit.to.id)}
        </span>
      </div>
    );
  };

  const description =
    `${plural(shown.stars.length, "node")} and ${plural(shown.links.length, "edge")} this agent may see` +
    (scene.seen.size ? `, ${fmt.format(scene.seen.size)} shown to it so far.` : ".");

  return (
    <NightSky
      ref={sky}
      className="sky-canvas"
      stars={shown.stars}
      links={shown.links}
      layout={layout}
      kinds={STAR_KINDS}
      linkKinds={LINK_KINDS}
      seed={SEED}
      selected={scene.selected}
      onSelect={events.select}
      renderTooltip={tooltip}
      revealFrom={shown.revealFrom}
      skyGain={shown.gain}
      walk={walk}
      insets={scene.insets}
      fonts={FONTS}
      label="The store as a night sky, as this agent sees it. Arrow keys pan, plus and minus zoom, 0 fits."
      description={description}
      style={{ position: "absolute", inset: 0, background: "var(--ink)" }}
    >
      <div className="zoom" role="group" aria-label="Zoom">
        <button type="button" className="icon" onClick={() => sky.current?.zoomBy(1.3)} aria-label="Zoom in" title="Zoom in">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
        <button type="button" className="icon" onClick={() => sky.current?.zoomBy(1 / 1.3)} aria-label="Zoom out" title="Zoom out">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M3 8h10" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
        <button type="button" className="icon" onClick={() => sky.current?.fit(true)} aria-label="Fit every star in view" title="Fit every star in view">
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

/**
 * Places the stars of the store in `scene`, then gives back the mount for the sky slot. The page keeps
 * working meanwhile; the slot stays dark until the sky is ready to rise.
 */
export async function nightSky(scene: SkyScene): Promise<MountSky> {
  const layout = await placeStars(chart(scene));
  return (host, first, events) => {
    const root = createRoot(host);
    const draw = (next: SkyScene): void => root.render(<ExplorerSky scene={next} events={events} layout={layout} />);
    draw(first);
    return { update: draw, destroy: () => root.unmount() };
  };
}

