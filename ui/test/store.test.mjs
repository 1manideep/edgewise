import { test } from "node:test";
import assert from "node:assert/strict";
import { storeName } from "../src/lib/format.ts";

test("world v1's demo store shows its plain name, not the schema's", () => {
  assert.equal(storeName({ id: "demo-seed-7", name: "pawl-like workspace" }), "world v1: one team's made-up tracker");
  assert.equal(storeName({ id: "demo-seed-11", name: "pawl-like workspace" }), "world v1: one team's made-up tracker");
});

test("every other store keeps the name its schema gives it", () => {
  assert.equal(storeName({ id: "my-notes", name: "pawl-like workspace" }), "pawl-like workspace");
  const v2 = "world v2: eight projects, one of them private";
  assert.equal(storeName({ id: "world-v2-seed-7-scale-1", name: v2 }), v2);
});
