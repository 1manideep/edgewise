// The two-pane facade (src/engine/panes.ts) on the committed demo store, so it runs without the relate
// bundle: two of the demo's scopes stand in for the roles, the demo's own open scope for the open link,
// and two real nodes for planted items (a person no role may see, a ticket one role may). The relate
// world's run of the same facade, against the Python engine, is in relate.test.ts.

import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { graphDigest } from "../src/engine/digest.ts";
import { OPEN, Panes, PanesError, idsIn, type PaneCall } from "../src/engine/panes.ts";
import { Graph } from "../src/engine/region.ts";
import { compute, membersDigest } from "../src/engine/regions.ts";
import { loadBundle, RelateWasm, type Bundle, type World } from "../src/engine/relate.ts";
import { render } from "../src/engine/render.ts";
import { Schema } from "../src/engine/schema.ts";
import { compileScope } from "../src/engine/scope.ts";
import { demoBundle, relateDb } from "./helpers.ts";

const ROLES = ["no-people", "project-only"];
const PERSON = "Person:orla"; // planted, for no one: no role's labels hold a Person anyway
const TICKET = "Ticket:QRY-3"; // planted, for no-people alone

/** The demo bundle as a world: two roles, the open link, two planted items. ``db`` holds the demo store. */
function demoWorld(db: RelateWasm): Bundle {
  const demo = demoBundle();
  const schema = new Schema(demo.schema);
  const scopes = demo.scopes.filter((s) => ROLES.includes(s.scope.id));
  const open = demo.scopes.find((s) => s.scope.id === OPEN);
  assert.ok(open);
  const planted = [
    { id: PERSON, kind: "a person no role may see", title: "Orla", audience: [] },
    { id: TICKET, kind: "a ticket one role may see", title: "CSV export", audience: ["no-people"] },
  ];
  const roles: World["roles"] = {};
  for (const { scope } of scopes) {
    const compiled = compileScope(scope, schema);
    const members = compute(db, schema, compiled);
    roles[scope.id] = {
      region: compiled.regionId,
      members: members.size,
      members_digest: membersDigest(members.keys()),
      planted: planted.filter((p) => members.has(p.id) && (p.audience as string[]).includes(scope.id)).map((p) => p.id),
    };
  }
  const nodes = Object.values(demo.nodes).reduce((n, rows) => n + rows.length, 0);
  const edges = Object.values(demo.edges).reduce((n, rows) => n + rows.length, 0);
  const world: World = {
    format: "edgewise-explorer-world/1",
    id: "demo",
    source: { repo: "demo", sha: "0".repeat(40), committed_at: "", fetched_at: "" },
    graph_digest: graphDigest(demo),
    schema_digest: demo.store.schema_digest,
    counts: { nodes, relationships: edges },
    planted,
    roles,
    open,
  };
  return { ...demo, scopes, world };
}

describe("the two-pane facade", () => {
  // The regions the world block records come from a store of their own; the panes load a fresh one.
  const scratch = new RelateWasm(relateDb());
  loadBundle(scratch, demoBundle());
  const world = demoWorld(scratch);
  const panes = Panes.open(new RelateWasm(relateDb()), world);

  test("refuses a bundle without a world, a store without the bundle, and a world that is not the bundle's", () => {
    const db = new RelateWasm(relateDb());
    assert.throws(() => new Panes(db, world), PanesError, "an empty store");
    loadBundle(db, world);
    assert.throws(() => new Panes(db, { ...world, world: undefined }), /no world block/);
    const wrong = structuredClone(world);
    (wrong.world as World).roles["no-people"] = { ...(wrong.world as World).roles["no-people"]!, region: "no-people@000000000000" };
    assert.throws(() => new Panes(db, wrong), /does not describe the scope no-people/);
    const notOpen = structuredClone(world);
    (notOpen.world as World).open.scope.id = "everything";
    assert.throws(() => new Panes(db, notOpen), /must be the one scope named open/);
    const extra = structuredClone(world);
    (extra.world as World).roles.ghost = { region: "ghost@0", members: 0, members_digest: "", planted: [] };
    assert.throws(() => new Panes(db, extra), /names a role the bundle holds no scope for/);
    const panesOnLoaded = new Panes(db, world);
    assert.equal(panesOnLoaded.loaded, null);
    assert.throws(() => panesOnLoaded.scope("nobody"), /There is no view "nobody"/);
  });

  test("loads the bundle, lists the roles then the open link, and opens a walker only when asked", () => {
    assert.equal(panes.loaded?.nodes, world.world?.counts.nodes);
    assert.equal(panes.loaded?.edges, world.world?.counts.relationships);
    assert.deepEqual(panes.roles(), ROLES);
    assert.deepEqual(
      panes.cards().map((c) => c.id),
      [...ROLES, OPEN],
    );
    assert.equal(panes.isOpen("no-people"), false);
    const card = panes.card("no-people");
    assert.equal(card.region, compileScope(world.scopes[0]!.scope, panes.schema).regionId);
    assert.deepEqual(card.planted, [TICKET]);
    assert.deepEqual(card.forbidden, [PERSON]);
    assert.match(card.summary, /^You can see /);
    const open = panes.card(OPEN);
    assert.deepEqual(open.planted, [PERSON, TICKET]);
    assert.deepEqual(open.forbidden, []);
    assert.equal(open.members, world.world?.counts.nodes);
    assert.equal(panes.walker("no-people").members.size, card.members);
    assert.equal(panes.isOpen("no-people"), true);
    assert.equal(panes.walker("no-people"), panes.walker("no-people"), "one walker per view");
  });

  test("the digest: the recorded one and the one worked out from the loaded bundle, and a changed node shows", () => {
    const check = panes.digest();
    assert.equal(check.ok, true);
    assert.equal(check.recorded, check.computed);
    assert.match(check.computed, /^sha256:[0-9a-f]{64}$/);
    const changed = structuredClone(world);
    (changed.nodes.Ticket![0] as Record<string, unknown>).title = "changed";
    const db = new RelateWasm(relateDb());
    const other = Panes.open(db, changed).digest();
    assert.equal(other.ok, false);
    assert.equal(other.recorded, check.recorded);
    assert.notEqual(other.computed, check.computed);
  });

  test("planted and private: private is a planted item outside the view's grant, never for the open link", () => {
    assert.equal(panes.plantedItem(PERSON)?.kind, "a person no role may see");
    assert.equal(panes.plantedItem("Ticket:QRY-1"), null);
    assert.equal(panes.isPrivate(PERSON, "no-people"), true);
    assert.equal(panes.isPrivate(TICKET, "no-people"), false);
    assert.equal(panes.isPrivate(TICKET, "project-only"), true);
    assert.equal(panes.isPrivate("Ticket:QRY-1", "project-only"), false);
    assert.equal(panes.isPrivate(PERSON, OPEN), false);
    assert.throws(() => panes.isPrivate(PERSON, "nobody"), PanesError);
  });

  test("a call on both panes: the role's holds no private item, the open link's adds it, marked", () => {
    const call: PaneCall = { op: "find", text: "Orla Fenwhistle", k: 5 };
    const side = panes.compare("no-people", call);
    assert.equal(side.role, "no-people");
    assert.equal(side.scoped.view, "no-people");
    assert.equal(side.open.view, OPEN);
    assert.ok(!side.scoped.ids.includes(PERSON));
    assert.ok(side.open.ids.includes(PERSON));
    assert.ok(side.open.planted.includes(PERSON));
    assert.deepEqual(side.leaks, []);
    const added = side.adds.find((a) => a.id === PERSON);
    assert.deepEqual(added, { id: PERSON, label: "Person", title: panes.title(PERSON), planted: true, private: true });
    for (const pane of [side.scoped, side.open]) {
      assert.ok(pane.result !== null && pane.error === null);
      assert.equal(pane.text, render(pane.result, panes.schema));
      assert.deepEqual(pane.ids, [...new Set(idsIn(pane.result))]);
      assert.equal(pane.receipt?.tool_name, "find");
      assert.ok(pane.session && pane.text.includes(pane.session));
      assert.deepEqual(pane.calls, [call]);
    }
    assert.throws(() => panes.compare(OPEN, call), /not the open link with itself/);
  });

  test("a refused call ends the pane with the refusal; a session goes on from where it was", () => {
    const refused = panes.ask("project-only", { op: "walk", node: PERSON });
    assert.equal(refused.result, null);
    assert.equal(refused.text, "");
    assert.deepEqual(refused.ids, []);
    assert.ok(refused.error && refused.error.length > 0);
    assert.equal(refused.receipt?.reason_code, "REFUSED");
    const first = panes.ask(OPEN, { op: "find", text: "QRY-3", labels: ["Ticket"], k: 1 });
    assert.deepEqual(first.ids, [TICKET]);
    const next = panes.ask(OPEN, { op: "walk", node: TICKET, types: ["ASSIGNED_TO"] }, { session: first.session });
    assert.equal(next.session, first.session);
    assert.equal(next.error, null);
    assert.ok(next.result && next.result.budget.hops_left < (first.result?.budget.hops_left ?? 0));
    // Setup and call in one question: the same walk without the find first is refused.
    const fresh = panes.ask(OPEN, { op: "walk", node: TICKET, types: ["ASSIGNED_TO"] });
    assert.ok(fresh.error);
    const set = panes.ask(OPEN, { op: "walk", node: TICKET, types: ["ASSIGNED_TO"] }, {
      setup: [{ op: "find", text: "QRY-3", labels: ["Ticket"], k: 1 }],
    });
    assert.equal(set.error, null);
    assert.equal(set.calls.length, 2);
    assert.deepEqual(set.ids, next.ids);
  });

  test("idsIn counts what every kind of result shows, as the leak check does", () => {
    const ew = panes.walker(OPEN);
    const s = ew.start().id;
    const found = ew.find("QRY-3", { labels: ["Ticket"], k: 1, session: s });
    assert.deepEqual(idsIn(found), [TICKET]);
    const walked = ew.walk(TICKET, { session: s });
    assert.deepEqual(idsIn(walked), [TICKET, ...walked.edges.map((e) => e.node.id)]);
    const other = walked.edges[0]!.node.id;
    const path = ew.path(TICKET, other, { max_hops: 2, session: s });
    assert.ok(path.path);
    assert.deepEqual(idsIn(path), [...path.path.nodes.map((n) => n.id), ...path.path.edges.flatMap(([a, , b]) => [a, b])]);
    const answer = ew.answer("an answer", [TICKET, other], { session: s });
    const ids = idsIn(answer);
    assert.deepEqual(ids.slice(0, 2), [TICKET, other]);
    assert.ok(ids.length > 2, "an answer's path adds its nodes and edge ends");
    assert.deepEqual(idsIn(ew.why(answer.answer_id)), ids);
  });

  test("why-not names the rule that keeps a node out, with Cypher the store answers", () => {
    const why = panes.whyNot(PERSON, "no-people");
    assert.equal(why.kind, "label");
    assert.equal(why.text, "The rule does not allow the label Person.");
    assert.equal(why.in_region, false);
    assert.equal(why.path, null);
    assert.equal(why.cypher, null);
    const held = panes.db.run(why.membership);
    assert.deepEqual(held, [{ region: panes.card("no-people").region, holds: false, depth: null }]);
    const inside = panes.whyNot(TICKET, "no-people");
    assert.equal(inside.in_region, true);
    assert.equal(panes.db.run(inside.membership)[0]?.holds, true);
    assert.equal(panes.whyNot("Nope:x", "no-people").text, "There is no node Nope:x in this store.");
  });

  test("who-can-see lists every view's region that holds a node, the open link's included", () => {
    const fresh = Panes.open(new RelateWasm(relateDb()), world);
    assert.equal(fresh.isOpen(OPEN), false);
    const person = fresh.whoCanSee(PERSON).map((s) => s.region.id);
    assert.deepEqual(person, [fresh.card(OPEN).region]);
    const ticket = fresh.whoCanSee(TICKET).map((s) => s.region.id);
    assert.deepEqual(ticket, [fresh.card("no-people").region, fresh.card(OPEN).region, fresh.card("project-only").region].sort());
    assert.equal(fresh.isOpen(OPEN), false, "who-can-see writes the regions without opening walkers");
  });

  test("a node's title is the owner's view's title", () => {
    const graph = new Graph(panes.db, panes.schema);
    for (const id of graph.ids()) assert.equal(panes.title(id), graph.title(id), id);
    assert.equal(panes.title("Nope:x"), "Nope:x");
    assert.equal(panes.title("Ticket:NOPE-1"), "Ticket:NOPE-1");
  });

  test("everything a page reads crosses a worker boundary unchanged: plain data, no class, no function", () => {
    // The page runs the engine in a Web Worker, so each answer reaches it through postMessage, which
    // copies with structuredClone: a class instance would arrive as a bare object, a function not at all.
    // deepStrictEqual compares prototypes, so this fails on anything that is not plain data.
    const crosses = (value: unknown, what: string): void => assert.deepStrictEqual(structuredClone(value), value, what);
    crosses(panes.cards(), "cards");
    crosses(panes.digest(), "digest");
    crosses(panes.world, "world");
    crosses(panes.plantedItem(PERSON), "plantedItem");
    crosses(panes.compare("no-people", { op: "find", text: "Orla Fenwhistle", k: 5 }), "compare");
    crosses(panes.ask("no-people", { op: "walk", node: PERSON }), "a refused ask");
    const found = panes.ask("project-only", { op: "find", text: "QRY-3", labels: ["Ticket"], k: 1 });
    const target = found.ids[0] as string;
    const path = panes.ask("project-only", { op: "path", from_id: target, to_id: target }, { session: found.session });
    crosses(path, "path");
    crosses(panes.whyNot(PERSON, "no-people"), "whyNot");
    crosses(panes.whyNot(TICKET, "project-only"), "whyNot of a member");
    crosses(panes.whoCanSee(TICKET), "whoCanSee");
  });
});
