import { test } from "node:test";
import assert from "node:assert/strict";
import { lineNameInk, toScreen, viewChanged, walkLineStyle } from "../src/ink.ts";

// The walk's look before ink was a prop, written out as it stood in NightSky.tsx: every default must
// give exactly these numbers.
const before = (onPath, ignite, faded) => ({
  rgb: onPath ? [250, 222, 172] : [168, 188, 232],
  alpha: faded ? 0.3 : 0.46 + ignite * 0.3,
  width: 0.9 + ignite * 0.3,
});

test("with no ink, every walk line looks exactly as it did", () => {
  for (const onPath of [false, true])
    for (const faded of [false, true])
      for (let n = 0; n <= 20; n++) {
        const ignite = n / 20;
        for (const ink of [undefined, null]) assert.deepEqual(walkLineStyle(onPath, ignite, faded, ink), before(onPath, ignite, faded));
      }
  assert.deepEqual(lineNameInk(), [[190, 206, 240], 0.8]);
});

const ink = {
  walked: [[150, 178, 222], 0.45],
  path: [[200, 220, 252], 0.95],
  label: [[160, 186, 228], 0.85],
  width: 0.8,
  pathWidth: 1.15,
};

test("an ink colours the walked lines, the path and the names", () => {
  assert.deepEqual(walkLineStyle(false, 0, false, ink), { rgb: [150, 178, 222], alpha: 0.45, width: 0.8 });
  const lit = walkLineStyle(true, 1, false, ink);
  assert.deepEqual(lit.rgb, [200, 220, 252]);
  assert.ok(Math.abs(lit.alpha - 0.95) < 1e-12 && Math.abs(lit.width - 1.15) < 1e-12);
  // Half lit: half way between the walked line and the path line.
  const half = walkLineStyle(true, 0.5, false, ink);
  assert.ok(Math.abs(half.alpha - 0.7) < 1e-12 && Math.abs(half.width - 0.975) < 1e-12);
  // Off the path once the path shows: faded as the default look fades, to about two thirds.
  assert.ok(Math.abs(walkLineStyle(false, 0, true, ink).alpha - 0.45 * (0.3 / 0.46)) < 1e-12);
  assert.deepEqual(lineNameInk(ink), ink.label);
});

const view = (k, tx, ty) => ({ k, tx, ty, w: 800, h: 600, dpr: 2 });

test("a star's place on screen follows pan and zoom", () => {
  const star = { x: 120, y: -40 };
  assert.deepEqual(toScreen(view(1, 0, 0), star.x, star.y), { x: 120, y: -40 });
  // Pan: the star moves with the view.
  assert.deepEqual(toScreen(view(1, 30, 50), star.x, star.y), { x: 150, y: 10 });
  // Zoom about a screen point (px, py): the layout point under it stays under it, as the sky zooms.
  const zoomAt = (v, f, px, py) => {
    const k = v.k * f, wx = (px - v.tx) / v.k, wy = (py - v.ty) / v.k;
    return view(k, px - wx * k, py - wy * k);
  };
  const v0 = view(0.8, 400, 300);
  const under = { x: (500 - v0.tx) / v0.k, y: (200 - v0.ty) / v0.k };
  const v1 = zoomAt(v0, 2.5, 500, 200);
  const p = toScreen(v1, under.x, under.y);
  assert.ok(Math.abs(p.x - 500) < 1e-9 && Math.abs(p.y - 200) < 1e-9);
  // Distances between stars scale with the zoom.
  const a = toScreen(v1, 0, 0), b = toScreen(v1, 10, 0);
  assert.ok(Math.abs(b.x - a.x - 10 * 0.8 * 2.5) < 1e-9);
});

test("the page is told of a view only when it changes", () => {
  const v = view(1, 10, 10);
  assert.equal(viewChanged(null, v), true);
  assert.equal(viewChanged(v, { ...v }), false);
  assert.equal(viewChanged(v, { ...v, tx: 10.005 }), false);
  assert.equal(viewChanged(v, { ...v, tx: 10.5 }), true);
  assert.equal(viewChanged(v, { ...v, k: 1.01 }), true);
  assert.equal(viewChanged(v, { ...v, w: 801 }), true);
  assert.equal(viewChanged(v, { ...v, dpr: 1 }), true);
});
