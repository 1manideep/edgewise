// The demo: a made-up graph as a night sky, with the walk, regions and an agent's view to try.
//
//   ?n=4000&links=15000   size of the graph
//   ?bench=1              keep the camera moving for six seconds and report frames per second

import { StrictMode, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { computeLayout, NightSky, regionColor, type NightSkyHandle, type SkyRegion, type SkyWalk, type StarKind } from "../src/index.ts";
import { synthetic } from "./synthetic.ts";

const KINDS: Record<string, StarKind> = {
  hub: { kelvin: 11000, saturation: 1.5, base: 0.75, gain: 0.25, spikes: true, lettering: "constellation", symbol: "hexagon", twinkle: 0.2, name: "Hub" },
  person: { kelvin: 4200, saturation: 1.7, base: 0.4, gain: 0.5, symbol: "triangle", name: "Person" },
  decision: { kelvin: 16000, saturation: 1.6, base: 0.2, gain: 0.6, symbol: "diamond", name: "Decision" },
  task: { kelvin: 7200, base: 0.12, gain: 0.7, symbol: "circle", name: "Task" },
  note: { kelvin: 5400, saturation: 1.8, base: 0.12, gain: 0.6, symbol: "square", name: "Note" },
  change: { kelvin: 3300, saturation: 1.6, base: 0.06, gain: 0.45, symbol: "ring", name: "Change" },
};
const LINKS = {
  in: { alpha: 0.11, width: 0.7 },
  owns: { alpha: 0.16, width: 0.8, dash: [1, 3] as const },
  relates: { alpha: 0.18, width: 0.8, dash: [5, 3] as const },
  blocks: { alpha: 0.26, width: 1.2 },
  cites: { alpha: 0.18, width: 0.8, dash: [2, 2] as const },
};

const q = new URLSearchParams(location.search);
const N = Number(q.get("n") ?? 900);
const M = Number(q.get("links") ?? Math.round(N * 2.6));
const BENCH = q.get("bench") === "1";

declare global {
  interface Window {
    __nightSky?: Record<string, unknown>;
  }
}

function Demo() {
  const sky = useRef<NightSkyHandle>(null);
  const { stars, links } = useMemo(() => synthetic(N, M), []);
  const t0 = performance.now();
  const layout = useMemo(() => computeLayout(stars, links, { seed: 1, storageKey: null }), [stars, links]);
  const layoutMs = useRef(performance.now() - t0);
  const [view, setView] = useState<"all" | "regions" | "agent">("all");
  const [walk, setWalk] = useState<SkyWalk | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [stats, setStats] = useState("");

  // Two made-up agents: each sees the clusters of two hubs.
  const regions = useMemo(() => {
    const byHub = new Map<string, Set<string>>();
    for (const l of links) if (l.kind === "in") byHub.set(l.to, (byHub.get(l.to) ?? new Set([l.to])).add(l.from));
    const pick = (hubs: string[]) => [...new Set(hubs.flatMap((h) => [...(byHub.get(h) ?? [])]))];
    return [
      { id: "quinn", color: regionColor("quinn"), stars: pick(["hub-0", "hub-3"]) },
      { id: "mira", color: regionColor("mira"), stars: pick(["hub-1", "hub-2"]) },
    ] satisfies SkyRegion[];
  }, [links]);
  const agent = regions[0]!;
  const agentSet = useMemo(() => new Set(agent.stars), [agent]);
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
        stars={shownStars}
        links={shownLinks}
        layout={layout}
        kinds={KINDS}
        linkKinds={LINKS}
        regions={view === "regions" ? regions : view === "agent" ? [agent] : undefined}
        revealFrom={view === "agent" ? "hub-0" : null}
        skyGain={view === "agent" ? 0.32 : 1}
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
          {(["all", "regions", "agent"] as const).map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => { setWalk(null); setView(v); }}>
              {v === "all" ? "Whole sky" : v === "regions" ? "Regions" : "One agent"}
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
