import { test } from "node:test";
import assert from "node:assert/strict";
import { computeLayout, layoutKey } from "../src/layout.ts";

function graph(n, seed = 1) {
  let s = seed;
  const r = () => ((s = (s * 1103515245 + 12345) % 2147483648) / 2147483648);
  const stars = Array.from({ length: n }, (_, i) => ({ id: `s${i}`, kind: i < 4 ? "hub" : "task" }));
  const links = [];
  for (let i = 4; i < n; i++) {
    links.push({ id: `in${i}`, from: `s${i}`, to: `s${i % 4}`, kind: "in" });
    if (r() < 0.5) links.push({ id: `x${i}`, from: `s${i}`, to: `s${4 + Math.floor(r() * (n - 4))}`, kind: "relates" });
  }
  return { stars, links };
}

const plain = (layout) => [...layout].map(([id, p]) => [id, p.x, p.y]);

test("the same graph gives the same sky", () => {
  const { stars, links } = graph(160);
  const a = computeLayout(stars, links, { seed: 3, storageKey: null });
  const b = computeLayout(stars.map((s) => ({ ...s })), links.map((l) => ({ ...l })), { seed: 3, storageKey: null, ticks: undefined });
  assert.deepEqual(plain(a), plain(b));
});

test("input order does not change the sky", () => {
  const { stars, links } = graph(120);
  const a = computeLayout(stars, links, { seed: 5, storageKey: null });
  const b = computeLayout([...stars].reverse(), [...links].reverse(), { seed: 5, storageKey: null, aspect: 1.6 });
  assert.equal(layoutKey(stars, links, { seed: 5 }), layoutKey([...stars].reverse(), [...links].reverse(), { seed: 5 }));
  const sortById = (x) => plain(x).sort((p, q) => (p[0] < q[0] ? -1 : 1));
  assert.deepEqual(sortById(a), sortById(b));
});

test("a different seed gives a different sky", () => {
  const { stars, links } = graph(80);
  const a = computeLayout(stars, links, { seed: 1, storageKey: null });
  const b = computeLayout(stars, links, { seed: 2, storageKey: null });
  assert.notDeepEqual(plain(a), plain(b));
});

test("every star gets a finite place and the sky is wider than tall", () => {
  const { stars, links } = graph(300);
  const l = computeLayout(stars, links, { seed: 9, storageKey: null });
  assert.equal(l.size, stars.length);
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const p of l.values()) {
    assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y));
    x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y);
  }
  assert.ok(x1 - x0 > y1 - y0);
});

test("links to stars that are not there are ignored", () => {
  const stars = [{ id: "a", kind: "t" }, { id: "b", kind: "t" }];
  const l = computeLayout(stars, [{ id: "ab", from: "a", to: "b", kind: "k" }, { id: "az", from: "a", to: "z", kind: "k" }], { storageKey: null });
  assert.deepEqual([...l.keys()].sort(), ["a", "b"]);
});

test("an empty graph gives an empty sky", () => {
  assert.equal(computeLayout([], [], { storageKey: null }).size, 0);
});
