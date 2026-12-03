import { test } from "node:test";
import assert from "node:assert/strict";
import { contour, insideOutlines, lengthOf, regionOutline, simplify, tint, typicalSpacing } from "../src/regions.ts";
import { rng } from "../src/color.ts";

// A scattered sky of stars, and a region that is mixed into it unevenly.
function sky(n, seed) {
  const r = rng(seed);
  const xy = new Float32Array(n * 2);
  for (let i = 0; i < n; i++) {
    xy[i * 2] = r() * 1000;
    xy[i * 2 + 1] = r() * 600;
  }
  return xy;
}

test("every star of a region is inside its border and every other star outside", () => {
  for (const seed of [1, 2, 3]) {
    const n = 900;
    const xy = sky(n, seed);
    const r = rng(seed + 100);
    // Mostly the left part of the sky, with strays elsewhere and some gaps in the middle of it.
    const member = new Uint8Array(n).map((_, i) => (xy[i * 2] < 420 ? r() < 0.85 : r() < 0.04) ? 1 : 0);
    const lines = regionOutline(xy, n, (i) => member[i] === 1);
    assert.ok(lines.length > 0);
    let wrong = 0;
    for (let i = 0; i < n; i++) {
      if (insideOutlines(lines, xy[i * 2], xy[i * 2 + 1]) !== (member[i] === 1)) wrong += 1;
    }
    assert.equal(wrong, 0, `seed ${seed}: ${wrong} stars on the wrong side`);
  }
});

test("a region far from other stars gets a border no further than the reach from its stars", () => {
  const xy = new Float32Array([0, 0, 10, 0, 500, 500]);
  const lines = regionOutline(xy, 3, (i) => i < 2, { reach: 20 });
  assert.equal(lines.length, 1, "the two near stars share one border");
  const l = lines[0];
  for (let i = 0; i < l.length; i += 2) {
    const d = Math.min(Math.hypot(l[i], l[i + 1]), Math.hypot(l[i] - 10, l[i + 1]));
    assert.ok(d < 20 + 4 + 1e-3, `a border point ${d.toFixed(1)} from the nearest star`);
    assert.ok(d > 20 - 4 - 1e-3);
  }
  // It closes on itself.
  assert.equal(l[0], l[l.length - 2]);
  assert.equal(l[1], l[l.length - 1]);
});

test("no stars in the region, no border", () => {
  assert.deepEqual(regionOutline(new Float32Array([0, 0, 1, 1]), 2, () => false), []);
});

test("stars far apart get borders of their own", () => {
  const xy = new Float32Array([0, 0, 400, 0]);
  assert.equal(regionOutline(xy, 2, () => true, { reach: 30 }).length, 2);
});

test("the same stars give the same border", () => {
  const xy = sky(400, 9);
  const a = regionOutline(xy, 400, (i) => i % 3 === 0);
  const b = regionOutline(xy, 400, (i) => i % 3 === 0);
  assert.deepEqual(a.map((l) => [...l]), b.map((l) => [...l]));
});

test("contour traces a closed loop round a single raised point", () => {
  const f = new Float32Array(25).fill(-1);
  f[12] = 1;
  const lines = contour(f, 5, 5);
  assert.equal(lines.length, 1);
  assert.equal(lines[0].length, 5 * 2, "four crossings and the first again");
});

test("simplify keeps the ends and the corners, drops points on a straight run", () => {
  const pts = new Float32Array([0, 0, 1, 0.01, 2, 0, 3, 0, 3, 1, 3, 2]);
  assert.deepEqual([...simplify(pts, 0.1)], [0, 0, 3, 0, 3, 2]);
  assert.equal(lengthOf(new Float32Array([0, 0, 3, 4])), 5);
});

test("the spacing of a regular grid of stars is its step", () => {
  const xy = [];
  for (let y = 0; y < 20; y++) for (let x = 0; x < 20; x++) xy.push(x * 7, y * 7);
  assert.equal(typicalSpacing(new Float32Array(xy), 400), 7);
});

test("a tint keeps the star's lightness and moves its colour toward the hue", () => {
  const luma = (c) => 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  const star = [220, 225, 255];
  const rose = [232, 120, 150];
  const t = tint(star, [rose], 0.4);
  assert.ok(Math.abs(luma(t) - luma(star)) < 1.5);
  assert.ok(t[0] - t[2] > star[0] - star[2], "redder than before");
  assert.deepEqual(tint(star, [], 0.4), star);
  assert.deepEqual(tint(star, [rose], 0), star);
  for (const v of tint([255, 255, 255], [[40, 40, 255]], 1)) assert.ok(v <= 255);
});
