import { useId, useMemo, useRef, useState } from "react";
import { ClockTime, EmptyBlock, ErrorBlock, LoadingBlock, Spinner, StatusTag, type Tone } from "../components/ui";
import { ApiError, api, type Receipt, type VerifyResponse } from "../lib/api";
import { ON_LINK, withBase } from "../lib/base";
import { num, shortTime } from "../lib/format";
import { live, useLive } from "../lib/live";
import { reasonTone } from "./WalksScreen";

const PAGE = 250;

function decisionTone(d: string): { tone: Tone; words: string } {
  switch (d) {
    case "ALLOW":
      return { tone: "good", words: "ALLOW" };
    case "DENY":
      return { tone: "critical", words: "DENY" };
    case "RESULT":
      return { tone: "neutral", words: "RESULT" };
    default:
      return { tone: "neutral", words: d };
  }
}

type VerifyState =
  | { kind: "idle" }
  | { kind: "busy" }
  | { kind: "done"; result: VerifyResponse; at: Date }
  | { kind: "error"; message: string };

function VerifyResult({ state }: { state: VerifyState }) {
  if (state.kind === "idle") return null;
  if (state.kind === "busy") return <Spinner label="Checking every entry" />;
  if (state.kind === "error") return <StatusTag tone="critical">Could not run the check: {state.message}</StatusTag>;
  const r = state.result;
  return (
    <span className={`verify-result ${r.ok ? "ok" : "bad"}`}>
      {r.ok ? (
        <StatusTag tone="good">
          {ON_LINK ? `Chain intact. ${num(r.entries)} of its entries are this link's.` : `Chain intact: ${num(r.entries)} entries`}
        </StatusTag>
      ) : (
        <StatusTag tone="critical">
          {ON_LINK ? "The chain is broken." : `Chain broken at entry ${r.first_bad_line ?? "unknown"} of ${num(r.entries)}`}
        </StatusTag>
      )}
      <span className="muted small"> Checked at {shortTime(state.at)}.</span>
    </span>
  );
}

export default function ReceiptsScreen() {
  const { receipts, loaded, error } = useLive();
  const [agent, setAgent] = useState("");
  const [decision, setDecision] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [verify, setVerify] = useState<VerifyState>({ kind: "idle" });
  const agentId = useId();
  const decisionId = useId();
  // Lines that arrive after this screen opened get a short highlight.
  const firstSeen = useRef<number | null>(null);
  if (firstSeen.current === null && loaded) firstSeen.current = receipts[receipts.length - 1]?.line ?? 0;

  const agents = useMemo(() => [...new Set(receipts.map((r) => r.agent))].sort(), [receipts]);
  const filtered = useMemo(() => {
    const out: Receipt[] = [];
    for (let i = receipts.length - 1; i >= 0; i--) {
      const r = receipts[i] as Receipt;
      if (agent && r.agent !== agent) continue;
      if (decision && r.decision !== decision) continue;
      out.push(r);
    }
    return out;
  }, [receipts, agent, decision]);

  const runVerify = () => {
    setVerify({ kind: "busy" });
    api
      .verify()
      .then((result) => setVerify({ kind: "done", result, at: new Date() }))
      .catch((err: unknown) =>
        setVerify({ kind: "error", message: err instanceof ApiError ? err.message : "unknown error" }),
      );
  };

  const shown = filtered.slice(0, limit);
  const filteredOut = agent || decision;

  return (
    <div className="page">
      <header className="screen-head">
        <h1>Receipts</h1>
        <p className="muted">
          {ON_LINK
            ? "This link's part of the audit log, numbered on its own. Ratchet writes an ALLOW or DENY entry before each call; Edgewise writes a RESULT entry after it. The whole log is chained entry to entry by hash, and the check below runs over all of it."
            : "The audit log. Ratchet writes an ALLOW or DENY entry before each call; Edgewise writes a RESULT entry after it. Every entry is chained to the one before by its hash."}
        </p>
      </header>

      <div className="toolbar">
        <div className="field">
          <label htmlFor={agentId} className="eyebrow">
            Agent
          </label>
          <select id={agentId} className="select" value={agent} onChange={(e) => setAgent(e.target.value)}>
            <option value="">All agents</option>
            {agents.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor={decisionId} className="eyebrow">
            Decision
          </label>
          <select id={decisionId} className="select" value={decision} onChange={(e) => setDecision(e.target.value)}>
            <option value="">All decisions</option>
            <option value="ALLOW">ALLOW</option>
            <option value="DENY">DENY</option>
            <option value="RESULT">RESULT</option>
          </select>
        </div>
        <div className="toolbar-spacer" />
        <div className="verify">
          <button type="button" className="btn btn-primary" onClick={runVerify} disabled={verify.kind === "busy"}>
            Verify chain
          </button>
          <div className="verify-out" role="status" aria-live="polite">
            <VerifyResult state={verify} />
          </div>
        </div>
      </div>

      {!loaded && !error && <LoadingBlock label="Loading receipts" />}
      {error && !loaded && <ErrorBlock error={error} onRetry={() => live.retry()} what="receipts" />}
      {loaded && receipts.length === 0 && (
        <EmptyBlock title="No receipts yet">
          <p>Every tool call an agent makes leaves one here. They appear as agents work.</p>
        </EmptyBlock>
      )}
      {loaded && receipts.length > 0 && (
        <>
          <p className="muted small table-meta" aria-live="polite">
            {filteredOut
              ? `${num(filtered.length)} of ${num(receipts.length)} receipts match.`
              : `${num(receipts.length)} receipts, newest first.`}
          </p>
          {filtered.length === 0 ? (
            <EmptyBlock title="Nothing matches these filters" />
          ) : (
            <div className="table-wrap">
              <table className="data-table receipts-table">
                <caption className="sr-only">Receipts, newest first</caption>
                <thead>
                  <tr>
                    <th scope="col" className="num">
                      Entry
                    </th>
                    <th scope="col">Time</th>
                    <th scope="col">Agent</th>
                    <th scope="col">Tool</th>
                    <th scope="col">Decision</th>
                    <th scope="col">Reason</th>
                    <th scope="col" className="num">
                      Items
                    </th>
                    <th scope="col" className="num">
                      Characters
                    </th>
                    <th scope="col">Walk</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((r) => {
                    const d = decisionTone(r.decision);
                    const reason = reasonTone(r.reason);
                    const isNew = firstSeen.current !== null && r.line > firstSeen.current;
                    return (
                      <tr key={r.line} className={`${isNew ? "is-new" : ""} ${r.decision === "DENY" ? "is-flagged" : ""}`}>
                        <td data-label="Entry" className="num mono faint">
                          {r.line}
                        </td>
                        <td data-label="Time" className="nowrap">
                          <ClockTime t={r.at} />
                        </td>
                        <td data-label="Agent">{r.agent}</td>
                        <td data-label="Tool" className="mono">
                          {r.tool}
                        </td>
                        <td data-label="Decision">
                          <StatusTag tone={d.tone}>{d.words}</StatusTag>
                        </td>
                        <td data-label="Reason">
                          {r.reason === "OK" ? (
                            <span className="muted">OK</span>
                          ) : (
                            <StatusTag tone={reason.tone}>{r.reason}</StatusTag>
                          )}
                          {r.error && <span className="step-error">{r.error}</span>}
                        </td>
                        <td data-label="Items" className="num">
                          {r.decision === "RESULT" ? num(r.items) : <span className="faint">n/a</span>}
                        </td>
                        <td data-label="Characters" className="num">
                          {r.decision === "RESULT" ? num(r.chars) : <span className="faint">n/a</span>}
                        </td>
                        <td data-label="Walk">
                          {r.session_id ? (
                            <a className="mono text-link" href={withBase(`/walks/${encodeURIComponent(r.session_id)}`)}>
                              {r.session_id.slice(0, 8)}
                            </a>
                          ) : (
                            <span className="faint">none</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {filtered.length > shown.length && (
            <div className="more-row">
              <button type="button" className="btn" onClick={() => setLimit((l) => l + PAGE)}>
                Show {Math.min(PAGE, filtered.length - shown.length)} more
              </button>
              <span className="muted small">
                Showing {num(shown.length)} of {num(filtered.length)}
              </span>
            </div>
          )}
        </>
      )}
    </div>
  );
}
