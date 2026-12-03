import { test } from "node:test";
import assert from "node:assert/strict";
import { benchCaption } from "../src/lib/benchCaption.ts";

const run = (arms, questions = 20) => ({
  set: "s",
  report: "",
  summary: { arms, by_question: Object.fromEntries(Array.from({ length: questions }, (_, i) => [`q${i}`, { kind: "k" }])) },
});

test("names the arms the run has, in letter order, with the question count", () => {
  const c = benchCaption(run({ S: { name: "Scoped key" }, E: { name: "Edgewise" } }));
  assert.equal(c, "The same 20 questions through two arms: Edgewise (E) and Scoped key (S).");
});

test("three or more arms read as a list", () => {
  const c = benchCaption(run({ A: { name: "a" }, B: { name: "b" }, C: { name: "c" } }, 1));
  assert.equal(c, "The same 1 question through three arms: a (A), b (B) and c (C).");
});

test("never names arms before a run exists", () => {
  for (const d of [null, undefined, { summary: null }]) assert.doesNotMatch(benchCaption(d), /\(A\)|three/);
});

test("a counted world-v2 set says so, and names no arm it cannot read", () => {
  const c = benchCaption({ set: "v2", world: "v2", summary: null, report: "# Bench v2" });
  assert.match(c, /^World v2, counted/);
  assert.doesNotMatch(c, /\(A\)/);
});
