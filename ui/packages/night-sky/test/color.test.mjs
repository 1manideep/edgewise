import { test } from "node:test";
import assert from "node:assert/strict";
import { kelvinToRgb, hashString, rng, regionColor } from "../src/color.ts";

test("hot stars are blue and cool stars are red", () => {
  const [hr, , hb] = kelvinToRgb(15000);
  const [cr, , cb] = kelvinToRgb(3200);
  assert.ok(hb > hr, "15,000 K is bluer than it is red");
  assert.ok(cr > cb, "3,200 K is redder than it is blue");
  for (const c of [...kelvinToRgb(1000), ...kelvinToRgb(40000)]) assert.ok(c >= 0 && c <= 255);
});

test("the generator and hash are stable", () => {
  const a = rng(42);
  const b = rng(42);
  for (let i = 0; i < 5; i++) assert.equal(a(), b());
  assert.equal(hashString("night"), hashString("night"));
  assert.notEqual(hashString("night"), hashString("sky"));
});

test("a region keeps its colour", () => {
  assert.deepEqual(regionColor("claude-code"), regionColor("claude-code"));
});
