import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type Ref } from "react";
import { api, type GraphEdge, type GraphNode, type NodeEdge, type SchemaResponse } from "../lib/api";
import { keyOf, plural, propText } from "../lib/format";
import { useFetch } from "../lib/useFetch";
import { EDGE_STYLES, edgeStyle, LABEL_ORDER, labelStyle, shapeSvgPath } from "../lib/visual";
import { LINE_CSS, starCss, starKind } from "./sky";
import { ErrorBlock, LabelBadge, LabelIcon, Spinner, StatusTag } from "./ui";

// ---------------------------------------------------------------------------------------------------
// Legend: a star atlas key in one slim line along the bottom of the sky. Each kind of star with its
// colour, chart symbol and count, then the kinds of line in a small panel that opens above it. The
// sky is fitted above the strip, so it never covers a star. Counts are what this viewpoint can see.

function StarGlyph({ label }: { label: string }) {
  const kind = starKind(label);
  const st = labelStyle(label);
  const size = Math.round(4 + (kind.base ?? 0.2) * 5);
  return (
    <span className={`star-swatch ${kind.spikes ? "has-spikes" : ""}`} aria-hidden="true" style={{ "--star": starCss(label), "--size": `${size}px` } as CSSProperties}>
      <svg width="18" height="18" viewBox="0 0 18 18" className="star-symbol">
        <path d={shapeSvgPath(st.shape, 9, 9, 7)} fill="none" stroke="currentColor" strokeWidth="0.8" />
      </svg>
    </span>
  );
}

function EdgeSample({ type }: { type: string }) {
  const st = edgeStyle(type);
  const alpha = Math.min(1, 0.45 + st.alpha);
  return (
    <svg width="34" height="10" viewBox="0 0 34 10" aria-hidden="true">
      <line
        x1="1"
        y1="5"
        x2={st.arrow ? 27 : 33}
        y2="5"
        stroke={LINE_CSS}
        strokeOpacity={alpha}
        strokeWidth={Math.max(1, st.width * 0.8)}
        strokeDasharray={st.dash.join(" ") || undefined}
      />
      {st.arrow && <path d="M33 5 27 1.8V8.2Z" fill={LINE_CSS} fillOpacity={alpha} />}
    </svg>
  );
}

export function Legend({
  schema,
  nodes,
  edges,
  open,
  onToggle,
  ref,
}: {
  schema: SchemaResponse;
  /** What is drawn: in an agent's view, only what its grant reaches. */
  nodes: GraphNode[];
  edges: GraphEdge[];
  open: boolean;
  onToggle: () => void;
  ref?: Ref<HTMLElement>;
}) {
  const panelId = useId();
  const linesId = useId();
  const [lines, setLines] = useState(false);
  const linesRef = useRef<HTMLDivElement>(null);
  const counts = useMemo(() => {
    const byLabel = new Map<string, number>();
    for (const n of nodes) byLabel.set(n.label, (byLabel.get(n.label) ?? 0) + 1);
    const byType = new Map<string, number>();
    for (const e of edges) byType.set(e.type, (byType.get(e.type) ?? 0) + 1);
    return { byLabel, byType };
  }, [nodes, edges]);

  // The lines panel closes on Escape or a click anywhere else.
  useEffect(() => {
    if (!lines) return;
    const away = (e: PointerEvent) => {
      if (!linesRef.current?.contains(e.target as Node)) setLines(false);
    };
    const esc = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") setLines(false);
    };
    window.addEventListener("pointerdown", away);
    window.addEventListener("keydown", esc);
    return () => {
      window.removeEventListener("pointerdown", away);
      window.removeEventListener("keydown", esc);
    };
  }, [lines]);

  const labels = [
    ...LABEL_ORDER.filter((l) => l in schema.labels),
    ...Object.keys(schema.labels).filter((l) => !LABEL_ORDER.includes(l)),
  ].filter((l) => counts.byLabel.has(l));
  const types = [
    ...Object.keys(EDGE_STYLES).filter((t) => t in schema.relationships),
    ...Object.keys(schema.relationships).filter((t) => !(t in EDGE_STYLES)),
  ].filter((t) => counts.byType.has(t));

  return (
    <section className={`legend ${open ? "is-open" : ""}`} aria-label="Legend" ref={ref}>
      <button type="button" className="legend-toggle legend-main" aria-expanded={open} aria-controls={panelId} onClick={onToggle}>
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" className="chev">
          <path d="M3 4.5 6 7.5 9 4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
        Legend
      </button>
      <div id={panelId} className="legend-body" hidden={!open}>
        <ul className="legend-stars">
          {labels.map((l) => (
            <li key={l}>
              <StarGlyph label={l} />
              <span className="legend-name">{labelStyle(l).plural}</span>
              <span className="legend-count">{counts.byLabel.get(l)}</span>
            </li>
          ))}
        </ul>
        <p className="legend-note">Brighter stars have more edges</p>
        <div className="legend-lines-wrap" ref={linesRef}>
          <button
            type="button"
            className="legend-toggle legend-lines"
            aria-expanded={lines}
            aria-controls={linesId}
            onClick={() => setLines((v) => !v)}
          >
            Lines <span className="count">{types.length}</span>
            <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" className="chev">
              <path d="M3 7.5 6 4.5 9 7.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
          <ul id={linesId} className="legend-lines-list" hidden={!lines}>
            {types.map((t) => (
              <li key={t}>
                <EdgeSample type={t} />
                <span className="legend-name mono">{t}</span>
                <span className="legend-count">{counts.byType.get(t)}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------------------------------
// Search: a combobox that finds a node by its title and focuses it.

export function GraphSearch({ nodes, onPick }: { nodes: GraphNode[]; onPick: (id: string) => void }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const inputId = useId();
  const matches = useMemo(() => {
    const s = q.trim().toLowerCase();
    if (!s) return [];
    const starts: GraphNode[] = [];
    const contains: GraphNode[] = [];
    for (const n of nodes) {
      const t = n.title.toLowerCase();
      const k = keyOf(n.id).toLowerCase();
      if (k.startsWith(s) || t.startsWith(s)) starts.push(n);
      else if (t.includes(s) || n.id.toLowerCase().includes(s)) contains.push(n);
    }
    return [...starts, ...contains].slice(0, 8);
  }, [q, nodes]);

  useEffect(() => setActive(0), [q]);

  const pick = (n: GraphNode | undefined) => {
    if (!n) return;
    onPick(n.id);
    setOpen(false);
  };

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(a + 1, Math.max(0, matches.length - 1)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      pick(matches[active]);
    } else if (e.key === "Escape") {
      if (open) {
        e.stopPropagation();
        setOpen(false);
      } else setQ("");
    }
  };

  const showList = open && q.trim().length > 0;
  return (
    <div className="graph-search">
      <label htmlFor={inputId} className="sr-only">
        Find a node by title
      </label>
      <svg className="search-icon" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <path d="m10.5 10.5 3.2 3.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
      <input
        id={inputId}
        type="search"
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && matches[active] ? `${listId}-${active}` : undefined}
        placeholder="Find a node"
        autoComplete="off"
        spellCheck={false}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => window.setTimeout(() => setOpen(false), 120)}
        onKeyDown={onKey}
      />
      {showList && (
        <ul id={listId} role="listbox" className="search-list" aria-label="Matching nodes">
          {matches.length === 0 && (
            <li className="search-empty" role="option" aria-selected={false} aria-disabled="true">
              No node matches.
            </li>
          )}
          {matches.map((n, i) => (
            <li
              key={n.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              className={i === active ? "is-active" : ""}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(n);
              }}
              onMouseEnter={() => setActive(i)}
            >
              <LabelIcon label={n.label} size={12} faded={!n.in_scope} />
              <span className="search-title">{n.title}</span>
              {!n.in_scope && <span className="search-out">outside grant</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------------
// Node panel: what the selected viewpoint can see of one node.

const LONG = 220;

function PropValue({ value }: { value: unknown }) {
  const text = propText(value);
  const [all, setAll] = useState(false);
  if (text.length <= LONG) return <dd>{text}</dd>;
  return (
    <dd>
      <span className="prop-long">{all ? text : `${text.slice(0, LONG).trimEnd()}...`}</span>
      <button type="button" className="link-btn" onClick={() => setAll((a) => !a)} aria-expanded={all}>
        {all ? "Show less" : "Show all"}
      </button>
    </dd>
  );
}

function EdgeRow({ e, onPick }: { e: NodeEdge; onPick: (id: string) => void }) {
  return (
    <li className={e.in_scope ? "" : "is-out"}>
      <span className="edge-dir" title={e.direction === "out" ? "Outgoing" : "Incoming"}>
        <span aria-hidden="true">{e.direction === "out" ? "→" : "←"}</span>
        <span className="sr-only">{e.direction === "out" ? "Outgoing" : "Incoming"}</span>
      </span>
      <button type="button" className="edge-target" onClick={() => onPick(e.id)}>
        <LabelIcon label={e.id.split(":")[0] ?? ""} size={11} faded={!e.in_scope} />
        <span className="edge-title">{e.title}</span>
      </button>
      {!e.in_scope && (
        <span className="out-tag" title="This grant cannot follow this edge">
          <svg width="11" height="11" viewBox="0 0 16 16" aria-hidden="true">
            <rect x="3.5" y="7" width="9" height="6.5" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7" fill="none" stroke="currentColor" strokeWidth="1.5" />
          </svg>
          outside grant
        </span>
      )}
    </li>
  );
}

export function NodePanel({
  nodeId,
  title,
  scope,
  viewName,
  onClose,
  onPick,
}: {
  nodeId: string;
  title: string;
  scope: string | null;
  viewName: string;
  onClose: () => void;
  onPick: (id: string) => void;
}) {
  const data = useFetch((s) => api.node(nodeId, scope, s), `${nodeId}|${scope ?? ""}`);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const titleId = useId();
  const node = data.data;
  const label = node?.label ?? nodeId.split(":")[0] ?? "";

  const groups = useMemo(() => {
    const m = new Map<string, NodeEdge[]>();
    for (const e of node?.edges ?? []) {
      const arr = m.get(e.type);
      if (arr) arr.push(e);
      else m.set(e.type, [e]);
    }
    for (const arr of m.values()) arr.sort((a, b) => Number(b.in_scope) - Number(a.in_scope));
    return [...m.entries()].sort((a, b) => {
      const ai = a[1].some((e) => e.in_scope) ? 0 : 1;
      const bi = b[1].some((e) => e.in_scope) ? 0 : 1;
      return ai - bi || a[0].localeCompare(b[0]);
    });
  }, [node]);

  const inScopeEdges = node ? node.edges.filter((e) => e.in_scope).length : 0;

  return (
    <aside
      className="node-panel"
      aria-labelledby={titleId}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
    >
      <div className="panel-head">
        <div className="panel-head-text">
          <LabelBadge label={label} />
          <h2 id={titleId} ref={headingRef} tabIndex={-1}>
            {title}
          </h2>
          <p className="muted small mono">{nodeId}</p>
        </div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Close node details" title="Close">
          <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
          </svg>
        </button>
      </div>

      {data.status === "loading" && !node && (
        <div className="panel-pad">
          <Spinner label="Loading node" />
        </div>
      )}
      {data.status === "error" && !node && <ErrorBlock error={data.error} onRetry={data.reload} what="this node" />}

      {node && (
        <div className="panel-body">
          {!node.in_scope ? (
            <div className="notice notice-out">
              <StatusTag tone="serious">Outside this grant</StatusTag>
              <p>
                {viewName} cannot see {label} nodes. To that agent, this node and its {plural(node.edges.length, "edge")} do
                not exist.
              </p>
            </div>
          ) : (
            scope && (
              <p className="muted small">
                Seen as {viewName}: {plural(Object.keys(node.props).length, "property", "properties")},{" "}
                {inScopeEdges} of {plural(node.edges.length, "edge")} it can follow.
              </p>
            )
          )}

          {node.in_scope && (
            <section aria-label="Visible properties">
              <h3 className="eyebrow">Visible properties</h3>
              {Object.keys(node.props).length === 0 ? (
                <p className="muted">None.</p>
              ) : (
                <dl className="props">
                  {Object.entries(node.props).map(([k, v]) => (
                    <div key={k} className="prop">
                      <dt className="mono">{k}</dt>
                      <PropValue value={v} />
                    </div>
                  ))}
                </dl>
              )}
            </section>
          )}

          <section aria-label="Hidden properties">
            <h3 className="eyebrow">Hidden by this grant</h3>
            {node.hidden_props.length === 0 ? (
              <p className="muted">{scope ? "Nothing. Every property is visible." : "Nothing. The owner sees every property."}</p>
            ) : (
              <ul className="hidden-props">
                {node.hidden_props.map((p) => (
                  <li key={p}>
                    <svg width="11" height="11" viewBox="0 0 16 16" aria-hidden="true">
                      <rect x="3.5" y="7" width="9" height="6.5" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.5" />
                      <path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7" fill="none" stroke="currentColor" strokeWidth="1.5" />
                    </svg>
                    <span className="mono">{p}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-label="Edges">
            <h3 className="eyebrow">
              Edges <span className="count">{node.edges.length}</span>
            </h3>
            {groups.length === 0 && <p className="muted">No edges.</p>}
            {groups.map(([type, list]) => (
              <div key={type} className="edge-group">
                <h4 className="mono">
                  {type} <span className="count">{list.length}</span>
                </h4>
                <ul className="edge-list">
                  {list.map((e) => (
                    <EdgeRow key={`${e.direction}|${e.id}`} e={e} onPick={onPick} />
                  ))}
                </ul>
              </div>
            ))}
          </section>
        </div>
      )}
    </aside>
  );
}
