import { test } from "node:test";
import assert from "node:assert/strict";
import { buildField, buildScene, crowding, fieldBrighterThan, fieldFlux, FIELD_LAW, revealOrder } from "../src/scene.ts";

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

// The field: positions back in CSS px from the centre, with brightness.
const FLOATS = 9;
const stars = (w, h, seed = 11) => {
  const { data, count } = buildField(seed, w, h);
  const out = [];
  for (let i = 0; i < count; i++) {
    const o = i * FLOATS;
    out.push({ x: data[o] * w - w / 2, y: data[o + 1] * h - h / 2, flux: data[o + 2], twinkle: data[o + 3], depth: data[o + 5] });
  }
  return out;
};

test("field brightness runs from the faintest to the brightest along a star count law", () => {
  assert.ok(Math.abs(fieldFlux(1) - FIELD_LAW.floor) < 1e-12);
  assert.equal(fieldFlux(0), FIELD_LAW.max);
  let prev = Infinity;
  for (let u = 0.001; u <= 1; u += 0.001) {
    const f = fieldFlux(u);
    assert.ok(f <= prev, "fainter as the rank grows");
    prev = f;
  }
  // About three times as many stars for each magnitude fainter (2.512 times less light).
  const perMagnitude = fieldBrighterThan(0.1) / fieldBrighterThan(0.2512);
  assert.ok(perMagnitude > 2.6 && perMagnitude < 3.4, `${perMagnitude}`);
});

test("a view of the field is mostly faint stars, a few dozen clear ones and a handful of bright ones", () => {
  const all = stars(1440, 900);
  const bright = all.filter((s) => s.flux >= 0.9).length;
  const clear = all.filter((s) => s.flux >= 0.16).length;
  const faint = all.filter((s) => s.flux < 0.025).length;
  assert.ok(bright >= 1 && bright <= 10, `bright ${bright}`);
  assert.ok(clear >= 15 && clear <= 70, `clear ${clear}`);
  assert.ok(faint / all.length > 0.8, `faint share ${faint / all.length}`);
  assert.ok(all.length > 2000 && all.length < 6000, `count ${all.length}`);
  // Only a few twinkle, and only ones bright enough to see.
  const twinkling = all.filter((s) => s.twinkle > 0);
  assert.ok(twinkling.length / all.length < 0.05);
  assert.ok(twinkling.every((s) => s.flux > 0.05 && s.twinkle <= 0.3));
  assert.ok(all.every((s) => s.depth >= 0.3 && s.depth <= 1));
});

test("the field is the same for the same seed, and a bigger view only adds to it", () => {
  const key = (s) => `${s.x.toFixed(2)},${s.y.toFixed(2)},${s.flux.toFixed(5)}`;
  assert.deepEqual(stars(800, 600).map(key), stars(800, 600).map(key));
  const big = new Set(stars(1200, 900).map(key));
  const small = stars(800, 600);
  const kept = small.filter((s) => big.has(key(s))).length;
  assert.ok(kept / small.length > 0.995, `kept ${kept} of ${small.length}`);
  assert.notDeepEqual(stars(800, 600, 12).map(key).slice(0, 50), stars(800, 600).map(key).slice(0, 50));
});

test("stars gather in loose clumps and thin out in places, more than a random scatter would", () => {
  const all = stars(1440, 900);
  const cell = 48;
  const counts = new Map();
  for (const s of all) {
    const k = `${Math.floor((s.x + 720) / cell)},${Math.floor((s.y + 450) / cell)}`;
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  const cells = Math.ceil(1440 / cell) * Math.ceil(900 / cell);
  const values = [...Array(cells).keys()].map((i) => counts.get(`${i % Math.ceil(1440 / cell)},${Math.floor(i / Math.ceil(1440 / cell))}`) ?? 0);
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const variance = values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length;
  // A uniform random scatter has variance equal to its mean.
  assert.ok(variance / mean > 1.5, `dispersion ${variance / mean}`);
});
