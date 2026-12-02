// The demo: a made-up graph as a night sky, with the walk and an agent's view to try.
//
//   ?n=4000&links=15000   size of the graph
//   ?bench=1              keep the camera moving for six seconds and report frames per second

import { StrictMode, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { layoutInWorker, NightSky, type NightSkyHandle, type SkyLayout, type SkyLink, type SkyStar, type SkyWalk, type StarKind } from "../src/index.ts";
import { synthetic } from "./synthetic.ts";

const KINDS: Record<string, StarKind> = {
  hub: { kelvin: 11000, saturation: 1.2, base: 0.9, gain: 0.1, lettering: "constellation", symbol: "hexagon", twinkle: 0.2, name: "Hub" },
  person: { kelvin: 4200, saturation: 1.35, base: 0.42, gain: 0.42, symbol: "triangle", name: "Person" },
  decision: { kelvin: 16000, saturation: 1.35, base: 0.16, gain: 0.5, symbol: "diamond", name: "Decision" },
  task: { kelvin: 7200, base: 0.02, gain: 0.5, symbol: "circle", name: "Task" },
  note: { kelvin: 5400, saturation: 1.4, base: 0.1, gain: 0.45, symbol: "square", name: "Note" },
  change: { kelvin: 3300, saturation: 1.3, base: 0, gain: 0.3, symbol: "ring", name: "Change" },
};
const LINKS = {
  in: { alpha: 0.06, width: 0.6 },
  owns: { alpha: 0.08, width: 0.7, dash: [1, 3] as const },
  relates: { alpha: 0.09, width: 0.7, dash: [5, 3] as const },
  blocks: { alpha: 0.12, width: 0.9 },
  cites: { alpha: 0.09, width: 0.7, dash: [2, 2] as const },
};

const NO_STARS: SkyStar[] = [];
const NO_LINKS: SkyLink[] = [];
const EMPTY: SkyLayout = new Map();

const q = new URLSearchParams(location.search);
const N = Number(q.get("n") ?? 900);
const M = Number(q.get("links") ?? Math.round(N * 2.6));
const BENCH = q.get("bench") === "1";

declare global {
  interface Window {
    __nightSky?: Record<string, unknown>;
    /** Set once the sky has its stars, for scripts/longtasks.mjs. */
    __skyStats?: Record<string, unknown> & { stars: number; drawnAt: number };
  }
}

function Demo() {
  const sky = useRef<NightSkyHandle>(null);
  const { stars, links } = useMemo(() => synthetic(N, M), []);
  // The whole graph's layout, worked out in the package's worker; the page stays free meanwhile.
  const [layout, setLayout] = useState<SkyLayout | null>(null);
  const layoutMs = useRef(0);
  useEffect(() => {
    const t0 = performance.now();
    let alive = true;
    void layoutInWorker(stars, links, { seed: 1, storageKey: null }).then((l) => {
      layoutMs.current = performance.now() - t0;
      if (alive) setLayout(l);
    });
    return () => {
      alive = false;
    };
  }, [stars, links]);
  const [view, setView] = useState<"all" | "agent">("all");
  const [walk, setWalk] = useState<SkyWalk | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [stats, setStats] = useState("");

  // A made-up agent that sees the clusters of two hubs.
  const agentSet = useMemo(() => {
    const seen = new Set(["hub-0", "hub-3"]);
    for (const l of links) if (l.kind === "in" && (l.to === "hub-0" || l.to === "hub-3")) seen.add(l.from);
    return seen;
  }, [links]);
  const shownStars = useMemo(() => (view === "agent" ? stars.filter((s) => agentSet.has(s.id)) : stars), [view, stars, agentSet]);
  const shownLinks = useMemo(() => (view === "agent" ? links.filter((l) => agentSet.has(l.from) && agentSet.has(l.to)) : links), [view, links, agentSet]);

  const playWalk = () => {
    // A short walk out from the first hub, following links, one step every half second or so.
    const adj = new Map<string, typeof links>();
    for (const l of shownLinks) {
      adj.set(l.from, [...(adj.get(l.from) ?? []), l]);
      adj.set(l.to, [...(adj.get(l.to) ?? []), l]);
    }
    let at = shownStars.find((s) => s.kind === "hub")!.id;
    const steps: SkyWalk["steps"][number][] = [{ at: 0, stars: [at], links: [] }];
    const path: string[] = [];
    const seen = new Set([at]);
    for (let i = 1; i < 7; i++) {
      const next = (adj.get(at) ?? []).find((l) => !seen.has(l.from === at ? l.to : l.from) && l.kind !== "in") ?? (adj.get(at) ?? []).find((l) => !seen.has(l.from === at ? l.to : l.from));
      if (!next) break;
      at = next.from === at ? next.to : next.from;
      seen.add(at);
      steps.push({ at: i * 900, stars: [at], links: [next.id] });
      if (i % 2) path.push(next.id);
    }
    setWalk({ id: `walk-${Date.now()}`, steps, path, speed: 1 });
    sky.current?.frame([...seen]);
  };

  // For scripts/longtasks.mjs: when the stars are up, and what the layout took.
  useEffect(() => {
    const id = window.setInterval(() => {
      const s = sky.current?.stats();
      if (!s?.stars || s.fps === 0) return;
      window.__skyStats = { ...s, drawnAt: performance.now(), layoutMs: layoutMs.current };
      window.clearInterval(id);
    }, 16);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    const id = window.setInterval(() => {
      const s = sky.current?.stats();
      if (s) setStats(`${s.fps} fps  ${s.frameMs.toFixed(2)} ms cpu\n${s.stars} stars  ${s.links} links  ${s.fieldStars} field\nlayout ${layoutMs.current.toFixed(0)} ms\n${s.renderer}`);
    }, 500);
    return () => window.clearInterval(id);
  }, []);

  // The speed test: wait for the opening, then keep the camera moving and sample once a second.
  useEffect(() => {
    if (!BENCH) return;
    const samples: number[] = [];
    let n = 0;
    const move = window.setInterval(() => {
      const s = sky.current;
      if (!s) return;
      n += 1;
      if (n % 3 === 0) s.zoomBy(n % 6 === 0 ? 0.7 : 1.45);
      else s.focus(stars[(n * 997) % stars.length]!.id, { zoom: 1.6 + (n % 4) * 0.5 });
    }, 300);
    const start = window.setTimeout(() => {
      const sample = window.setInterval(() => samples.push(sky.current?.stats().fps ?? 0), 1000);
      window.setTimeout(() => {
        window.clearInterval(sample);
        window.clearInterval(move);
        const st = sky.current?.stats();
        window.__nightSky = { samples, min: Math.min(...samples), mean: samples.reduce((a, b) => a + b, 0) / samples.length, layoutMs: layoutMs.current, ...st };
      }, 6200);
    }, 3800);
    return () => {
      window.clearTimeout(start);
      window.clearInterval(move);
    };
  }, [stars]);

  return (
    <>
      <NightSky
        ref={sky}
        style={{ position: "fixed", inset: 0 }}
        stars={layout ? shownStars : NO_STARS}
        links={layout ? shownLinks : NO_LINKS}
        layout={layout ?? EMPTY}
        kinds={KINDS}
        linkKinds={LINKS}
        revealFrom={view === "agent" ? "hub-0" : null}
        skyGain={view === "agent" ? 0.5 : 1}
        selected={selected}
        onSelect={setSelected}
        walk={walk}
        insets={{ top: 120 }}
        description={`${shownStars.length} stars and ${shownLinks.length} links.`}
      />
      <div className="panel">
        <h1>Night sky</h1>
        <p>A made-up graph of {N.toLocaleString()} stars. Drag to pan, scroll to zoom, click a star.</p>
        <div className="row" role="group" aria-label="View">
          {(["all", "agent"] as const).map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => { setWalk(null); setView(v); }}>
              {v === "all" ? "Whole sky" : "One agent"}
            </button>
          ))}
          <button type="button" onClick={playWalk}>Walk</button>
          <button type="button" onClick={() => sky.current?.fit()}>Fit</button>
        </div>
      </div>
      <div className="stats" aria-live="off">{stats}</div>
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Demo />
  </StrictMode>,
);
