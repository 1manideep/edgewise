import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import GraphCanvas, { edgeKey, type GraphHighlight } from "../components/GraphCanvas";
import { GraphSearch, Legend, NodePanel } from "../components/GraphParts";
import { ErrorBlock, LoadingBlock, Spinner } from "../components/ui";
import { activeGrant, api, type Agent, type GraphResponse, type SchemaResponse } from "../lib/api";
import { plural } from "../lib/format";
import { useReceipts } from "../lib/live";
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

export default function GraphScreen({ route, schema }: { route: Route; schema: SchemaResponse }) {
  const view = route.query.get("view") ?? "";
  const selected = route.query.get("node");
  const walkId = route.query.get("walk");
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

  const highlight: GraphHighlight | null = useMemo(() => {
    const w = walk.data;
    if (!w) return null;
    const walkedNodes = new Set<string>();
    const walkedEdges = new Set<string>();
    for (const st of w.steps) {
      for (const n of st.nodes) walkedNodes.add(n);
      for (const [a, t, b] of st.edges) walkedEdges.add(edgeKey(a, t, b));
    }
    const answer = w.answers[w.answers.length - 1];
    const pathNodes = new Set(answer?.nodes.map((n) => n.id) ?? []);
    const pathEdges = new Set((answer?.edges ?? []).map(([a, t, b]) => edgeKey(a, t, b)));
    return { pathNodes, pathEdges, walkedNodes, walkedEdges };
  }, [walk.data]);

  useReceipts((rows) => {
    const ids = new Set<string>();
    for (const r of rows) if (r.decision === "RESULT") for (const n of r.nodes) ids.add(n);
    if (ids.size) setFlash((f) => ({ ids: [...ids], seq: (f?.seq ?? 0) + 1 }));
  });

  const setQuery = useCallback(
    (patch: { view?: string | null; node?: string | null; walk?: string | null }, replace = true) => {
      navigate(
        graphHref({
          view: patch.view !== undefined ? patch.view : view || null,
          node: patch.node !== undefined ? patch.node : selected,
          walk: patch.walk !== undefined ? patch.walk : walkId,
        }),
        { replace },
      );
    },
    [view, selected, walkId],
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
  useLayoutEffect(() => {
    const el = toolbarRef.current;
    if (!el) return;
    const apply = () => setToolbarH(wide ? el.offsetHeight : 0);
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, [wide, hasGraph]);

  // The walk banner sits under the toolbar; the walk is fitted below it.
  useLayoutEffect(() => {
    const el = bannerRef.current;
    setBannerH(el ? el.offsetTop + el.offsetHeight + 8 : 0);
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
  // A grant that covers everything draws like the owner view: no hull, nothing faded.
  const partial = scoped && (inNodes < data.nodes.length || inEdges < data.edges.length);
  const summary = scoped
    ? `${plural(data.nodes.length, "node")} and ${plural(data.edges.length, "edge")}. Seen as ${current.name}: ${inNodes} nodes and ${inEdges} edges inside the grant, the rest faded.`
    : `${plural(data.nodes.length, "node")} and ${plural(data.edges.length, "edge")}, all visible to the owner.`;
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
        <GraphSearch nodes={data.nodes} onPick={pick} />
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
          highlight={highlight}
          focus={focus}
          flash={flash}
          rightInset={selected && wide ? 400 : 0}
          topInset={walkId ? Math.max(bannerH, toolbarH) : toolbarH}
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
                  {plural(walk.data.steps.length, "step")}
                  {answer ? `, the answer rests on ${plural(answer.nodes.length, "node")}` : ", no answer yet"}.
                </span>
                <span className="walk-key" aria-hidden="true">
                  <span className="key-path" /> answer path <span className="key-walked" /> walked
                </span>
              </>
            )}
            <span className="walk-banner-actions">
              <a className="btn btn-small" href={`/walks/${encodeURIComponent(walkId)}`}>
                Open in Walks
              </a>
              <button type="button" className="btn btn-small btn-quiet" onClick={() => setQuery({ walk: null })}>
                Clear
              </button>
            </span>
          </div>
        )}
        <Legend
          schema={schema}
          nodes={data.nodes}
          edges={data.edges}
          scoped={partial}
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
