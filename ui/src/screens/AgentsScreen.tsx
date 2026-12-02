import { Fragment, type ReactNode } from "react";
import { EmptyBlock, ErrorBlock, LabelIcon, LoadingBlock, RelTime, StatusTag, useNow, type Tone } from "../components/ui";
import { activeGrant, api, type Agent, type Grant, type SchemaResponse, type ScopeInfo } from "../lib/api";
import { ON_LINK, withBase } from "../lib/base";
import { num, plural } from "../lib/format";
import { useReceipts } from "../lib/live";
import { graphHref } from "../lib/router";
import { useFetch } from "../lib/useFetch";
import { LABEL_ORDER, STATUS } from "../lib/visual";

const STATUS_WORDS: Record<Grant["status"], { tone: Tone; words: string }> = {
  active: { tone: "good", words: "Active" },
  expired: { tone: "warning", words: "Expired" },
  revoked: { tone: "critical", words: "Revoked" },
};

function GrantRow({ g, now }: { g: Grant; now: number }) {
  const st = STATUS_WORDS[g.status] ?? { tone: "neutral" as Tone, words: g.status };
  const past = g.expires_at * 1000 < now;
  return (
    <li className="grant">
      <div className="grant-top">
        <span>
          Scope <strong className="mono">{g.scope}</strong>
        </span>
        <StatusTag tone={st.tone}>{st.words}</StatusTag>
      </div>
      <dl className="grant-facts">
        <div>
          <dt>{past ? "Expired" : "Expires"}</dt>
          <dd>
            <RelTime t={g.expires_at} now={now} />
          </dd>
        </div>
        <div>
          <dt>Issued</dt>
          <dd>
            <RelTime t={g.issued_at} now={now} />
          </dd>
        </div>
        <div>
          <dt>Token id</dt>
          <dd className="mono">{g.token}</dd>
        </div>
        {!g.this_store && (
          <div>
            <dt>Store</dt>
            <dd>
              <span className="mono">{g.store_id}</span> (another store)
            </dd>
          </div>
        )}
      </dl>
    </li>
  );
}

function AgentCard({ a, scope, now }: { a: Agent; scope: ScopeInfo | null; now: number }) {
  const grant = activeGrant(a);
  return (
    <article className="card agent-card" aria-labelledby={`agent-${a.name}`}>
      <header className="agent-head">
        <div>
          <h2 id={`agent-${a.name}`}>{a.name}</h2>
          <p className="muted small">
            Fingerprint <span className="mono">{a.fingerprint}</span>
          </p>
        </div>
        {grant && (
          <a className="btn btn-small" href={withBase(graphHref({ view: a.name }))}>
            Its view of the graph
          </a>
        )}
      </header>

      {scope && (
        <p className="scope-summary">
          {scope.summary}
          <span className="muted"> {scope.description}</span>
        </p>
      )}

      <section aria-label={`Grants for ${a.name}`}>
        <h3 className="eyebrow">Grants</h3>
        {a.grants.length === 0 ? (
          <p className="muted">No grants. Issue one with <code>edgewise grant issue</code>.</p>
        ) : (
          <ul className="grant-list">
            {a.grants.map((g) => (
              <GrantRow key={`${g.token}-${g.scope}`} g={g} now={now} />
            ))}
          </ul>
        )}
      </section>

      <section aria-label={`Last walk by ${a.name}`}>
        <h3 className="eyebrow">Last walk</h3>
        {a.last_session ? (
          <p>
            <a href={withBase(`/walks/${encodeURIComponent(a.last_session.id)}`)} className="text-link">
              <span className="mono">{a.last_session.id.slice(0, 8)}</span>, {plural(a.last_session.steps, "step")}
            </a>
            <span className="muted">
              , <RelTime t={a.last_session.last} now={now} />
            </span>
          </p>
        ) : (
          <p className="muted">No walks yet.</p>
        )}
      </section>
    </article>
  );
}

// ---------------------------------------------------------------------------------------------------
// What each grant allows, side by side.

function Yes({ children }: { children: ReactNode }) {
  return (
    <span className="allow yes" style={{ color: STATUS.good }}>
      <svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
        <path d="M3.5 8.5 6.5 11.5 12.5 4.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span>{children}</span>
    </span>
  );
}

function No({ children }: { children: ReactNode }) {
  return (
    <span className="allow no">
      <svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
        <path d="M4.5 4.5 11.5 11.5M11.5 4.5 4.5 11.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      </svg>
      <span>{children}</span>
    </span>
  );
}

interface Cell {
  key: string; // compared across columns to mark rows that differ
  node: ReactNode;
}

interface Row {
  head: ReactNode;
  sub?: string;
  cells: Cell[];
}

function directionCell(scope: ScopeInfo, type: string, schema: SchemaResponse): Cell {
  const out = scope.edges.some(([t, d]) => t === type && d === "out");
  const inn = scope.edges.some(([t, d]) => t === type && d === "in");
  if (!out && !inn) return { key: "no", node: <No>No</No> };
  const rel = schema.relationships[type];
  const ends = rel ? [...rel.from, ...rel.to] : [];
  const hiddenEnds = rel
    ? [...new Set([...rel.from, ...rel.to])].filter((l) => !scope.labels.includes(l))
    : [];
  const fromOk = rel ? rel.from.some((l) => scope.labels.includes(l)) : true;
  const toOk = rel ? rel.to.some((l) => scope.labels.includes(l)) : true;
  if (ends.length && (!fromOk || !toOk)) {
    return { key: "blocked", node: <No>No, {hiddenEnds.join(" and ")} hidden</No> };
  }
  if (out && inn) return { key: "both", node: <Yes>Both ways</Yes> };
  if (out) return { key: "out", node: <Yes>{"Forward only →"}</Yes> };
  return { key: "in", node: <Yes>{"Backward only ←"}</Yes> };
}

function buildRows(scopes: (ScopeInfo | null)[], schema: SchemaResponse): { title: string; rows: Row[] }[] {
  const labels = [
    ...LABEL_ORDER.filter((l) => l in schema.labels),
    ...Object.keys(schema.labels).filter((l) => !LABEL_ORDER.includes(l)),
  ];
  const none: Cell = { key: "none", node: <span className="muted">No active grant</span> };

  const labelRows: Row[] = labels.map((l) => ({
    head: (
      <>
        <LabelIcon label={l} size={12} /> {l}
      </>
    ),
    cells: scopes.map((s) =>
      !s ? none : s.labels.includes(l) ? { key: "yes", node: <Yes>Sees</Yes> } : { key: "no", node: <No>Hidden</No> },
    ),
  }));

  const relRows: Row[] = Object.entries(schema.relationships).map(([t, rel]) => ({
    head: <span className="mono">{t}</span>,
    sub: `${rel.from.join(", ")} → ${rel.to.join(", ")}`,
    cells: scopes.map((s) => (!s ? none : directionCell(s, t, schema))),
  }));

  const propRows: Row[] = labels.map((l) => {
    const all = Object.keys(schema.labels[l]?.properties ?? {});
    return {
      head: (
        <>
          <LabelIcon label={l} size={12} /> {l}
        </>
      ),
      cells: scopes.map((s) => {
        if (!s) return none;
        if (!s.labels.includes(l)) return { key: "label", node: <span className="muted">Whole label hidden</span> };
        const visible = s.properties[l] ?? all;
        const hidden = all.filter((p) => !visible.includes(p));
        if (!hidden.length) return { key: "", node: <span className="muted">None</span> };
        return {
          key: hidden.join(","),
          node: (
            <span className="hidden-list">
              {hidden.map((p) => (
                <span key={p} className="mono hidden-chip">
                  {p}
                </span>
              ))}
            </span>
          ),
        };
      }),
    };
  });

  const limitRows: Row[] = (
    [
      ["max_hops_per_session", "Hops per walk"],
      ["max_items_per_session", "Items per walk"],
      ["max_chars_per_session", "Characters per walk"],
      ["max_items_per_call", "Items per call"],
    ] as const
  ).map(([k, name]) => ({
    head: name,
    cells: scopes.map((s) => (!s ? none : { key: String(s.limits[k]), node: <span className="num-cell">{num(s.limits[k])}</span> })),
  }));

  return [
    { title: "Labels it can see", rows: labelRows },
    { title: "Relationships it can follow", rows: relRows },
    { title: "Properties hidden from it", rows: propRows },
    { title: "Limits", rows: limitRows },
  ];
}

function Compare({ agents, schema }: { agents: Agent[]; schema: SchemaResponse }) {
  const scopes = agents.map((a) => {
    const g = activeGrant(a);
    return g ? (schema.scopes.find((s) => s.id === g.scope) ?? null) : null;
  });
  const sections = buildRows(scopes, schema);
  const many = agents.length > 1;
  return (
    <section className="card compare" aria-labelledby="compare-h">
      <h2 id="compare-h">What each grant allows</h2>
      <p className="muted">
        Read from the scope inside each active grant.{" "}
        {many && (
          <>
            Rows marked <span className="differs-tag">differs</span> are where the agents see different things.
          </>
        )}
      </p>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Grant comparison">
        <table className="compare-table">
          <thead>
            <tr>
              <td />
              {agents.map((a, i) => (
                <th key={a.name} scope="col">
                  <span className="col-agent">{a.name}</span>
                  <span className="col-scope mono">{scopes[i]?.id ?? "no grant"}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sections.map((sec) => (
              <Fragment key={sec.title}>
                <tr className="group-row">
                  <th scope="colgroup" colSpan={agents.length + 1}>
                    {sec.title}
                  </th>
                </tr>
                {sec.rows.map((r, ri) => {
                  const differs = many && new Set(r.cells.map((c) => c.key)).size > 1;
                  return (
                    <tr key={`${sec.title}-${ri}`} className={differs ? "differs" : ""}>
                      <th scope="row">
                        <span className="row-head">
                          {r.head}
                          {differs && <span className="differs-tag">differs</span>}
                        </span>
                        {r.sub && <span className="row-sub">{r.sub}</span>}
                      </th>
                      {r.cells.map((c, ci) => (
                        <td key={ci}>{c.node}</td>
                      ))}
                    </tr>
                  );
                })}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export default function AgentsScreen({ schema }: { schema: SchemaResponse }) {
  const agents = useFetch((s) => api.agents(s), "agents");
  const now = useNow(30000);
  useReceipts((rows) => {
    if (rows.some((r) => r.decision === "RESULT" && r.tool === "begin")) agents.reload();
  });

  return (
    <div className="page">
      <header className="screen-head">
        <h1>Agents</h1>
        <p className="muted">
          {ON_LINK
            ? "The agent behind this link and its grant: one scope on one store, until it expires. Other agents are not shown."
            : "Each agent has its own identity and works under a grant: one scope on one store, until it expires."}
        </p>
      </header>
      {agents.status === "loading" && !agents.data && <LoadingBlock label="Loading agents" />}
      {agents.status === "error" && !agents.data && <ErrorBlock error={agents.error} onRetry={agents.reload} what="agents" />}
      {agents.data && agents.data.agents.length === 0 && (
        <EmptyBlock title="No agents yet">
          <p>
            Create one with <code>edgewise agent add &lt;name&gt;</code>, or run <code>edgewise demo</code>.
          </p>
        </EmptyBlock>
      )}
      {agents.data && agents.data.agents.length > 0 && (
        <>
          <div className="agent-grid">
            {agents.data.agents.map((a) => {
              const g = activeGrant(a);
              const scope = g ? (schema.scopes.find((s) => s.id === g.scope) ?? null) : null;
              return <AgentCard key={a.name} a={a} scope={scope} now={now} />;
            })}
          </div>
          <Compare agents={agents.data.agents} schema={schema} />
        </>
      )}
    </div>
  );
}
