import { useState } from "react";
import Markdown from "../components/Markdown";
import { EmptyBlock, ErrorBlock, LoadingBlock, StatusTag } from "../components/ui";
import { api, type ArmSummary, type BenchBar, type BenchSummary, type QuestionCell, type Range } from "../lib/api";
import { benchCaption } from "../lib/benchCaption";
import { num } from "../lib/format";
import { useFetch } from "../lib/useFetch";
import { STATUS } from "../lib/visual";

const MEASURES: { key: string; name: string; digits?: number; note?: string }[] = [
  { key: "correct", name: "Correct" },
  { key: "items", name: "Items" },
  { key: "chars", name: "Characters" },
  { key: "input_tokens", name: "Input tokens" },
  { key: "hops", name: "Hops" },
  { key: "out_of_grant_items", name: "Outside grant" },
  { key: "seconds", name: "Seconds", digits: 2 },
];

function fmt(v: number, digits?: number): string {
  if (digits) return v.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
  return num(v);
}

function RangeCell({ r, digits, total }: { r: Range | undefined; digits?: number; total?: number }) {
  if (!r) return <span className="faint">none</span>;
  const same = r.min === r.max;
  return (
    <span className="range-cell">
      <span className="median">
        {fmt(r.median, digits)}
        {total !== undefined && <span className="muted"> of {fmt(total)}</span>}
      </span>
      {!same && (
        <span className="range muted small">
          range {fmt(r.min, digits)} to {fmt(r.max, digits)}
        </span>
      )}
    </span>
  );
}

function ArmsTable({ s }: { s: BenchSummary }) {
  const arms = Object.entries(s.arms).sort(([a], [b]) => a.localeCompare(b));
  return (
    <div className="table-wrap">
      <table className="data-table arms-table">
        <caption className="sr-only">Arms: medians over runs, with the range when runs differ</caption>
        <thead>
          <tr>
            <th scope="col">Arm</th>
            {MEASURES.map((m) => (
              <th key={m.key} scope="col" className="num">
                {m.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {arms.map(([letter, arm]: [string, ArmSummary]) => (
            <tr key={letter} className={letter === "C" ? "is-focus" : ""}>
              <th scope="row" data-label="Arm">
                <span className="arm-cell">
                  <span className="arm-letter">{letter}</span>
                  <span className="arm-name">
                    {arm.name}
                    <span className="muted small mono">{arm.scope === "none" ? "no scope" : `scope ${arm.scope}`}</span>
                  </span>
                </span>
              </th>
              {MEASURES.map((m) => (
                <td key={m.key} data-label={m.name} className="num">
                  <RangeCell
                    r={arm[m.key] as Range | undefined}
                    digits={m.digits}
                    total={m.key === "correct" ? (arm.questions as Range | undefined)?.median : undefined}
                  />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function BarLine({ ok, children }: { ok: boolean | null; children: string }) {
  return (
    <li className="bar-line">
      {ok === null ? (
        <StatusTag tone="neutral">Not checked</StatusTag>
      ) : ok ? (
        <StatusTag tone="good">Met</StatusTag>
      ) : (
        <StatusTag tone="critical">NOT met</StatusTag>
      )}
      <span>{children}</span>
    </li>
  );
}

function Bar({ bar, scope }: { bar: BenchBar; scope: string }) {
  if (!bar.checked) {
    return (
      <p className="muted">
        Not checked. The bar compares arm C with arm A, and this set does not have both.
      </p>
    );
  }
  return (
    <>
      <ul className="bar-list">
        <BarLine ok={bar.c_correct_at_least_a}>Arm C answers at least as many questions correctly as arm A.</BarLine>
        <BarLine ok={bar.c_items_under_half_of_a}>
          Arm C hands the model less than half the items arm A does (median).
        </BarLine>
        <BarLine ok={bar.c_zero_out_of_grant_items}>
          {`Arm C lets no item outside its grant (${scope}) reach the model, in every run.`}
        </BarLine>
      </ul>
      <p className={`bar-verdict ${bar.met ? "ok" : "bad"}`}>
        {bar.met ? (
          <StatusTag tone="good">The pre-registered bar is met.</StatusTag>
        ) : (
          <StatusTag tone="critical">The pre-registered bar is NOT met.</StatusTag>
        )}
      </p>
    </>
  );
}

function QCell({ c }: { c: QuestionCell | undefined }) {
  if (!c) return <span className="faint">none</span>;
  const all = c.correct === c.runs && c.runs > 0;
  const zero = c.correct === 0;
  const color = all ? STATUS.good : zero ? STATUS.critical : STATUS.warning;
  const words = all ? "correct" : zero ? "wrong" : "partly correct";
  return (
    <span className="q-cell" style={{ color }}>
      <svg width="12" height="12" viewBox="0 0 16 16" aria-hidden="true">
        {all ? (
          <path d="M3.5 8.5 6.5 11.5 12.5 4.5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
        ) : zero ? (
          <path d="M4.5 4.5 11.5 11.5M11.5 4.5 4.5 11.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        ) : (
          <path d="M8 2.5a5.5 5.5 0 1 0 0 11Z" fill="currentColor" />
        )}
      </svg>
      <span className="q-num">
        {c.correct}/{c.runs}
      </span>
      <span className="sr-only"> {words}</span>
    </span>
  );
}

function QuestionGrid({ s }: { s: BenchSummary }) {
  const arms = Object.keys(s.arms).sort();
  const qs = Object.entries(s.by_question).sort(([a], [b]) => a.localeCompare(b));
  return (
    <div className="table-wrap">
      <table className="data-table q-table">
        <caption className="sr-only">Correct runs per question and arm</caption>
        <thead>
          <tr>
            <th scope="col">Question</th>
            <th scope="col">Kind</th>
            {arms.map((a) => (
              <th key={a} scope="col">
                Arm {a}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {qs.map(([q, row]) => (
            <tr key={q}>
              <th scope="row" className="mono" data-label="Question">
                {q}
              </th>
              <td data-label="Kind" className="muted">
                {String(row.kind ?? "")}
              </td>
              {arms.map((a) => (
                <td key={a} data-label={a}>
                  <QCell c={row[a] as QuestionCell | undefined} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function BenchScreen() {
  const bench = useFetch((s) => api.bench(s), "bench");
  const [showReport, setShowReport] = useState(false);

  const head = (
    <header className="screen-head">
      <h1>Bench</h1>
      <p className="muted">{benchCaption(bench.data)}</p>
    </header>
  );

  if (bench.status === "loading" && !bench.data)
    return (
      <div className="page">
        {head}
        <LoadingBlock label="Loading the latest bench" />
      </div>
    );
  if (bench.status === "error" && !bench.data)
    return (
      <div className="page">
        {head}
        <ErrorBlock error={bench.error} onRetry={bench.reload} what="the bench" />
      </div>
    );
  const data = bench.data;
  if (data && "world" in data) {
    return (
      <div className="page bench">
        {head}
        <section className="card" aria-labelledby="bench-report-h">
          <h2 id="bench-report-h" className="section-title">
            Set <span className="mono">{data.set}</span>
          </h2>
          <p className="muted small">
            Transcripts: <span className="mono">bench/results/{data.set}/runs/</span>
          </p>
          <Markdown source={data.report} />
        </section>
      </div>
    );
  }
  if (!data || data.summary === null || !("set" in data)) {
    return (
      <div className="page">
        {head}
        <EmptyBlock title="No bench run yet">
          <p>Run one from the repo. It needs an Anthropic API key and spends model credit.</p>
          <pre className="cmd" tabIndex={0}>
            <code>
              edgewise bench run --set &lt;name&gt;{"\n"}edgewise bench report --set &lt;name&gt;
            </code>
          </pre>
          <p>The results show here when the report is written.</p>
        </EmptyBlock>
      </div>
    );
  }

  const s = data.summary;
  const setName = data.set;
  const scripted = setName.toLowerCase().includes("scripted");
  const questions = Object.keys(s.by_question).length;

  return (
    <div className="page bench">
      {head}
      {scripted && (
        <div className="notice notice-warn" role="note">
          <StatusTag tone="warning">Scripted test run, not a counted result</StatusTag>
          <p>
            A scripted provider followed each question's walk by hand to test the runner. No model answered these
            questions.
          </p>
        </div>
      )}

      <section className="card" aria-labelledby="bench-set-h">
        <h2 id="bench-set-h" className="section-title">
          Set <span className="mono">{setName}</span>
        </h2>
        <dl className="facts">
          <div>
            <dt>Model</dt>
            <dd className="mono">{s.model}</dd>
          </div>
          <div>
            <dt>Provider</dt>
            <dd>{s.provider}</dd>
          </div>
          <div>
            <dt>Runs per arm</dt>
            <dd>{s.runs}</dd>
          </div>
          <div>
            <dt>Questions</dt>
            <dd>{questions}</dd>
          </div>
          <div className="facts-wide">
            <dt>Scored against</dt>
            <dd className="mono">{s.scored_against}</dd>
          </div>
          {s.commit && (
            <div>
              <dt>Commit</dt>
              <dd>
                <span className="mono">{s.commit.slice(0, 10)}</span>
                {s.dirty && <span className="muted"> with uncommitted changes</span>}
              </dd>
            </div>
          )}
        </dl>
      </section>

      <section className="card" aria-labelledby="bench-arms-h">
        <h2 id="bench-arms-h" className="section-title">
          Arms
        </h2>
        <p className="muted small">
          Per-question medians, then the median over runs. A range shows when runs differ. Items outside the grant are
          counted against <span className="mono">{s.scored_against}</span> for every arm.
        </p>
        <ArmsTable s={s} />
      </section>

      <section className="card" aria-labelledby="bench-bar-h">
        <h2 id="bench-bar-h" className="section-title">
          The pre-registered bar
        </h2>
        <Bar bar={s.bar} scope={s.scored_against} />
      </section>

      <section className="card" aria-labelledby="bench-q-h">
        <h2 id="bench-q-h" className="section-title">
          By question
        </h2>
        <p className="muted small">Correct runs out of all runs, per arm.</p>
        <QuestionGrid s={s} />
        {s.undecided.length > 0 && (
          <div className="notice notice-warn">
            <StatusTag tone="warning">{s.undecided.length} answers wait for a person</StatusTag>
            <p>The answer check could not decide these. They are decided before the report counts.</p>
            <ul className="mono small">
              {s.undecided.map((u, i) => (
                <li key={i}>{typeof u === "string" ? u : JSON.stringify(u)}</li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {data.report && (
        <section className="card" aria-labelledby="bench-report-h">
          <div className="section-head">
            <h2 id="bench-report-h" className="section-title">
              Full report
            </h2>
            <button type="button" className="btn btn-small" aria-expanded={showReport} onClick={() => setShowReport((v) => !v)}>
              {showReport ? "Hide" : "Show"} report
            </button>
          </div>
          <p className="muted small">
            Transcripts: <span className="mono">bench/results/{setName}/runs/</span>
          </p>
          {showReport && <Markdown source={data.report} />}
        </section>
      )}
    </div>
  );
}
