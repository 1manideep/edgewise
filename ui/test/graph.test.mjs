import { test } from "node:test";
import assert from "node:assert/strict";
import { visibleSky } from "../src/lib/skyView.ts";

// The router reads the address bar when it loads; a bare stand-in is enough for building URLs.
globalThis.window ??= { location: { pathname: "/", search: "", origin: "http://localhost" }, addEventListener() {} };
const { graphHref } = await import("../src/lib/router.ts");

const node = (id, in_scope) => ({ id, label: "Ticket", title: id, in_scope });
const edge = (from, to, in_scope) => ({ from, to, type: "RELATES", in_scope });

test("an agent's view holds only what is inside its grant", () => {
  const data = {
    nodes: [node("a", true), node("b", true), node("c", true), node("secret", false)],
    edges: [edge("a", "b", true), edge("b", "c", true), edge("a", "secret", false), edge("c", "secret", true)],
  };
  const v = visibleSky(data);
  assert.deepEqual(v.nodes.map((n) => n.id), ["a", "b", "c"]);
  // An edge to a node outside the grant is dropped even if the edge itself was marked in scope.
  assert.deepEqual(v.edges.map((e) => `${e.from}-${e.to}`), ["a-b", "b-c"]);
  assert.ok(!JSON.stringify(v).includes("secret"));
});

test("the view rises from its best connected star, ties broken by id", () => {
  const data = { nodes: [node("z", true), node("m", true), node("a", true)], edges: [edge("z", "m", true), edge("m", "a", true)] };
  assert.equal(visibleSky(data).revealFrom, "m");
  const tie = { nodes: [node("z", true), node("b", true)], edges: [edge("z", "b", true)] };
  assert.equal(visibleSky(tie).revealFrom, "b");
  assert.equal(visibleSky({ nodes: [], edges: [] }).revealFrom, null);
});

test("a walk's URL carries its speed only when it differs from 1", () => {
  assert.equal(graphHref({ walk: "w1", speed: 2 }), "/graph?walk=w1&speed=2");
  assert.equal(graphHref({ walk: "w1", speed: 1 }), "/graph?walk=w1");
  assert.equal(graphHref({ speed: 4 }), "/graph");
  assert.equal(graphHref({ view: "x", walk: "w", speed: 4, node: "n" }), "/graph?view=x&walk=w&speed=4&node=n");
});

test("the owner's pages have no prefix", async () => {
  const { BASE, ON_LINK, withBase, stripBase } = await import("../src/lib/base.ts");
  assert.equal(BASE, "");
  assert.equal(ON_LINK, false);
  assert.equal(withBase("/api/graph"), "/api/graph");
  assert.equal(stripBase("/walks/abc"), "/walks/abc");
});

test("a replay URL names its walk and speed, and a URL built for it keeps them", async () => {
  const { walkParams } = await import("../src/lib/router.ts");
  const q = (s) => new URLSearchParams(s);
  assert.deepEqual(walkParams(q("replay=w1&speed=2")), { walkId: "w1", replay: true, speed: 2 });
  assert.deepEqual(walkParams(q("walk=w1")), { walkId: "w1", replay: false, speed: 1 });
  assert.deepEqual(walkParams(q("replay=w1&walk=w2&speed=3")), { walkId: "w1", replay: true, speed: 1 });
  assert.deepEqual(walkParams(q("")), { walkId: null, replay: false, speed: 1 });
  assert.equal(graphHref({ view: "claude-code", walk: "w1", speed: 2, replay: true }), "/graph?view=claude-code&replay=w1&speed=2");
  assert.equal(graphHref({ walk: "w1", speed: 2 }), "/graph?walk=w1&speed=2");
});
