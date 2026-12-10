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
import * as query from "../src/engine/query.ts";
import { RegionIndex, tokens } from "../src/engine/region-index.ts";
import { fulltextIndexDdl, loadBundle, RelateError, RelateWasm, type Bundle } from "../src/engine/relate.ts";
import { sha256Hex } from "../src/engine/sha256.ts";
import { ensure, membersDigest, openRegion, RegionError } from "../src/engine/regions.ts";
import { clean, render } from "../src/engine/render.ts";
import { Schema } from "../src/engine/schema.ts";
import { compileScope, type Direction, type ScopeJson } from "../src/engine/scope.ts";
import { escapeId } from "../src/engine/visible.ts";
import { citedId, cutNote, EdgewiseError, namedTypes, NOTHING_MATCHED, pyRound, rrf, stem, Walker } from "../src/engine/walker.ts";
import { demoBundle, demoEngine, pythonParity, relateDb } from "./helpers.ts";

interface PythonCases {
  round4: [number, number][];
  float_json: [number, string][];
  float_repr: [number, string][];
  canonical: [unknown, string][];
  rrf: [string[][], [string, number][]][];
  whitespace: [string, string, string, string[]][];
  visible: [string, string, string][];
  sorted: string[];
  link_types: string[];
  named_types: [string, string[]][];
  cut_notes: [string, [string, Direction, string][], string[], string[], string][];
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

  test("invisible characters are dropped from text and escaped in ids, byte for byte as in Python", () => {
    assert.ok(py.visible.length >= 6);
    for (const [text, cleaned, id] of py.visible) {
      assert.equal(clean(text), cleaned, JSON.stringify(text));
      assert.equal(escapeId(text), id, JSON.stringify(text));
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

describe("link types a goal names", () => {
  test("the same types as Python, in the order given, for every goal", () => {
    assert.ok(py.named_types.length >= 10);
    for (const [goal, want] of py.named_types) assert.deepEqual(namedTypes(goal, py.link_types), want, goal);
  });

  test("verb forms meet at one stem; a quoted title and a short word name nothing", () => {
    for (const w of ["block", "blocks", "blocked", "blocker", "blockers", "blocking"]) assert.equal(stem(w), "block", w);
    assert.equal(stem("assignee"), "assign");
    assert.equal(stem("decision"), stem("DECIDED"));
    assert.equal(stem("bus"), "bus", "three letters always stay");
    assert.equal(stem("class"), "class", "a double s is not a plural");
    assert.deepEqual(namedTypes('the ticket "Blocks the export"', ["BLOCKS", "IN_PROJECT"]), []);
    assert.deepEqual(namedTypes("who is it assigned to", ["IN_PROJECT", "ASSIGNED_TO"]), ["ASSIGNED_TO"]);
  });

  test("find's cut line reads as Python's, with and without named links left", () => {
    assert.ok(py.cut_notes.length >= 5);
    const forms = new Set<string>();
    for (const [node, links, shown, named, want] of py.cut_notes) {
      assert.equal(cutNote(node, links, shown.map((type) => ({ type })), named), want);
      forms.add(want.endsWith("walk it to see them.") ? (want.includes(" of type ") ? "counted" : "plain") : "none");
    }
    assert.deepEqual([...forms].sort(), ["counted", "none", "plain"]);
  });
});

describe("citing by bare key", () => {
  const s = { seen: new Set(["Ticket:QRY-49", "Ticket:TLY-7", "Doc:TLY-7", "Project:QRY"]) };
  const refused = (cited: unknown, message: string) =>
    assert.throws(() => citedId(s, cited), (e: unknown) => e instanceof EdgewiseError && e.message === message);

  test("a returned id is cited as written, and its bare key names it", () => {
    assert.equal(citedId(s, "Ticket:QRY-49"), "Ticket:QRY-49");
    assert.equal(citedId(s, "QRY-49"), "Ticket:QRY-49");
    assert.equal(citedId(s, "QRY"), "Project:QRY");
  });

  test("a key two returned ids share is named back, not guessed", () => {
    refused("TLY-7", "'TLY-7' is the key of 2 ids returned in this session (Doc:TLY-7, Ticket:TLY-7); cite one of them in full.");
  });

  test("anything else gets the one refusal: unseen keys, other cases, labels, empty text", () => {
    for (const cited of ["QRY-50", "qry-49", "Ticket", "", "Ticket:QRY-4"]) {
      refused(cited, `You can only cite ids returned in this session; '${cited}' was not.`);
    }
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

describe("regions", () => {
  const scopeOf = (id: string, schema: ReturnType<typeof demoEngine>["schema"], bundle: Bundle) =>
    compileScope((bundle.scopes.find((s) => s.scope.id === id) as Bundle["scopes"][number]).scope, schema);

  test("each demo scope's region id is the one Python computes from its rule", () => {
    const { schema, bundle } = demoEngine();
    // From the Python engine: CompiledScope.region_id for the committed scope files.
    const python = { "no-people": "no-people@4d2a7bd34ef8", open: "open@c01172340644", "project-only": "project-only@81c0f9127cc6" };
    for (const [id, regionId] of Object.entries(python)) {
      const scope = scopeOf(id, schema, bundle);
      assert.equal(scope.regionId, regionId);
      assert.equal(scope.regionId, `${id}@${sha256Hex(scope.rule).slice(0, 12)}`);
    }
  });

  test("a start-less region is every node of the allowed labels, written once and checked at open", () => {
    const { db, schema, bundle } = demoEngine();
    const scope = scopeOf("no-people", schema, bundle);
    const [region, wrote] = ensure(db, schema, scope);
    assert.equal(wrote, true);
    assert.equal(region.members, 273);
    assert.deepEqual(ensure(db, schema, scope)[1], false, "the same rule on the same data is not written again");
    const [, ids] = openRegion(db, scope);
    assert.equal(ids.size, 273);
    assert.ok([...ids].every((id) => !id.startsWith("Person:")), "no person is a member");
    assert.equal(membersDigest(ids), region.members_digest);
    // A SEES link added behind the region's back fails the digest check at the next open.
    db.run(`MATCH (g:EwRegion {id: $rid}) MATCH (n:Person) WITH g, n LIMIT 1 CREATE (g)-[:SEES]->(n)`, { rid: scope.regionId });
    assert.throws(() => openRegion(db, scope), RegionError);
  });

  test("the second check drops a node joined to the region after open, and the receipt raises REGION_GUARD", () => {
    const { db, schema, bundle } = demoEngine();
    const scope = scopeOf("no-people", schema, bundle);
    const ew = new Walker(db, schema, { agent: "test", scope, store_id: bundle.store.store_id });
    const clean = ew.find("ZZ-9 guard probe");
    const before = ew.log.entries[ew.log.entries.length - 1];
    assert.equal(before ? ReceiptLog.body(before).alarm : "none", undefined);
    // A ticket the region did not hold when the walker opened, joined to it after: the Cypher join
    // (layer one) now matches it, the member set loaded at open (layer two) does not.
    db.run(`CREATE (n:Ticket {_id: "Ticket:ZZ-9", key: "ZZ-9", title: "Guard probe", status: "open", priority: "low"})`, {});
    db.run(`MATCH (g:EwRegion {id: $rid}) MATCH (n:Ticket {_id: "Ticket:ZZ-9"}) CREATE (g)-[:SEES]->(n)`, { rid: scope.regionId });
    const joined = db.run(`MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Ticket {_id: "Ticket:ZZ-9"}) RETURN count(n) AS n`, { rid: scope.regionId });
    assert.equal(joined[0]?.n, 1, "layer one would let it through");
    const r = ew.find("ZZ-9 guard probe", { session: clean.session_id });
    assert.ok(r.nodes.every((n) => n.id !== "Ticket:ZZ-9"), "the node is never returned");
    const entry = ew.log.entries[ew.log.entries.length - 1];
    assert.ok(entry);
    const body = ReceiptLog.body(entry);
    assert.equal(body.alarm, "REGION_GUARD");
    assert.ok(Number(body.dropped) >= 1, String(body.dropped));
    assert.equal(entry.reason_code, "OK");
    assert.equal(ew.log.verify(), null);
    // The alarm belongs to the call that dropped: a call that drops nothing has none.
    const member = [...ew.members].find((id) => id.startsWith("Ticket:")) as string;
    const w = ew.walk(member, { session: clean.session_id });
    assert.ok(w.edges.every((e) => e.node.id !== "Ticket:ZZ-9"));
    const next = ew.log.entries[ew.log.entries.length - 1];
    assert.ok(next);
    assert.equal(ReceiptLog.body(next).alarm, undefined);
  });
});

describe("ranking reads the region alone", () => {
  // The verifier's repro (tests/test_region_rank.py, test_h1_hidden_text_cannot_reorder_find): two stores
  // with the same region of three commits, whose twenty hidden commits say different things. Searched
  // on the store, BM25 counts the hidden ones too and their words reorder the members; find searches
  // the region index, so what it returns cannot tell the two stores apart.
  const near: ScopeJson = {
    id: "near",
    description: "",
    labels: ["Project", "Ticket", "Decision", "Commit"],
    relationships: { IN_PROJECT: "in", DECIDED_IN: "in", FIXES: "in" },
    properties: {},
    limits: { max_hops_per_session: 8, max_items_per_session: 25, max_chars_per_session: 12000, max_items_per_call: 10 },
    region: { start: ["Project:IN"], depth: 2 },
  };
  const inside = ["falcon fix", "export fix", "falcon export cleanup of the long thing here"];

  function store(outside: string): { db: RelateWasm; walker: Walker } {
    const demo = demoBundle();
    const db = new RelateWasm(relateDb());
    const decisions = inside.map((text, i) => ({ _id: `Decision:D-${i + 1}`, id: `D-${i + 1}`, text }));
    const commits = inside.map((message, i) => ({ _id: `Commit:c${i + 1}`, sha: `c${i + 1}`, message }));
    const hidden = Array.from({ length: 20 }, (_, i) => String(i).padStart(2, "0"));
    loadBundle(db, {
      ...demo,
      scopes: [],
      questions: [],
      nodes: {
        Project: [
          { _id: "Project:IN", key: "IN", name: "In" },
          { _id: "Project:OUT", key: "OUT", name: "Out" },
        ],
        Ticket: [
          { _id: "Ticket:IN-1", key: "IN-1", title: "t" },
          { _id: "Ticket:OUT-1", key: "OUT-1", title: "t" },
        ],
        Decision: [...decisions, ...hidden.map((n) => ({ _id: `Decision:X-${n}`, id: `X-${n}`, text: outside }))],
        Commit: [...commits, ...hidden.map((n) => ({ _id: `Commit:x${n}`, sha: `x${n}`, message: outside }))],
      },
      edges: {
        IN_PROJECT: [
          ["Ticket:IN-1", "Project:IN"],
          ["Ticket:OUT-1", "Project:OUT"],
        ],
        DECIDED_IN: [
          ...decisions.map((d): [string, string] => [d._id, "Ticket:IN-1"]),
          ...hidden.map((n): [string, string] => [`Decision:X-${n}`, "Ticket:OUT-1"]),
        ],
        FIXES: [
          ...commits.map((c): [string, string] => [c._id, "Ticket:IN-1"]),
          ...hidden.map((n): [string, string] => [`Commit:x${n}`, "Ticket:OUT-1"]),
        ],
      },
    });
    const schema = new Schema(demo.schema);
    const walker = new Walker(db, schema, { agent: "h1", scope: compileScope(near, schema), store_id: demo.store.store_id });
    return { db, walker };
  }

  function onStore(db: RelateWasm, regionId: string): string[] {
    const rows = db.run(
      "MATCH (:EwRegion {id: $rid})-[:SEES]->(n:Commit) SEARCH n IN (FULLTEXT INDEX ft_Commit_message FOR $q LIMIT 3) " +
        "SCORE AS score RETURN n._id AS id, score ORDER BY score DESC, id",
      { rid: regionId, q: '"falcon" "export"' },
    );
    return rows.map((r) => String(r.id));
  }

  test("hidden text reorders a search on the store, and nothing find returns", () => {
    const plain = store("unrelated change");
    const loaded = store("falcon falcon");
    const read = (w: Walker): string[] =>
      ["Decision", "Commit"].map((label) =>
        render(w.find("falcon export", { labels: [label], k: 3 })).replace(/session [0-9a-f]{8}/g, "session S"),
      );
    const seen = read(plain.walker);
    assert.deepEqual(read(loaded.walker), seen);
    assert.match(seen[1] ?? "", /Commit:c3[^\n]*\n[^\n]*Commit:c1[^\n]*\n[^\n]*Commit:c2/);
    assert.deepEqual(onStore(plain.db, plain.walker.scope.regionId), ["Commit:c3", "Commit:c1", "Commit:c2"]);
    assert.deepEqual(onStore(loaded.db, loaded.walker.scope.regionId), ["Commit:c2", "Commit:c3", "Commit:c1"]);
  });
});

describe("a quoted word the analyzer reads as several tokens", () => {
  // Relate 1.5.0 refused such a word; Relate 1.6.0 searches it as a phrase. The page keeps 1.5.0's
  // reading (region-index.ts), as the Python engine's postings do. Each word with what Relate 1.5.0 did
  // with it, quoted, under the english analyzer: "refused" when it failed the statement with "a literal
  // term the analyzer reads as several is a phrase, which is not supported".
  const WORDS: [string, "refused" | "one" | "none"][] = [
    ["ab", "one"],
    ["zq", "one"],
    ["e2e", "one"],
    ["ab_cd", "one"],
    ["café", "one"],
    ["αβγ", "one"],
    ["한국어", "one"],
    ["ab²cd", "one"],
    ["the中", "one"],
    ["中the", "one"],
    ["theアthe", "one"],
    ["the", "none"],
    ["アb", "refused"],
    ["abアイ", "refused"],
    ["abアab", "refused"],
    ["a中b", "refused"],
    ["x中", "refused"],
    ["中文", "refused"],
    ["日本語", "refused"],
    ["ひらがな", "refused"],
    ["i̇stanbul", "refused"],
  ];
  const ERROR = (word: string): string =>
    `syntax error: Invalid fulltext query term '${word}': a literal term the analyzer reads as several is a phrase, which is not supported`;
  const near: ScopeJson = {
    id: "near",
    description: "",
    labels: ["Project", "Ticket", "Commit"],
    relationships: { IN_PROJECT: "in", FIXES: "in" },
    properties: {},
    limits: { max_hops_per_session: 8, max_items_per_session: 25, max_chars_per_session: 12000, max_items_per_call: 10 },
    region: { start: ["Project:IN"], depth: 2 },
  };
  const messages = ["falcon アb release", "falcon export", "abアイ falcon"];

  function store(): { db: RelateWasm; walker: Walker } {
    const demo = demoBundle();
    const db = new RelateWasm(relateDb());
    const commits = messages.map((message, i) => ({ _id: `Commit:c${i + 1}`, sha: `c${i + 1}`, message }));
    loadBundle(db, {
      ...demo,
      scopes: [],
      questions: [],
      nodes: {
        Project: [{ _id: "Project:IN", key: "IN", name: "In" }],
        Ticket: [{ _id: "Ticket:IN-1", key: "IN-1", title: "t" }],
        Commit: commits,
      },
      edges: {
        IN_PROJECT: [["Ticket:IN-1", "Project:IN"]],
        FIXES: commits.map((c): [string, string] => [c._id, "Ticket:IN-1"]),
      },
    });
    const schema = new Schema(demo.schema);
    const walker = new Walker(db, schema, { agent: "w", scope: compileScope(near, schema), store_id: demo.store.store_id });
    return { db, walker };
  }

  test("each word reads as Relate 1.5.0 read it: several tokens exactly where it refused", () => {
    const open = (): RelateWasm => new RelateWasm(relateDb());
    for (const [word, want] of WORDS) {
      assert.equal(tokens(open, "english", word), want === "refused" ? "several" : want, word);
    }
  });

  test("Relate 1.6.0 itself answers such a word, as a phrase", () => {
    const db = new RelateWasm(relateDb());
    db.run("CREATE (n:T {t: 'falcon アb release'})");
    db.run(fulltextIndexDdl("T", "t", "english"));
    const rows = db.run("MATCH (n:T) SEARCH n IN (FULLTEXT INDEX ft_T_t FOR $q LIMIT 5) SCORE AS s RETURN n.t AS t", {
      q: '"アb"',
    });
    assert.deepEqual(rows, [{ t: "falcon アb release" }]);
  });

  test("the region index refuses it with 1.5.0's error, naming the first such word, and answers the rest", () => {
    const { db } = store();
    const schema = new Schema(demoBundle().schema);
    const scope = compileScope(near, schema);
    const index = new RegionIndex(
      () => db.fresh(),
      scope,
      () => messages.map((message, i) => ({ id: `Commit:c${i + 1}`, props: { sha: `c${i + 1}`, message } })),
      "english",
    );
    assert.throws(() => index.keyword("Commit", "message", ["falcon", "abアイ", "アb"], 10), new RelateError(ERROR("abアイ")));
    assert.throws(() => index.keyword("Commit", "message", ["アb"], 1), new RelateError(ERROR("アb")));
    const rows = index.keyword("Commit", "message", ["falcon", "release"], 10);
    const direct = index.run(["Commit"], query.fulltextSearch(scope, "Commit", "message"), { q: '"falcon" "release"', k: 10 });
    assert.deepEqual(rows, direct);
    assert.deepEqual(
      rows.map((r) => r.id),
      ["Commit:c1", "Commit:c2", "Commit:c3"],
    );
  });

  test("find drops the word and searches the others, as under Relate 1.5.0", () => {
    const read = (text: string): string => render(store().walker.find(text, { labels: ["Commit"], k: 3 })).replace(/session [0-9a-f]{8}/g, "session S");
    assert.equal(read("falcon アb"), read("falcon"));
    assert.equal(read("アb abアイ"), read("nothingatall"));
    assert.ok(read("アb abアイ").includes(NOTHING_MATCHED), read("アb abアイ"));
    assert.ok(read("falcon アb").includes("Commit:c1"), read("falcon アb"));
  });
});
