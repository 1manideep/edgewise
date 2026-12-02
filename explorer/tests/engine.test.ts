// The pieces under the walker, each checked on its own: Python semantics against Python's own output,
// SHA-256 against node:crypto, the receipt chain against tampering, and the load into Relate.

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { before, describe, test } from "node:test";
import { connect, type Edge } from "../src/engine/provenance.ts";
import {
  canonicalJson,
  cmpStr,
  pyFloatJson,
  pyFloatRepr,
  pyLen,
  pyRstrip,
  pySlice,
  pySplit,
  pyStrip,
  sorted,
} from "../src/engine/py.ts";
import { GENESIS_HASH, ReceiptLog, UNSIGNED } from "../src/engine/receipts.ts";
import { loadBundle, RelateError, RelateWasm, type Bundle } from "../src/engine/relate.ts";
import { sha256Hex } from "../src/engine/sha256.ts";
import { pyRound, rrf } from "../src/engine/walker.ts";
import { demoBundle, pythonParity, relateDb } from "./helpers.ts";

interface PythonCases {
  round4: [number, number][];
  float_json: [number, string][];
  float_repr: [number, string][];
  canonical: [unknown, string][];
  rrf: [string[][], [string, number][]][];
  whitespace: [string, string, string, string[]][];
  sorted: string[];
}

let py: PythonCases;

before(() => {
  py = (pythonParity() as { python: PythonCases }).python;
});

describe("Python semantics, checked against Python", () => {
  test("round(x, 4) rounds half to even on the exact binary value", () => {
    assert.ok(py.round4.length > 300);
    for (const [x, want] of py.round4) assert.equal(pyRound(x, 4), want, String(x));
  });

  test("reciprocal rank fusion, k = 60", () => {
    for (const [lists, want] of py.rrf) {
      assert.deepEqual(
        rrf(lists).map(([n, score]) => [n, Number(score.toFixed(12))]),
        want,
        JSON.stringify(lists),
      );
    }
  });

  test("pydantic's JSON for floats", () => {
    for (const [x, want] of py.float_json) assert.equal(pyFloatJson(x), want, String(x));
  });

  test("repr() of floats", () => {
    for (const [x, want] of py.float_repr) assert.equal(pyFloatRepr(x), want, String(x));
  });

  test("json.dumps(sort_keys=True), the receipt hash input", () => {
    for (const [obj, want] of py.canonical) assert.equal(canonicalJson(obj), want);
  });

  test("strip, rstrip and split use Python's whitespace, not JavaScript's", () => {
    for (const [text, strip, rstrip, split] of py.whitespace) {
      assert.equal(pyStrip(text), strip, JSON.stringify(text));
      assert.equal(pyRstrip(text), rstrip, JSON.stringify(text));
      assert.deepEqual(pySplit(text), split, JSON.stringify(text));
    }
  });

  test("strings sort by code point, astral characters included", () => {
    const shuffled = [...py.sorted].reverse();
    assert.deepEqual(sorted(shuffled), py.sorted);
    // UTF-16 order would put U+1F600 (a surrogate pair) before U+FF5E.
    assert.equal(cmpStr("\u{1F600}", "～"), 1);
  });

  test("length and slicing count code points", () => {
    assert.equal(pyLen("a\u{1F600}b"), 3);
    assert.equal(pySlice("a\u{1F600}b", 2), "a\u{1F600}");
    assert.equal(pySlice("abc", 0), "");
  });
});

describe("SHA-256", () => {
  test("matches node:crypto on edge lengths and on text outside ASCII", () => {
    const texts = ["", "abc", "a".repeat(55), "a".repeat(56), "a".repeat(64), "a".repeat(1000), "東京 \u{1F600} naïve"];
    for (const text of texts) {
      assert.equal(sha256Hex(text), createHash("sha256").update(text, "utf8").digest("hex"), `${text.length} chars`);
    }
  });
});

describe("receipt chain", () => {
  function sample(): ReceiptLog {
    let t = 1_700_000_000;
    const log = new ReceiptLog("browser://explorer", "edgewise://demo-seed-7", () => t++);
    log.append("begin", { tool: "begin", budget: { hops_left: 8 } }, "OK");
    log.append("find", { tool: "find", refused: "That label is outside your scope." }, "REFUSED");
    log.append("end", { tool: "end" }, "OK");
    return log;
  }

  test("entries chain from the genesis hash and hold", () => {
    const log = sample();
    assert.equal(log.entries[0]?.prev_hash, GENESIS_HASH);
    assert.equal(log.entries[1]?.prev_hash, log.entries[0]?.entry_hash);
    assert.ok(log.entries.every((e) => e.token_id === UNSIGNED && e.decision === "RESULT"));
    assert.equal(log.verify(), null);
  });

  test("the hash is SHA-256 of the canonical entry", () => {
    const log = sample();
    const e = log.entries[0];
    assert.ok(e);
    const { entry_hash, ...rest } = e;
    const want = createHash("sha256").update(canonicalJson(rest), "utf8").digest("hex");
    assert.equal(entry_hash, want);
  });

  test("an edited, dropped or reordered entry is found", () => {
    const edited = sample();
    (edited.entries[1] as { reason_code: string }).reason_code = "OK";
    assert.equal(edited.verify(), 1);

    const dropped = sample();
    dropped.entries.splice(1, 1);
    assert.equal(dropped.verify(), 1);

    const swapped = sample();
    const [a, b] = [swapped.entries[0], swapped.entries[1]];
    assert.ok(a && b);
    swapped.entries[0] = b;
    swapped.entries[1] = a;
    assert.equal(swapped.verify(), 0);
  });
});

describe("why-paths", () => {
  test("cited nodes join over walked edges, in path order", () => {
    const walked: Edge[] = [
      ["Ticket:A", "IN_PROJECT", "Project:P"],
      ["Ticket:B", "IN_PROJECT", "Project:P"],
      ["Ticket:A", "IN_PROJECT", "Project:P"],
    ];
    assert.deepEqual(connect(["Ticket:A", "Ticket:B"], walked), [
      ["Ticket:A", "Project:P", "Ticket:B"],
      [
        ["Ticket:A", "IN_PROJECT", "Project:P"],
        ["Ticket:B", "IN_PROJECT", "Project:P"],
      ],
    ]);
  });

  test("a cited node the walk never reached stands alone", () => {
    assert.deepEqual(connect(["Ticket:A", "Doc:Z"], [["Ticket:A", "IN_PROJECT", "Project:P"]]), [
      ["Ticket:A", "Doc:Z"],
      [],
    ]);
  });
});

describe("loading the demo store into Relate", () => {
  test("every node, edge and index lands", () => {
    const bundle = demoBundle();
    const db = new RelateWasm(relateDb());
    const report = loadBundle(db, bundle);
    assert.equal(report.nodes, 285);
    assert.equal(report.edges, 612);
    const count = (q: string): unknown => db.run(q, {})[0]?.n;
    assert.equal(count("MATCH (n) WHERE NOT n:EdgewiseMeta RETURN count(n) AS n"), 285);
    assert.equal(count("MATCH ()-[r]->() RETURN count(r) AS n"), 612);
    assert.equal(count("MATCH (m:EdgewiseMeta) RETURN count(m) AS n"), 1);
  });

  test("Relate's errors come back as RelateError, not as a crash", () => {
    const db = new RelateWasm(relateDb());
    assert.throws(() => db.run("MATCH (n RETURN n", {}), RelateError);
    assert.throws(() => db.run("CALL db.index.fulltext.queryNodes('nope', 'x') YIELD node RETURN node", {}), RelateError);
  });

  test("a bundle in another format is refused", () => {
    const db = new RelateWasm(relateDb());
    assert.throws(() => loadBundle(db, { ...demoBundle(), format: "edgewise-explorer/0" } as unknown as Bundle), /format/);
  });
});
