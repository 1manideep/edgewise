// The page and the Python engine, side by side: same store, same scopes, same calls, same output.
//
// The Python side runs `python -m edgewise.explorer_export parity` on data/demo.rl (relate-db 1.5.0).
// The page side loads explorer/public/demo.bundle.json into Relate's WebAssembly build (1.5.0) and runs
// the TypeScript port. Only random ids (as placeholders) and timings are left out of the comparison.

import assert from "node:assert/strict";
import { before, describe, test } from "node:test";
import { keywordTerms } from "../src/engine/query.ts";
import { ReceiptLog } from "../src/engine/receipts.ts";
import { sortedBy } from "../src/engine/py.ts";
import { Graph } from "../src/engine/region.ts";
import { compute, RegionError } from "../src/engine/regions.ts";
import { render } from "../src/engine/render.ts";
import type { AnyResult } from "../src/engine/results.ts";
import { compileScope, ScopeError, type ScopeJson } from "../src/engine/scope.ts";
import { EdgewiseError, Walker, type Session } from "../src/engine/walker.ts";
import { demoEngine, pythonParity } from "./helpers.ts";

type Op = { op: string } & Record<string, unknown>;
interface Step {
  op: Op;
  result?: unknown;
  /** The exact text an agent reads for the result (render), byte for byte. */
  text?: string;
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
  /** The region of the fenced scope, whose rule has an exclude: its id, and member id to depth. */
  fenced: { region_id: string; members: [string, number | null][] };
  /** Rules that compile but whose region cannot be computed, with the message. */
  region_errors: { scope: ScopeJson; error: string | null }[];
  transcripts: Transcript[];
}

const engine = demoEngine();
const scopes = new Map(engine.bundle.scopes.map((s) => [s.scope.id, s.scope]));
let parity: Parity;

before(() => {
  parity = pythonParity() as Parity;
});

/** ``text`` with the random session and answer ids replaced by the placeholders Python uses. */
function mask(text: string, sid: string | null, answerId: string | null): string {
  if (sid) text = text.replaceAll(sid, "<session>");
  if (answerId) text = text.replaceAll(answerId, "<answer>");
  return text;
}

/** Results as JSON, with the random session and answer ids replaced by placeholders (Python's _clean). */
function clean(value: unknown, sid: string | null, answerId: string | null): unknown {
  if (Array.isArray(value)) return value.map((v) => clean(v, sid, answerId));
  if (value !== null && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) out[k] = clean(v, sid, answerId);
    return out;
  }
  if (typeof value === "string") return mask(value, sid, answerId);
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

/** Each op names a tool and its arguments as an MCP client sends them; the session is the one start
 * opened, passed explicitly as the Python side passes it. */
function replay(t: Transcript): { steps: Step[]; receipts: Transcript["receipts"] } {
  const json = scopes.get(t.scope_id) ?? parity.extra_scopes.find((x) => x.id === t.scope_id);
  assert.ok(json, `no scope ${t.scope_id} in the bundle`);
  const scope = compileScope(json, engine.schema);
  const log = new ReceiptLog("browser://explorer", `edgewise://${engine.bundle.store.store_id}`);
  const ew = new Walker(engine.db, engine.schema, { agent: "explorer", scope, store_id: engine.bundle.store.store_id }, { log });
  let s: Session | null = null;
  let answerId: string | null = null;
  const steps: Step[] = [];
  const opt = <T>(v: unknown): T | null => (v === undefined ? null : (v as T));
  for (const { op } of t.steps) {
    const session = s?.id ?? null;
    try {
      if (op.op === "start") {
        s = ew.start(op.question as string);
        steps.push({ op, result: { question: s.question, budget: s.budget } });
        continue;
      }
      let result: AnyResult;
      switch (op.op) {
        case "find":
          result = ew.find(op.text as string, {
            goal: opt<string>(op.goal),
            labels: opt<string[]>(op.labels),
            k: opt<number>(op.k),
            session,
          });
          break;
        case "walk":
          result = ew.walk(op.node as string, { goal: opt<string>(op.goal), types: opt<string[]>(op.types), session });
          break;
        case "path":
          result = ew.path(op.from_id as string, op.to_id as string, {
            max_hops: op.max_hops as number,
            types: opt<string[]>(op.types),
            session,
          });
          break;
        case "answer": {
          const a = ew.answer(op.text as string, op.cites as string[], { session });
          answerId = a.answer_id;
          result = a;
          break;
        }
        case "why":
          result = ew.why(op.answer_id === "<answer>" ? (answerId ?? "") : (op.answer_id as string));
          break;
        default:
          throw new Error(`unknown op ${op.op}`);
      }
      steps.push({ op, result: clean(result, session, answerId), text: mask(render(result, engine.schema), session, answerId) });
    } catch (e) {
      if (!(e instanceof EdgewiseError)) throw e;
      steps.push({ op, error: mask(e.message, session, answerId) });
    }
  }
  const receipts = log.entries.map((entry) => ({
    tool: entry.tool_name,
    reason: entry.reason_code,
    body: clean(ReceiptLog.body(entry), s?.id ?? null, answerId) as Record<string, unknown>,
  }));
  assert.equal(log.verify(), null, "the receipt chain holds");
  return { steps, receipts };
}

describe("regions with an exclude", () => {
  const extra = (id: string): ScopeJson => {
    const json = parity.extra_scopes.find((x) => x.id === id);
    assert.ok(json, `no extra scope ${id}`);
    return json;
  };

  test("the bad scopes include every exclude compile error and an exclude that compiles", () => {
    const excludes = parity.bad_scopes.filter(({ scope }) => scope.region?.exclude);
    assert.equal(excludes.length, 5);
    assert.deepEqual(
      excludes.map(({ error }) => error === null),
      [false, false, false, false, true],
    );
  });

  test("the fenced region has the id and the members, at the same depths, that Python computes", () => {
    const scope = compileScope(extra("fenced"), engine.schema);
    assert.equal(scope.regionId, parity.fenced.region_id);
    const got = sortedBy([...compute(engine.db, engine.schema, scope)], ([id]) => id);
    assert.deepEqual(got, parity.fenced.members);
    // The exclude is real: nothing whose home is LNT, though QRY and TLY link to it.
    assert.ok(got.length > 100);
    assert.ok(got.every(([id]) => !id.startsWith("Ticket:LNT-") && id !== "Project:LNT"));
  });

  test("a missing excluded start and a start inside the exclude are refused with Python's message", () => {
    assert.equal(parity.region_errors.length, 2);
    for (const { scope, error } of parity.region_errors) {
      assert.ok(error, "every case must be refused");
      assert.throws(() => compute(engine.db, engine.schema, compileScope(scope, engine.schema)), (e: unknown) => {
        assert.ok(e instanceof RegionError);
        assert.equal(e.message, error);
        return true;
      });
    }
  });
});

describe("walks: every demo question under every demo scope", () => {
  test("the Python side recorded 20 questions under each of 3 demo scopes, a tight one and a fenced one", () => {
    assert.equal(parity.transcripts.length, 100);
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
