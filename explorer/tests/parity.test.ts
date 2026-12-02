// The page and the Python engine, side by side: same store, same scopes, same calls, same output.
//
// The Python side runs `python -m edgewise.explorer_export parity` on data/demo.rl (relate-db 1.5.0).
// The page side loads explorer/public/demo.bundle.json into Relate's WebAssembly build (1.5.0) and runs
// the TypeScript port. Only random ids (as placeholders) and timings are left out of the comparison.

import assert from "node:assert/strict";
import { before, describe, test } from "node:test";
import { keywordTerms } from "../src/engine/query.ts";
import { ReceiptLog } from "../src/engine/receipts.ts";
import { Graph } from "../src/engine/region.ts";
import { compileScope, ScopeError, type ScopeJson } from "../src/engine/scope.ts";
import { EdgewiseError, Walker, type Session } from "../src/engine/walker.ts";
import { demoEngine, pythonParity } from "./helpers.ts";

type Op = { op: string } & Record<string, unknown>;
interface Step {
  op: Op;
  result?: unknown;
  error?: string;
}
interface Transcript {
  scope_id: string;
  question_id: string;
  steps: Step[];
  receipts: { tool: string; reason: string; body: Record<string, unknown> }[];
}
interface Region {
  scope_id: string | null;
  view: { nodes: { id: string }[]; edges: unknown[] };
  nodes: unknown[];
  summary: string | null;
}
interface Parity {
  bad_scopes: { scope: ScopeJson; error: string | null }[];
  terms: { text: string; terms: string[] }[];
  regions: Region[];
  extra_scopes: ScopeJson[];
  transcripts: Transcript[];
}

const engine = demoEngine();
const scopes = new Map(engine.bundle.scopes.map((s) => [s.scope.id, s.scope]));
let parity: Parity;

before(() => {
  parity = pythonParity() as Parity;
});

/** Replace the random ids with the placeholders the Python side uses, and drop timings. */
function clean(value: unknown, sid: string | null, answerId: string | null): unknown {
  if (Array.isArray(value)) return value.map((v) => clean(v, sid, answerId));
  if (value !== null && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) if (k !== "seconds") out[k] = clean(v, sid, answerId);
    return out;
  }
  if (typeof value === "string" && sid && value === sid) return "<session>";
  if (typeof value === "string" && answerId && value === answerId) return "<answer>";
  return value;
}

describe("scopes compile as in Python", () => {
  test("every bad scope fails with the same message", () => {
    assert.ok(parity.bad_scopes.length >= 10);
    for (const { scope, error } of parity.bad_scopes) {
      let got: string | null = null;
      try {
        compileScope(scope, engine.schema);
      } catch (e) {
        assert.ok(e instanceof ScopeError);
        got = e.message;
      }
      assert.equal(got, error, JSON.stringify(scope));
    }
  });

  test("keyword terms match, scripts without spaces included", () => {
    for (const { text, terms } of parity.terms) assert.deepEqual(keywordTerms(text), terms, text);
  });
});

describe("regions: what each scope can and cannot see", () => {
  const graph = new Graph(engine.db, engine.schema);

  test("one region per demo scope, plus the unscoped view", () => {
    const ids = parity.regions.map((r) => r.scope_id);
    assert.deepEqual(ids, [null, ...engine.bundle.scopes.map((s) => s.scope.id)]);
  });

  for (const which of ["(none)", "open", "no-people", "project-only"]) {
    test(`same visible nodes, edges and properties: ${which}`, () => {
      const region = parity.regions.find((r) => (r.scope_id ?? "(none)") === which);
      assert.ok(region, `the Python side has no region for ${which}`);
      const json = region.scope_id ? scopes.get(region.scope_id) : null;
      const scope = json ? compileScope(json, engine.schema) : null;
      const view = graph.view(scope);
      const byId = <T extends { id: string }>(xs: T[]): T[] => [...xs].sort((a, b) => (a.id < b.id ? -1 : 1));
      assert.deepEqual(byId(view.nodes), byId(region.view.nodes));
      assert.deepEqual(view.edges, region.view.edges);
      assert.deepEqual(
        graph.ids().map((id) => graph.node(id, scope)),
        region.nodes,
      );
      assert.equal(scope ? scope.summary() : null, region.summary);
      // The boundary is real: some nodes or edges are out of scope under every scope but open.
      if (which !== "(none)" && which !== "open") assert.ok(view.edges.some((e) => !e.in_scope));
    });
  }
});

function replay(t: Transcript): { steps: Step[]; receipts: Transcript["receipts"] } {
  const json = scopes.get(t.scope_id) ?? parity.extra_scopes.find((x) => x.id === t.scope_id);
  assert.ok(json, `no scope ${t.scope_id} in the bundle`);
  const scope = compileScope(json, engine.schema);
  const log = new ReceiptLog("browser://explorer", `edgewise://${engine.bundle.store.store_id}`);
  const ew = new Walker(engine.db, engine.schema, { agent: "explorer", scope, store_id: engine.bundle.store.store_id }, { log });
  let s: Session | null = null;
  let answerId: string | null = null;
  const steps: Step[] = [];
  for (const { op } of t.steps) {
    const sid = s?.id ?? "";
    try {
      let result: unknown;
      switch (op.op) {
        case "begin":
          s = ew.begin(op.question as string);
          result = { question: s.question, budget: s.budget };
          break;
        case "find":
          result = ew.find(sid, op.text as string, (op.labels as string[] | undefined) ?? null, op.k as number);
          break;
        case "neighbors":
          result = ew.neighbors(sid, op.node_id as string, (op.types as string[] | null) ?? null);
          break;
        case "next_hop":
          result = ew.nextHop(sid, op.node_id as string, op.goal as string, op.k as number);
          break;
        case "path":
          result = ew.path(sid, op.from_id as string, op.to_id as string, op.max_hops as number);
          break;
        case "answer": {
          const a = ew.answer(sid, op.text as string, op.cites as string[]);
          answerId = a.answer_id;
          result = a;
          break;
        }
        case "why":
          result = ew.why((op.answer_id as string | undefined) ?? answerId ?? "");
          break;
        case "end":
          result = ew.end(sid);
          break;
        default:
          throw new Error(`unknown op ${op.op}`);
      }
      steps.push({ op, result: clean(result, s?.id ?? null, answerId) });
    } catch (e) {
      if (!(e instanceof EdgewiseError)) throw e;
      steps.push({ op, error: e.message });
    }
  }
  const receipts = log.entries.map((entry) => ({
    tool: entry.tool_name,
    reason: entry.reason_code,
    body: clean(ReceiptLog.body(entry), s?.id ?? null, null) as Record<string, unknown>,
  }));
  assert.equal(log.verify(), null, "the receipt chain holds");
  return { steps, receipts };
}

describe("walks: every demo question under every demo scope", () => {
  test("the Python side recorded 20 questions under each of 3 demo scopes and a tight one", () => {
    assert.equal(parity.transcripts.length, 80);
    const reasons = new Set(parity.transcripts.flatMap((t) => t.receipts.map((r) => r.reason)));
    assert.deepEqual([...reasons].sort(), ["BUDGET_EXHAUSTED", "OK", "REFUSED"]);
  });

  test("same results, refusals, budgets and receipts, call by call", () => {
    let calls = 0;
    let refusals = 0;
    for (const t of parity.transcripts) {
      const got = replay(t);
      const where = `${t.scope_id} ${t.question_id}`;
      assert.equal(got.steps.length, t.steps.length, where);
      t.steps.forEach((want, i) => {
        assert.deepEqual(got.steps[i], want, `${where} step ${i} (${want.op.op})`);
        calls++;
        if (want.error) refusals++;
      });
      assert.deepEqual(got.receipts, t.receipts, `${where} receipts`);
    }
    assert.ok(calls > 1200, `only ${calls} calls compared`);
    assert.ok(refusals > 500, `only ${refusals} refusals compared`);
  });
});
