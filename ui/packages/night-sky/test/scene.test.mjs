import { test } from "node:test";
import assert from "node:assert/strict";
import { buildScene, buildSplats, crowding, revealOrder } from "../src/scene.ts";

const layout = new Map([
  ["a", { x: 0, y: 0 }],
  ["b", { x: 10, y: 0 }],
  ["c", { x: 0, y: 10 }],
  ["hidden", { x: 50, y: 50 }],
]);
const all = ["a", "b", "c", "hidden"].map((id) => ({ id, kind: "task" }));
const links = [
  { id: "ab", from: "a", to: "b", kind: "k" },
  { id: "bc", from: "b", to: "c", kind: "k" },
  { id: "ah", from: "a", to: "hidden", kind: "k" },
];

test("an agent's view holds only the stars it was given, even with the full layout", () => {
  const shown = all.filter((s) => s.id !== "hidden");
  const scene = buildScene(shown, links, layout, {}, {});
  assert.deepEqual(scene.stars.map((s) => s.id), ["a", "b", "c"]);
  assert.equal(scene.index.has("hidden"), false);
  assert.deepEqual(scene.links.map((l) => l.id), ["ab", "bc"], "a link to a hidden star is not drawn");
  // The frame fits what is drawn, so the hidden star's place does not show as empty space either.
  assert.equal(scene.bounds.x1, 10);
  assert.equal(scene.bounds.y1, 10);
});

test("a region's nebula never covers a star outside the view", () => {
  const shown = all.filter((s) => s.id !== "hidden");
  const scene = buildScene(shown, links, layout, {}, {});
  const s = buildSplats(scene, [{ id: "r", color: [255, 0, 0], stars: ["a", "b", "hidden"] }], revealOrder(scene, null));
  assert.equal(s.count, 2);
  for (let i = 0; i < s.count; i++) assert.notEqual(s.data[i * 8], 50);
});

test("the reveal starts from the given star", () => {
  const scene = buildScene(all, links, layout, {}, {});
  const order = revealOrder(scene, "c");
  assert.equal(order[scene.index.get("c")], Math.min(...order));
});

test("stars with no place are left out", () => {
  const scene = buildScene([...all, { id: "lost", kind: "task" }], links, layout, {}, {});
  assert.equal(scene.index.has("lost"), false);
});

test("crowded stars are drawn smaller, down to a floor, and spaced ones at full size", () => {
  const sky = (n, side) => ({ stars: new Array(n).fill(0), bounds: { x0: 0, y0: 0, x1: side, y1: side } });
  assert.equal(crowding(sky(100, 1000), 1), 1); // 100 px apart
  assert.equal(crowding(sky(100, 130), 1), 0.55); // 13 px apart, held at the floor
  assert.ok(Math.abs(crowding(sky(100, 200), 1) - 20 / 26) < 1e-9); // 20 px apart
  assert.equal(crowding(sky(100, 200), 2), 1); // zoomed in, they spread out again
  assert.equal(crowding(sky(0, 0), 1), 0.55);
});
