import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { api, type GraphEdge, type GraphNode, type NodeEdge, type SchemaResponse } from "../lib/api";
import { keyOf, plural, propText } from "../lib/format";
import { useFetch } from "../lib/useFetch";
import { EDGE_STYLES, edgeStyle, LABEL_ORDER, labelStyle } from "../lib/visual";
import { ErrorBlock, LabelBadge, LabelIcon, Spinner, StatusTag } from "./ui";

// ---------------------------------------------------------------------------------------------------
// Legend: each label with its shape and color, each relationship type with its line pattern.

function EdgeSample({ type, faded }: { type: string; faded: boolean }) {
  const st = edgeStyle(type);
  return (
    <svg width="34" height="10" viewBox="0 0 34 10" aria-hidden="true" style={{ opacity: faded ? 0.4 : 1 }}>
      <line
        x1="1"
        y1="5"
        x2={st.arrow ? 27 : 33}
        y2="5"
        stroke="#c4cddc"
        strokeOpacity={Math.min(1, st.alpha + 0.4)}
        strokeWidth={Math.max(1.1, st.width)}
        strokeDasharray={st.dash.join(" ") || undefined}
      />
      {st.arrow && <path d="M33 5 27 1.8V8.2Z" fill="#c4cddc" fillOpacity={Math.min(1, st.alpha + 0.4)} />}
    </svg>
  );
}

export function Legend({
  schema,
  nodes,
  edges,
  scoped,
  open,
  onToggle,
}: {
  schema: SchemaResponse;
  nodes: GraphNode[];
  edges: GraphEdge[];
  scoped: boolean;
  open: boolean;
  onToggle: () => void;
}) {
  const panelId = useId();
  const counts = useMemo(() => {
    const byLabel = new Map<string, { all: number; inScope: number }>();
    for (const n of nodes) {
      const c = byLabel.get(n.label) ?? { all: 0, inScope: 0 };
      c.all += 1;
      if (n.in_scope) c.inScope += 1;
      byLabel.set(n.label, c);
    }
    const byType = new Map<string, { all: number; inScope: number }>();
    for (const e of edges) {
      const c = byType.get(e.type) ?? { all: 0, inScope: 0 };
      c.all += 1;
      if (e.in_scope) c.inScope += 1;
      byType.set(e.type, c);
    }
    return { byLabel, byType };
  }, [nodes, edges]);

  const labels = [
    ...LABEL_ORDER.filter((l) => l in schema.labels),
    ...Object.keys(schema.labels).filter((l) => !LABEL_ORDER.includes(l)),
  ];
  const types = [
    ...Object.keys(EDGE_STYLES).filter((t) => t in schema.relationships),
    ...Object.keys(schema.relationships).filter((t) => !(t in EDGE_STYLES)),
  ];

  return (
    <section className={`legend ${open ? "is-open" : ""}`} aria-label="Legend">
      <button type="button" className="legend-toggle" aria-expanded={open} aria-controls={panelId} onClick={onToggle}>
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" className="chev">
          <path d="M3 4.5 6 7.5 9 4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
        Legend
      </button>
      <div id={panelId} className="legend-body" hidden={!open}>
        <div className="legend-col">
          <h3 className="eyebrow">Nodes</h3>
          <ul>
            {labels.map((l) => {
              const c = counts.byLabel.get(l) ?? { all: 0, inScope: 0 };
              const none = scoped && c.inScope === 0;
              return (
                <li key={l} className={none ? "is-out" : ""}>
                  <LabelIcon label={l} size={13} faded={none} />
                  <span className="legend-name">{labelStyle(l).plural}</span>
                  <span className="legend-count">
                    {scoped ? (none ? `hidden, ${c.all}` : c.inScope === c.all ? c.all : `${c.inScope} of ${c.all}`) : c.all}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
        <div className="legend-col">
          <h3 className="eyebrow">Relationships</h3>
          <ul>
            {types.map((t) => {
              const c = counts.byType.get(t) ?? { all: 0, inScope: 0 };
              const none = scoped && c.inScope === 0;
              return (
                <li key={t} className={none ? "is-out" : ""}>
                  <EdgeSample type={t} faded={none} />
                  <span className="legend-name mono">{t}</span>
                  <span className="legend-count">
                    {scoped ? (none ? "hidden" : c.inScope === c.all ? c.all : `${c.inScope} of ${c.all}`) : c.all}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
        {scoped && (
          <p className="legend-note">
            <span className="hull-swatch" aria-hidden="true" /> Shaded: what this grant can reach. Faint: outside it.
          </p>
        )}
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
