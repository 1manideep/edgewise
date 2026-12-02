import { useEffect, useMemo, useRef, useState } from "react";
import PathChain from "../components/PathChain";
import { EmptyBlock, ErrorBlock, LoadingBlock, RelTime, Spinner, StatusTag, useNow, type Tone } from "../components/ui";
import {
  activeGrant,
  api,
  type Agent,
  type Limits,
  type SchemaResponse,
  type SessionDetail,
  type SessionRow,
  type Step,
} from "../lib/api";
import { withBase } from "../lib/base";
import { duration, fullTime, keyOf, num, plural } from "../lib/format";
import { useReceipts } from "../lib/live";
import { graphHref } from "../lib/router";
import { useFetch } from "../lib/useFetch";

export function reasonTone(reason: string): { tone: Tone; words: string } {
  switch (reason) {
    case "OK":
      return { tone: "good", words: "OK" };
    case "REFUSED":
      return { tone: "serious", words: "Refused" };
    case "BUDGET_EXHAUSTED":
      return { tone: "warning", words: "Budget ran out" };
    default:
      return { tone: "critical", words: reason.replace(/_/g, " ").toLowerCase() };
  }
}

function limitsFor(agentName: string, agents: Agent[] | undefined, schema: SchemaResponse): Limits | null {
  const agent = agents?.find((a) => a.name === agentName);
  const grant = agent ? activeGrant(agent) ?? agent.grants.find((g) => g.this_store) : undefined;
  return schema.scopes.find((s) => s.id === grant?.scope)?.limits ?? null;
}

function SessionItem({ s, selected, fresh, now }: { s: SessionRow; selected: boolean; fresh: boolean; now: number }) {
  return (
    <li>
      <a
        href={withBase(`/walks/${encodeURIComponent(s.id)}`)}
        className={`session-item ${selected ? "is-selected" : ""} ${fresh ? "is-fresh" : ""}`}
        aria-current={selected ? "page" : undefined}
      >
        <span className="session-top">
          <strong>{s.agent}</strong>
          <span className="muted small">
            <RelTime t={s.last} now={now} />
          </span>
        </span>
        <span className="session-mid muted small">
          {plural(s.step_count, "step")}, {plural(s.items, "item")}, {num(s.chars)} characters
        </span>
        <span className="session-bottom">
          <span className="mono small faint">{s.id.slice(0, 8)}</span>
          <span className="session-tags">
            {s.refused > 0 && <StatusTag tone="serious">{s.refused} refused</StatusTag>}
            {s.ended ? (
              <StatusTag tone="neutral">Ended</StatusTag>
            ) : (
              <span className="live-tag">
                <span className="live-dot" aria-hidden="true" />
                In progress
              </span>
            )}
          </span>
        </span>
      </a>
    </li>
  );
}

function BudgetMeter({ label, left, limit }: { label: string; left: number; limit: number | null }) {
  const used = limit !== null ? Math.max(0, limit - left) : null;
  const pct = limit ? Math.min(100, Math.max(0, (left / limit) * 100)) : null;
  const low = pct !== null && pct <= 15;
  return (
    <div className="budget">
      <div className="budget-top">
        <span className="budget-label">{label}</span>
        <span className="budget-value">
          <strong>{num(left)}</strong>
          {limit !== null && <span className="muted"> of {num(limit)} left</span>}
          {limit === null && <span className="muted"> left</span>}
        </span>
      </div>
      {pct !== null && (
        <div
          className={`meter ${low ? "is-low" : ""}`}
          role="meter"
          aria-label={`${label} left`}
          aria-valuemin={0}
          aria-valuemax={limit ?? 0}
          aria-valuenow={left}
          aria-valuetext={`${num(left)} of ${num(limit ?? 0)} left, ${num(used ?? 0)} used`}
        >
          <span style={{ width: `${pct}%` }} />
        </div>
      )}
    </div>
  );
}

function StepNodes({ step }: { step: Step }) {
  if (!step.nodes.length) return null;
  const shown = step.nodes.slice(0, 6);
  return (
    <span className="step-nodes mono small">
      {shown.map((n) => keyOf(n)).join(", ")}
      {step.nodes.length > shown.length && ` and ${step.nodes.length - shown.length} more`}
    </span>
  );
}

function StepsTable({ steps }: { steps: Step[] }) {
  return (
    <div className="table-wrap">
      <table className="data-table steps-table">
        <caption className="sr-only">Steps in order</caption>
        <thead>
          <tr>
            <th scope="col">#</th>
            <th scope="col">Tool</th>
            <th scope="col">Result</th>
            <th scope="col" className="num">
              Items
            </th>
            <th scope="col" className="num">
              Characters
            </th>
            <th scope="col" className="num">
              Hops
            </th>
          </tr>
        </thead>
        <tbody>
          {steps.map((st, i) => {
            const r = reasonTone(st.reason);
            return (
              <tr key={st.line} className={st.reason !== "OK" ? "is-flagged" : ""}>
                <td data-label="Step" className="mono faint">
                  {i + 1}
                </td>
                <td data-label="Tool">
                  <span className="mono tool-name">{st.tool}</span>
                  <StepNodes step={st} />
                  {st.error && <span className="step-error">{st.error}</span>}
                </td>
                <td data-label="Result">
                  <StatusTag tone={r.tone}>{r.words}</StatusTag>
                </td>
                <td data-label="Items" className="num">
                  {num(st.items)}
                </td>
                <td data-label="Characters" className="num">
                  {num(st.chars)}
                </td>
                <td data-label="Hops" className="num">
                  {num(st.hops)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Detail({ s, limits }: { s: SessionDetail; limits: Limits | null }) {
  const lastStep = s.steps[s.steps.length - 1];
  return (
    <article className="walk-detail" aria-labelledby="walk-title">
      <header className="walk-head">
        <div>
          <p className="eyebrow">Walk</p>
          <h2 id="walk-title">
            <span className="mono">{s.id.slice(0, 8)}</span> by {s.agent}
          </h2>
          <p className="muted small">
            Started {fullTime(s.started)}. {s.ended ? "Ended" : "Last step"} after {duration(s.started, s.last)}.
            {lastStep && ` ${plural(s.steps.length, "step")}.`}
          </p>
        </div>
        <div className="walk-head-actions">
          {s.refused > 0 && <StatusTag tone="serious">{plural(s.refused, "step")} refused</StatusTag>}
          {s.ended ? (
            <StatusTag tone="neutral">Ended</StatusTag>
          ) : (
            <span className="live-tag">
              <span className="live-dot" aria-hidden="true" />
              In progress
            </span>
          )}
          <a className="btn btn-primary" href={withBase(graphHref({ view: s.agent, walk: s.id }))}>
            Show on the graph
          </a>
        </div>
      </header>

      <section aria-labelledby="budget-h" className="card">
        <h3 id="budget-h" className="section-title">
          Budget left
        </h3>
        {s.budget ? (
          <div className="budget-grid">
            <BudgetMeter label="Hops" left={s.budget.hops_left} limit={limits?.max_hops_per_session ?? null} />
            <BudgetMeter label="Items" left={s.budget.items_left} limit={limits?.max_items_per_session ?? null} />
            <BudgetMeter label="Characters" left={s.budget.chars_left} limit={limits?.max_chars_per_session ?? null} />
          </div>
        ) : (
          <p className="muted">No budget reported yet.</p>
        )}
        <p className="muted small">
          Used: {plural(s.hops, "hop")}, {plural(s.items, "item")}, {num(s.chars)} characters.
        </p>
      </section>

      <section aria-labelledby="answer-h" className="card">
        <h3 id="answer-h" className="section-title">
          {s.answers.length > 1 ? "Answers" : "Answer"}
        </h3>
        {s.answers.length === 0 && <p className="muted">No answer recorded in this walk.</p>}
        {s.answers.map((a) => (
          <div key={a.answer_id} className="answer">
            <blockquote className="answer-text">{a.text}</blockquote>
            <p className="eyebrow">Why: the path behind it</p>
            <PathChain nodes={a.nodes} edges={a.edges} walkId={s.id} agent={s.agent} />
            <p className="muted small">
              Answer <span className="mono">{a.answer_id}</span>, cites {plural(a.cites.length, "node")}.
            </p>
          </div>
        ))}
      </section>

      <section aria-labelledby="steps-h" className="card">
        <h3 id="steps-h" className="section-title">
          Steps <span className="count">{s.steps.length}</span>
        </h3>
        <StepsTable steps={s.steps} />
      </section>
    </article>
  );
}

export default function WalksScreen({ id, schema }: { id: string | null; schema: SchemaResponse }) {
  const sessions = useFetch((s) => api.sessions(s), "sessions");
  const detail = useFetch((s) => (id ? api.session(id, s) : Promise.resolve(null)), id ?? "none");
  const agents = useFetch((s) => api.agents(s), "agents");
  const now = useNow(15000);
  const known = useRef<Set<string> | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const timer = useRef(0);

  // Mark sessions that appear after the first load.
  useEffect(() => {
    const list = sessions.data?.sessions;
    if (!list) return;
    if (!known.current) {
      known.current = new Set(list.map((s) => s.id));
      return;
    }
    const added = list.filter((s) => !known.current?.has(s.id)).map((s) => s.id);
    if (added.length) {
      for (const a of added) known.current.add(a);
      setFresh((f) => new Set([...f, ...added]));
    }
  }, [sessions.data]);

  useReceipts((rows) => {
    if (!rows.some((r) => r.decision === "RESULT")) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      sessions.reload();
      if (id && rows.some((r) => r.session_id === id)) detail.reload();
    }, 250);
  });
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const list = sessions.data?.sessions ?? [];
  const limits = useMemo(
    () => (detail.data ? limitsFor(detail.data.agent, agents.data?.agents, schema) : null),
    [detail.data, agents.data, schema],
  );

  return (
    <div className={`walks ${id ? "has-selection" : ""}`}>
      <header className="screen-head">
        <h1>Walks</h1>
        <p className="muted">Each walk is one question an agent worked on. New steps arrive as agents work.</p>
      </header>
      <div className="walks-grid">
        <nav className="walk-list" aria-label="Walks, newest first">
          {sessions.status === "loading" && !sessions.data && <LoadingBlock label="Loading walks" />}
          {sessions.status === "error" && !sessions.data && (
            <ErrorBlock error={sessions.error} onRetry={sessions.reload} what="walks" />
          )}
          {sessions.data && list.length === 0 && (
            <EmptyBlock title="No walks yet">
              <p>
                Walks show up here as soon as an agent calls <code>begin</code>. Try <code>edgewise demo</code>.
              </p>
            </EmptyBlock>
          )}
          {list.length > 0 && (
            <ul className="session-list">
              {list.map((s) => (
                <SessionItem key={s.id} s={s} selected={s.id === id} fresh={fresh.has(s.id)} now={now} />
              ))}
            </ul>
          )}
        </nav>
        <div className="walk-main">
          {id && (
            <a className="back-link" href={withBase("/walks")}>
              <span aria-hidden="true">{"←"}</span> All walks
            </a>
          )}
          {!id && list.length > 0 && (
            <EmptyBlock title="Pick a walk">
              <p>See its steps, the budget it has left, its answer and the path behind the answer.</p>
            </EmptyBlock>
          )}
          {id && detail.status === "loading" && !detail.data && <LoadingBlock label="Loading the walk" />}
          {id && detail.status === "error" && !detail.data && detail.error.status === 404 && (
            <EmptyBlock title="No walk has this id">
              <p>
                It may belong to another home folder. Pick one from the list.
              </p>
            </EmptyBlock>
          )}
          {id && detail.status === "error" && !detail.data && detail.error.status !== 404 && (
            <ErrorBlock error={detail.error} onRetry={detail.reload} what="this walk" />
          )}
          {id && detail.data && <Detail s={detail.data} limits={limits} />}
          {id && detail.status === "loading" && detail.data && (
            <p className="sr-only" role="status">
              <Spinner label="Updating" />
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
