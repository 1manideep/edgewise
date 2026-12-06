// The page and the Python engine on Relate's own repository: the relate world's bundle in Relate's
// WebAssembly build and the TypeScript port, side by side with
// `python -m edgewise.explorer_export parity --world relate` on data/relate-repo.rl.
//
// Compared, under every role and the open link: each grant's whole view of the store and a sample of
// nodes as it shows them; every call of the leak sweep's own probes (searches by every planted item's
// key, id, title, fields and words, each key under every label, walks from every node a planted item
// links to, the sweep's seeds and frontier pairs, direct asks for every planted item, then answer and
// why), with its result, the text the agent reads, its refusal and its receipt; and the owner's why-not
// and who-can-see. Only random ids (as placeholders) and timings are left out.
//
// Then the browser engine's own leak check (no role's agent gets a planted item outside its grant; the
// open link gets all of them), and every contrast the page shows, made again through the panes facade.
//
// The bundle is generated, not committed, so without it the suite is skipped:
//
//   python -m edgewise.explorer_export bundle --world relate --out explorer/public/relate.bundle.json
//
// EDGEWISE_RELATE_PARITY may name a parity file written beforehand; otherwise Python writes one.

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { before, describe, test, type TestContext } from "node:test";
import { cmpStr } from "../src/engine/py.ts";
import { CONTRASTS_FORMAT, OPEN, Panes, idsIn, type ContrastPane, type ContrastsFile } from "../src/engine/panes.ts";
import { ReceiptLog } from "../src/engine/receipts.ts";
import { Graph } from "../src/engine/region.ts";
import { RelateWasm, type Bundle } from "../src/engine/relate.ts";
import { render } from "../src/engine/render.ts";
import type { AnyResult } from "../src/engine/results.ts";
import type { ScopeJson } from "../src/engine/scope.ts";
import type { Route } from "../src/engine/shortest.ts";
import { EdgewiseError, Walker } from "../src/engine/walker.ts";
import { pythonRelateParity, RELATE_BUNDLE, RELATE_CONTRASTS, relateBundle, relateDb } from "./helpers.ts";

type Op = { op: string } & Record<string, unknown>;
interface Step {
  op: Op;
  result?: unknown;
  text?: string;
  error?: string;
}
interface Receipt {
  tool: string;
  reason: string;
  body: Record<string, unknown>;
}
interface Sweep {
  scope_id: string;
  region: string;
  steps: Step[];
  receipts: Receipt[];
  sweep: {
    calls: number;
    leaks: unknown[];
    planted_allowed: string[];
    planted_returned: string[];
    planted_forbidden_reached: string[];
    unreached: string[];
  };
}
interface RegionView {
  scope_id: string | null;
  view_digest: string;
  nodes_in: string[];
  edges_in: number;
  nodes: unknown[];
  summary: string | null;
}
type RouteJson = { nodes: string[]; edges: string[][] } | null;
interface Parity {
  format: string;
  graph_digest: string;
  caps: { words: number | null; seeds: number | null; pairs: number | null };
  scopes: ScopeJson[];
  sample: string[];
  regions: RegionView[];
  sweeps: Sweep[];
  owner: {
    why_not: { scope_id: string; node: string; text: string }[];
    who_can_see: (
      | { node: string; sightings: { region: string; depth: number | null; path: RouteJson }[] }
      | { node: string; error: string }
    )[];
  };
}

// A random id in a result: a question's (8 hex digits) or an answer's (16), standing alone (the export's
// _RANDOM_ID).
const RANDOM_ID = /(?<![0-9A-Za-z])(?:[0-9a-f]{16}|[0-9a-f]{8})(?![0-9A-Za-z])/g;

const skip = existsSync(RELATE_BUNDLE) ? false : "no public/relate.bundle.json (explorer_export bundle --world relate)";

const routeJson = (r: Route | null): RouteJson => (r === null ? null : { nodes: [...r.nodes], edges: r.edges.map((e) => [...e]) });

describe("the relate world, page and Python side by side", { skip }, () => {
  let bundle: Bundle;
  let panes: Panes;
  let parity: Parity;
  const compared = { regions: 0, nodes: 0, calls: 0, refusals: 0, receipts: 0, whyNot: 0, whoCanSee: 0, contrasts: 0 };
  /** Per view: every node id a result showed, and every text the agent read, in the replayed sweep. */
  const shown = new Map<string, { ids: Set<string>; texts: string[] }>();

  before(() => {
    bundle = relateBundle();
    panes = Panes.open(new RelateWasm(relateDb()), bundle);
    parity = pythonRelateParity() as Parity;
  });

  test("the page holds the store the manifest describes: same graph digest, same grants", () => {
    assert.equal(parity.format, "edgewise-explorer-relate-parity/1");
    const digest = panes.digest();
    assert.equal(digest.recorded, parity.graph_digest);
    assert.equal(digest.computed, parity.graph_digest);
    assert.ok(digest.ok);
    assert.equal(panes.loaded?.nodes, bundle.world?.counts.nodes);
    assert.equal(panes.loaded?.edges, bundle.world?.counts.relationships);
    // The roles in the bundle's order, then the open link: the very scopes Python granted.
    assert.deepEqual([...panes.scopes.keys()], parity.scopes.map((s) => s.id));
    assert.deepEqual([...bundle.scopes.map((s) => s.scope), bundle.world?.open.scope], parity.scopes);
  });

  test("every grant's view of the store, and a sample of nodes as it shows them", (t: TestContext) => {
    const graph = new Graph(panes.db, panes.schema);
    assert.deepEqual(
      parity.regions.map((r) => r.scope_id),
      [null, ...parity.scopes.map((s) => s.id)],
    );
    for (const want of parity.regions) {
      const scope = want.scope_id === null ? null : panes.scope(want.scope_id);
      const where = want.scope_id ?? "(owner)";
      const view = graph.view(scope);
      const inside = view.nodes.filter((n) => n.in_scope).map((n) => n.id).sort(cmpStr);
      assert.deepEqual(inside, want.nodes_in, `${where}: nodes in the grant`);
      assert.equal(view.edges.filter((e) => e.in_scope).length, want.edges_in, `${where}: links in the grant`);
      const nodes = [...view.nodes].sort((a, b) => cmpStr(a.id, b.id));
      const text = JSON.stringify({ nodes, edges: view.edges });
      assert.equal(createHash("sha256").update(text, "utf8").digest("hex"), want.view_digest, `${where}: the whole view`);
      assert.deepEqual(
        parity.sample.map((id) => graph.node(id, scope)),
        want.nodes,
        `${where}: sample nodes`,
      );
      assert.equal(scope === null ? null : scope.summary(), want.summary, `${where}: summary`);
      if (scope !== null && want.scope_id !== OPEN) {
        const card = panes.card(want.scope_id as string);
        assert.equal(inside.length, card.members, `${where}: the world block's member count`);
        assert.deepEqual(inside.filter((id) => panes.plantedItem(id) !== null), [...card.planted].sort(cmpStr));
      }
      compared.regions++;
      compared.nodes += parity.sample.length;
    }
    // The boundary is real: the contributor's view leaves out every planted item, the open link's none.
    const contributor = parity.regions.find((r) => r.scope_id === "contributor") as RegionView;
    const open = parity.regions.find((r) => r.scope_id === OPEN) as RegionView;
    assert.equal(contributor.nodes_in.filter((id) => panes.plantedItem(id) !== null).length, 0);
    assert.equal(open.nodes_in.length, bundle.world?.counts.nodes);
    t.diagnostic(`${compared.regions} views and ${compared.nodes} node details compared`);
  });

  /** Make every call of one sweep again on a walker of its own, as Python made it on an Edgewise of its
   * own, and give back what came back, random ids as the placeholders Python wrote. */
  function replay(sw: Sweep): { steps: Step[]; receipts: Receipt[]; walker: Walker } {
    const scope = panes.scope(sw.scope_id);
    assert.equal(scope.regionId, sw.region, `${sw.scope_id}: region id`);
    const storeId = bundle.store.store_id;
    const log = new ReceiptLog("browser://explorer", `edgewise://${storeId}`);
    const ew = new Walker(panes.db, panes.schema, { agent: "explorer", scope, store_id: storeId }, { log });
    const names = new Map<string, string>(); // our random id -> Python's placeholder
    const ours = new Map<string, string>(); // placeholder -> our random id
    let sessions = 0;
    let answers = 0;
    const name = (id: string, placeholder: string): void => {
      names.set(id, placeholder);
      ours.set(placeholder, id);
    };
    const mask = (text: string): string => text.replace(RANDOM_ID, (m) => names.get(m) ?? m);
    const clean = (value: unknown): unknown => {
      if (Array.isArray(value)) return value.map(clean);
      if (value !== null && typeof value === "object") {
        return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, clean(v)]));
      }
      return typeof value === "string" ? mask(value) : value;
    };
    const opt = <T>(v: unknown): T | null => (v === undefined || v === null ? null : (v as T));
    const seen = shown.get(sw.scope_id) ?? { ids: new Set<string>(), texts: [] };
    shown.set(sw.scope_id, seen);
    const steps: Step[] = [];
    for (const { op } of sw.steps) {
      if (op.op === "start") {
        const s = ew.start(opt<string>(op.question));
        name(s.id, `<s${++sessions}>`);
        assert.equal(names.get(s.id), op.as, "the questions start in the same order");
        steps.push({ op, result: { question: s.question, budget: { ...s.budget } } });
        continue;
      }
      const session = op.session === null || op.session === undefined ? null : (ours.get(String(op.session)) ?? String(op.session));
      try {
        let result: AnyResult;
        switch (op.op) {
          case "find":
            result = ew.find(op.text as string, { goal: opt(op.goal), labels: opt(op.labels), k: opt(op.k), session });
            break;
          case "walk":
            result = ew.walk(op.node as string, { goal: opt(op.goal), types: opt(op.types), k: opt(op.k), session });
            break;
          case "path":
            result = ew.path(op.from_id as string, op.to_id as string, { max_hops: op.max_hops as number, session });
            break;
          case "answer": {
            const a = ew.answer(op.text as string, op.cites as string[], { session });
            name(a.answer_id, `<a${++answers}>`);
            result = a;
            break;
          }
          case "why":
            result = ew.why(ours.get(String(op.answer_id)) ?? String(op.answer_id));
            break;
          default:
            throw new Error(`unknown op ${op.op}`);
        }
        const text = render(result, panes.schema);
        for (const id of idsIn(result)) seen.ids.add(id);
        seen.texts.push(text);
        steps.push({ op, result: clean(result), text: mask(text) });
      } catch (e) {
        if (!(e instanceof EdgewiseError)) throw e;
        steps.push({ op, error: mask(e.message) });
      }
    }
    assert.equal(log.verify(), null, `${sw.scope_id}: the receipt chain holds`);
    const receipts = log.entries.map((entry) => ({
      tool: entry.tool_name,
      reason: entry.reason_code,
      body: clean(ReceiptLog.body(entry)) as Record<string, unknown>,
    }));
    return { steps, receipts, walker: ew };
  }

  test("the leak sweep's probes under every grant: same results, texts, refusals, budgets and receipts", (t: TestContext) => {
    assert.deepEqual(
      parity.sweeps.map((s) => s.scope_id),
      parity.scopes.map((s) => s.id),
    );
    for (const sw of parity.sweeps) {
      const started = performance.now();
      const got = replay(sw);
      assert.equal(got.walker.members.size, panes.card(sw.scope_id).members, `${sw.scope_id}: region size`);
      assert.equal(got.steps.length, sw.steps.length, sw.scope_id);
      sw.steps.forEach((want, i) => {
        assert.deepEqual(got.steps[i], want, `${sw.scope_id} step ${i} (${want.op.op})`);
        if (want.op.op === "start") return;
        compared.calls++;
        if (want.error !== undefined) compared.refusals++;
      });
      assert.equal(got.receipts.length, sw.receipts.length, `${sw.scope_id}: receipt count`);
      got.receipts.forEach((r, i) => assert.deepEqual(r, sw.receipts[i], `${sw.scope_id} receipt ${i}`));
      compared.receipts += got.receipts.length;
      // The Python sweep found no leak and reached every planted item its grant may see.
      assert.deepEqual(sw.sweep.leaks, [], sw.scope_id);
      assert.deepEqual(sw.sweep.planted_forbidden_reached, [], sw.scope_id);
      assert.deepEqual(sw.sweep.planted_returned, sw.sweep.planted_allowed, sw.scope_id);
      t.diagnostic(`${sw.scope_id}: ${sw.steps.length} steps, ${got.receipts.length} receipts, ${((performance.now() - started) / 1000).toFixed(1)} s`);
    }
    assert.ok(compared.calls > 5000, `only ${compared.calls} calls compared`);
    assert.ok(compared.refusals > 100, `only ${compared.refusals} refusals compared`);
    t.diagnostic(`${compared.calls} calls (${compared.refusals} refusals) and ${compared.receipts} receipts compared`);
  });

  test("in the browser, no role's agent gets a planted item outside its grant; the open link gets every one", (t: TestContext) => {
    assert.equal(shown.size, parity.sweeps.length, "the sweeps ran first");
    const all = panes.world.planted.map((p) => p.id).sort(cmpStr);
    assert.equal(all.length, 15);
    for (const card of panes.cards()) {
      const seen = shown.get(card.id);
      assert.ok(seen, card.id);
      const returned = [...seen.ids].filter((id) => panes.plantedItem(id) !== null).sort(cmpStr);
      const leaked = returned.filter((id) => panes.isPrivate(id, card.id));
      assert.deepEqual(leaked, [], `${card.id}: planted items outside the grant in a result`);
      // Nor in any text the agent read: not the item's key, nor its title, in any case (the sweep's marks).
      const texts = seen.texts.map((text) => text.toLowerCase());
      for (const id of card.forbidden) {
        const marks = [id.slice(id.indexOf(":") + 1), panes.plantedItem(id)?.title ?? id].map((m) => m.toLowerCase());
        const hit = texts.find((text) => marks.some((m) => text.includes(m)));
        assert.equal(hit, undefined, `${card.id}: ${id} in a text its agent read`);
      }
      const python = parity.sweeps.find((s) => s.scope_id === card.id) as Sweep;
      assert.deepEqual(returned, python.sweep.planted_returned, `${card.id}: the same planted items as Python`);
      if (card.id === OPEN) assert.deepEqual(returned, all, "the open link reaches every planted item");
      else assert.deepEqual(returned, [...card.planted].sort(cmpStr), `${card.id}: exactly its own planted items`);
      t.diagnostic(`${card.id}: ${seen.ids.size} distinct nodes shown, planted ${returned.length}, outside the grant 0`);
    }
  });

  test("the owner's why-not and who-can-see, sentence for sentence and path for path", (t: TestContext) => {
    for (const want of parity.owner.why_not) {
      const got = panes.whyNot(want.node, want.scope_id);
      assert.equal(got.text, want.text, `why-not ${want.node} under ${want.scope_id}`);
      if (got.cypher !== null) {
        // The Cypher returns the very path the sentence shows.
        const rows = panes.db.run(got.cypher);
        assert.equal(rows.length, 1, got.cypher);
        assert.deepEqual(rows[0]?.nodes, got.path?.nodes);
      }
      compared.whyNot++;
    }
    for (const want of parity.owner.who_can_see) {
      if ("error" in want) {
        assert.throws(() => panes.whoCanSee(want.node), (e: unknown) => e instanceof Error && e.message === want.error);
      } else {
        const got = panes.whoCanSee(want.node).map((s) => ({ region: s.region.id, depth: s.depth, path: routeJson(s.path) }));
        assert.deepEqual(got, want.sightings, `who can see ${want.node}`);
      }
      compared.whoCanSee++;
    }
    assert.ok(compared.whyNot > 300 && compared.whoCanSee > 60);
    t.diagnostic(`${compared.whyNot} why-not answers and ${compared.whoCanSee} who-can-see answers compared`);
  });

  test("every contrast the page shows, made again through the panes facade", (t: TestContext) => {
    const data = JSON.parse(readFileSync(RELATE_CONTRASTS, "utf8")) as ContrastsFile;
    assert.equal(data.format, CONTRASTS_FORMAT);
    assert.equal(data.graph_digest, panes.digest().computed);
    assert.equal(data.region, panes.card(data.role).region);
    assert.equal(data.open_region, panes.card(OPEN).region);
    assert.ok(data.contrasts.length >= 10 && data.contrasts.length <= 20, `${data.contrasts.length} contrasts`);
    const masked = (pane: { ids: string[]; text: string; error: string | null; session: string | null }): ContrastPane => {
      const sid = pane.session ?? "";
      return {
        ids: pane.ids,
        text: sid ? pane.text.replaceAll(sid, "<session>") : pane.text,
        error: pane.error === null ? null : sid ? pane.error.replaceAll(sid, "<session>") : pane.error,
      };
    };
    for (const c of data.contrasts) {
      const where = `contrast ${c.n}`;
      const side = panes.compare(data.role, c.call, c.setup);
      assert.deepEqual(masked(side.scoped), c.scoped, `${where}: the role's pane`);
      assert.deepEqual(masked(side.open), c.open, `${where}: the open pane`);
      assert.deepEqual(
        side.adds.map(({ id, title, planted, private: hidden }) => ({ id, title, planted, private: hidden })),
        c.adds,
        `${where}: what the open link adds`,
      );
      assert.deepEqual(side.leaks, [], `${where}: the role's pane holds no private item`);
      assert.ok(side.open.planted.includes(c.planted.id), `${where}: the open pane shows ${c.planted.id}`);
      assert.ok(panes.isPrivate(c.planted.id, data.role));
      assert.deepEqual(panes.plantedItem(c.planted.id), c.planted);
      if (c.start !== null) assert.equal(panes.title(c.start.id), c.start.title);
      const why = panes.whyNot(c.planted.id, data.role);
      assert.equal(why.text, c.why_not.text, `${where}: why-not`);
      assert.equal(why.in_region, false);
      assert.deepEqual(routeJson(why.path), c.why_not.path, `${where}: why-not path`);
      assert.equal(why.path_text, c.why_not.path_text);
      assert.equal(why.cypher, c.why_not.cypher);
      assert.equal(why.membership, c.why_not.membership);
      if (why.cypher !== null) {
        const rows = panes.db.run(why.cypher);
        assert.equal(rows.length, 1, `${where}: the Cypher returns the path`);
        assert.deepEqual(rows[0]?.nodes, why.path?.nodes);
      }
      const held = panes.db.run(why.membership);
      assert.deepEqual(held, [{ region: data.region, holds: false, depth: null }], `${where}: the region does not hold it`);
      compared.contrasts++;
    }
    t.diagnostic(`${compared.contrasts} contrasts made again, each on both panes`);
  });

  test("the counts", (t: TestContext) => {
    const total =
      compared.calls + compared.receipts + compared.whyNot + compared.whoCanSee + compared.regions + compared.nodes + 2 * compared.contrasts;
    t.diagnostic(`compared: ${JSON.stringify(compared)}; ${total} in all`);
    assert.ok(total > 10000);
  });
});
