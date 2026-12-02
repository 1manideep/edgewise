import { regionColor, type SkyRegion, type SkyWalk } from "@manideep/night-sky";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import GraphCanvas, { edgeKey } from "../components/GraphCanvas";
import { GraphSearch, Legend, NodePanel } from "../components/GraphParts";
import { ErrorBlock, LoadingBlock, Spinner } from "../components/ui";
import { activeGrant, api, type Agent, type GraphResponse, type SchemaResponse } from "../lib/api";
import { plural } from "../lib/format";
import { useReceipts } from "../lib/live";
import { visibleSky } from "../lib/skyView";
import { graphHref, navigate, type Route } from "../lib/router";
import { useFetch } from "../lib/useFetch";
import { useMedia } from "../lib/useMedia";

interface Viewpoint {
  value: string; // "" for the owner, an agent name, or "scope:<id>"
  name: string; // how the panel talks about it
  scope: string | null;
  disabled?: boolean;
}

function viewpoints(agents: Agent[], schema: SchemaResponse): { agents: Viewpoint[]; scopes: Viewpoint[] } {
  const held = new Set<string>();
  const forAgents = agents.map((a) => {
    const g = activeGrant(a);
    if (g) held.add(g.scope);
    return { value: a.name, name: a.name, scope: g?.scope ?? null, disabled: !g };
  });
  const scopes = schema.scopes
    .filter((s) => !held.has(s.id))
    .map((s) => ({ value: `scope:${s.id}`, name: `the ${s.id} scope`, scope: s.id }));
  return { agents: forAgents, scopes };
}

const SPEEDS = [1, 2, 4];

export default function GraphScreen({ route, schema }: { route: Route; schema: SchemaResponse }) {
  const view = route.query.get("view") ?? "";
  const selected = route.query.get("node");
  const walkId = route.query.get("walk");
  const speedParam = Number(route.query.get("speed") ?? 1);
  const speed = SPEEDS.includes(speedParam) ? speedParam : 1;
  const speedId = useId();
  const [replay, setReplay] = useState(0);
  const [progress, setProgress] = useState<{ step: number; steps: number; done: boolean } | null>(null);
  const wide = useMedia("(min-width: 900px)");
  const [legendOpen, setLegendOpen] = useState(() => window.matchMedia("(min-width: 900px)").matches);
  const [focus, setFocus] = useState<{ id: string; seq: number; reveal?: boolean } | null>(null);
  const [flash, setFlash] = useState<{ ids: string[]; seq: number } | null>(null);
  const selectId = useId();
  const bannerRef = useRef<HTMLDivElement>(null);
  const [bannerH, setBannerH] = useState(0);
  const toolbarRef = useRef<HTMLDivElement>(null);
  // On wide screens the toolbar floats over the top of the graph; the graph is fitted below it.
  const [toolbarH, setToolbarH] = useState(() => (window.matchMedia("(min-width: 900px)").matches ? 104 : 0));

  const agents = useFetch((s) => api.agents(s), "agents");
  const vps = useMemo(
    () => (agents.data ? viewpoints(agents.data.agents, schema) : { agents: [], scopes: [] }),
    [agents.data, schema],
  );
  const current: Viewpoint = useMemo(() => {
    if (!view) return { value: "", name: "The owner", scope: null };
    const found = [...vps.agents, ...vps.scopes].find((v) => v.value === view);
    if (found) return found;
    if (view.startsWith("scope:")) return { value: view, name: `the ${view.slice(6)} scope`, scope: view.slice(6) };
    return { value: view, name: view, scope: null, disabled: true };
  }, [view, vps]);
  const scope = current.disabled ? null : current.scope;
  const waitingForAgents = Boolean(view) && !view.startsWith("scope:") && agents.status === "loading";

  const graph = useFetch((s) => api.graph(waitingForAgents ? null : scope, s), waitingForAgents ? "wait" : scope ?? "owner");
  // Keep the last graph on screen while another viewpoint loads, so nodes do not jump.
  const [shown, setShown] = useState<{ data: GraphResponse; scope: string | null } | null>(null);
  useEffect(() => {
    if (graph.status === "ready" && !waitingForAgents) setShown({ data: graph.data, scope });
  }, [graph.status, graph.data, scope, waitingForAgents]);

  const walk = useFetch((s) => (walkId ? api.session(walkId, s) : Promise.resolve(null)), walkId ?? "none");

  // Showing a walk switches to the viewpoint of the agent that walked it.
  useEffect(() => {
    const w = walk.data;
    if (!w || !agents.data) return;
    if (view !== w.agent && agents.data.agents.some((a) => a.name === w.agent)) {
      navigate(graphHref({ view: w.agent, walk: walkId, node: selected }), { replace: true });
    }
  }, [walk.data, agents.data]);

  // A walk replays on the sky at the pace it really happened (divided by the speed), each step drawing
  // its lines from the star already lit; the answer's path lights last.
  const skyWalk: SkyWalk | null = useMemo(() => {
    const w = walk.data;
    if (!w) return null;
    const steps = w.steps.map((st, i) => {
      const at = Date.parse(st.at);
      return {
        at: Number.isFinite(at) ? at : i * 1000,
        stars: st.nodes,
        links: st.edges.map(([a, t, b]) => edgeKey(a, t, b)),
      };
    });
    const answer = w.answers[w.answers.length - 1];
    const path = (answer?.edges ?? []).map(([a, t, b]) => edgeKey(a, t, b));
    return { id: `${w.id}:${replay}`, steps, path, speed };
  }, [walk.data, replay, speed]);
  useEffect(() => setProgress(null), [walkId]);

  // Each agent's grant, so the owner's view can show it as a nebula in the agent's colour.
  const grantList = useMemo(
    () => (scope === null && !view ? vps.agents.filter((v) => !v.disabled && v.scope) : []),
    [scope, view, vps],
  );
  const grantKey = grantList.map((v) => `${v.name}=${v.scope}`).join(",");
  const grants = useFetch(
    (s) =>
      Promise.all(
        grantList.map(async (v) => ({
          name: v.name,
          ids: (await api.graph(v.scope, s)).nodes.filter((n) => n.in_scope).map((n) => n.id),
        })),
      ),
    grantKey || "none",
  );

  useReceipts((rows) => {
    const ids = new Set<string>();
    for (const r of rows) if (r.decision === "RESULT") for (const n of r.nodes) ids.add(n);
    if (ids.size) setFlash((f) => ({ ids: [...ids], seq: (f?.seq ?? 0) + 1 }));
  });

  const setQuery = useCallback(
    (patch: { view?: string | null; node?: string | null; walk?: string | null; speed?: number | null }, replace = true) => {
      navigate(
        graphHref({
          view: patch.view !== undefined ? patch.view : view || null,
          node: patch.node !== undefined ? patch.node : selected,
          walk: patch.walk !== undefined ? patch.walk : walkId,
          speed: patch.speed !== undefined ? patch.speed : speed,
        }),
        { replace },
      );
    },
    [view, selected, walkId, speed],
  );

  const onSelect = useCallback((id: string | null) => setQuery({ node: id }), [setQuery]);
  const pick = useCallback(
    (id: string) => {
      setQuery({ node: id });
      setFocus((f) => ({ id, seq: (f?.seq ?? 0) + 1 }));
    },
    [setQuery],
  );

  const hasGraph = shown !== null;
  // The legend is a strip along the bottom; the sky is fitted above it, so it never covers a star.
  const legendRef = useRef<HTMLElement>(null);
  const [legendH, setLegendH] = useState(0);
  useLayoutEffect(() => {
    const el = legendRef.current;
    if (!el) return;
    const apply = () => setLegendH(el.offsetHeight);
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasGraph]);
  useLayoutEffect(() => {
    const el = toolbarRef.current;
    if (!el) return;
    const apply = () => setToolbarH(wide ? el.offsetHeight : 0);
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [wide, hasGraph]);

  // The walk banner sits over the top of the sky; the walk is fitted below it. Measured from the top of
  // the stage, which on a phone sits below the toolbar.
  useLayoutEffect(() => {
    const el = bannerRef.current;
    const stage = el?.closest(".graph-stage");
    if (!el || !stage) {
      setBannerH(0);
      return;
    }
    const apply = () => setBannerH(Math.max(0, el.getBoundingClientRect().bottom - stage.getBoundingClientRect().top + 8));
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [walk.data, walkId, wide, shown, toolbarH]);

  // A node named in the URL gets centered once the graph is on screen.
  const centeredFromUrl = useRef(false);
  useEffect(() => {
    if (centeredFromUrl.current || !shown) return;
    centeredFromUrl.current = true;
    if (selected && !walkId) setFocus({ id: selected, seq: 1, reveal: true });
  }, [shown, selected, walkId]);

  if (!shown && graph.status === "error") {
    return <ErrorBlock error={graph.error} onRetry={graph.reload} what="the graph" />;
  }
  if (!shown) return <LoadingBlock label="Loading the graph" />;

  const { data } = shown;
  const scoped = shown.scope !== null;
  const nodeTitle = selected ? (data.nodes.find((n) => n.id === selected)?.title ?? selected) : "";
  const inNodes = data.nodes.filter((n) => n.in_scope).length;
  const inEdges = data.edges.filter((e) => e.in_scope).length;
  // A grant that covers everything draws like the owner view.
  const partial = scoped && (inNodes < data.nodes.length || inEdges < data.edges.length);
  const sky = partial ? visibleSky(data) : { nodes: data.nodes, edges: data.edges, revealFrom: null };
  const regions: SkyRegion[] = partial
    ? [{ id: current.value, color: regionColor(current.value), stars: sky.nodes.map((n) => n.id) }]
    : (grants.data ?? [])
        .filter((g) => g.ids.length > 0 && g.ids.length < data.nodes.length)
        .map((g) => ({
          id: g.name,
          color: regionColor(g.name),
          stars: g.ids,
          // A grant that reaches most of the sky is a fainter glow, so the stars still lead.
          intensity: Math.max(0.35, Math.min(1, 1.25 - g.ids.length / data.nodes.length)),
        }));
  const summary = partial
    ? `Seen as ${current.name}: ${plural(inNodes, "node")} and ${plural(inEdges, "edge")} inside the grant. Nothing outside it is drawn.`
    : `${plural(data.nodes.length, "node")} and ${plural(data.edges.length, "edge")}, all visible ${scoped ? `to ${current.name}` : "to the owner"}.`;
  const switching = graph.status === "loading" || (shown.scope ?? null) !== (scope ?? null);
  const answer = walk.data?.answers[walk.data.answers.length - 1];

  return (
    <div
      className={`graph-screen ${selected ? "has-panel" : ""}`}
      style={{ "--toolbar-h": `${toolbarH}px` } as CSSProperties}
    >
      <h1 className="sr-only">Graph</h1>
      <div className="graph-toolbar" ref={toolbarRef}>
        <div className="field viewpoint">
          <label htmlFor={selectId} className="eyebrow">
            Seen as
          </label>
          <select
            id={selectId}
            className="select select-title"
            value={current.value}
            onChange={(e) => setQuery({ view: e.target.value || null }, false)}
          >
            <option value="">Owner (everything)</option>
            {vps.agents.length > 0 && (
              <optgroup label="Agents">
                {vps.agents.map((v) => (
                  <option key={v.value} value={v.value} disabled={v.disabled}>
                    {v.name} {v.scope ? `(${v.scope} scope)` : "(no active grant)"}
                  </option>
                ))}
              </optgroup>
            )}
            {vps.scopes.length > 0 && (
              <optgroup label="Scopes no agent holds">
                {vps.scopes.map((v) => (
                  <option key={v.value} value={v.value}>
                    {v.scope}
                  </option>
                ))}
              </optgroup>
            )}
            {current.disabled && current.value && <option value={current.value}>{current.value} (unknown)</option>}
          </select>
        </div>
        <GraphSearch nodes={sky.nodes} onPick={pick} />
        <p className="graph-count muted small" aria-live="polite">
          {switching ? (
            <Spinner label="Loading viewpoint" />
          ) : scoped ? (
            <>
              <strong>{inNodes}</strong> of {data.nodes.length} nodes, <strong>{inEdges}</strong> of {data.edges.length}{" "}
              edges inside the grant
            </>
          ) : (
            <>
              {data.nodes.length} nodes, {data.edges.length} edges
            </>
          )}
        </p>
        {graph.status === "error" && shown && (
          <p className="small" role="alert" style={{ color: "var(--critical)" }}>
            {graph.error.message}
          </p>
        )}
        {current.disabled && current.value && !waitingForAgents && (
          <p className="small" role="alert" style={{ color: "var(--serious)" }}>
            {current.value} has no active grant here. Showing everything.
          </p>
        )}
      </div>

      <div className="graph-body">
      <div className="graph-stage">
        <GraphCanvas
          nodes={data.nodes}
          edges={data.edges}
          scoped={partial}
          selectedId={selected}
          onSelect={onSelect}
          walk={skyWalk}
          onWalkProgress={setProgress}
          regions={regions}
          revealFrom={sky.revealFrom}
          skyGain={partial ? 0.5 : 1}
          focus={focus}
          flash={flash}
          insets={{
            top: walkId ? Math.max(bannerH, toolbarH) : toolbarH,
            right: selected && wide ? 400 : 0,
            bottom: legendH + 16,
            left: 0,
          }}
          summary={summary}
        />
        {walkId && (
          <div className="walk-banner" role="status" ref={bannerRef}>
            {walk.status === "loading" && <Spinner label="Loading the walk" />}
            {walk.status === "error" && <span>Could not load walk {walkId.slice(0, 8)}: {walk.error.message}</span>}
            {walk.data && (
              <>
                <span className="walk-banner-text">
                  Walk <span className="mono">{walk.data.id.slice(0, 8)}</span> by <strong>{walk.data.agent}</strong>:{" "}
                  {progress && !progress.done
                    ? `step ${progress.step} of ${progress.steps}`
                    : plural(walk.data.steps.length, "step")}
                  {answer ? `, the answer rests on ${plural(answer.nodes.length, "node")}` : ", no answer yet"}.
                </span>
                <span className="walk-key" aria-hidden="true">
                  <span className="key-path" /> answer path <span className="key-walked" /> walked
                </span>
              </>
            )}
            <span className="walk-banner-actions">
              {walk.data && (
                <>
                  <label htmlFor={speedId} className="sr-only">
                    Replay speed
                  </label>
                  <select
                    id={speedId}
                    className="select select-small"
                    value={speed}
                    onChange={(e) => {
                      setQuery({ speed: Number(e.target.value) });
                      setReplay((r) => r + 1);
                    }}
                  >
                    {SPEEDS.map((x) => (
                      <option key={x} value={x}>
                        {x}x
                      </option>
                    ))}
                  </select>
                  <button type="button" className="btn btn-small" onClick={() => setReplay((r) => r + 1)}>
                    Replay
                  </button>
                </>
              )}
              <a className="btn btn-small" href={`/walks/${encodeURIComponent(walkId)}`}>
                Open in Walks
              </a>
              <button type="button" className="btn btn-small btn-quiet" onClick={() => setQuery({ walk: null, speed: null })}>
                Clear
              </button>
            </span>
          </div>
        )}
        <Legend
          ref={legendRef}
          schema={schema}
          nodes={sky.nodes}
          edges={sky.edges}
          open={legendOpen}
          onToggle={() => setLegendOpen((o) => !o)}
        />
      </div>

      {selected && (
        <NodePanel
          key={selected}
          nodeId={selected}
          title={nodeTitle}
          scope={shown.scope}
          viewName={current.name}
          onClose={() => onSelect(null)}
          onPick={pick}
        />
      )}
      </div>
    </div>
  );
}
