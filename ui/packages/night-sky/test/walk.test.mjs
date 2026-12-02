import { test } from "node:test";
import assert from "node:assert/strict";
import { planWalk, lineProgress, flare, stepsDone, PLAN_DEFAULTS } from "../src/walk.ts";

const LINKS = {
  ab: { from: "a", to: "b" },
  bc: { from: "b", to: "c" },
  dc: { from: "d", to: "c" },
  ce: { from: "c", to: "e" },
};
const ends = (id) => LINKS[id];

const walk = (over = {}) => ({
  id: "w",
  steps: [
    { at: 0, stars: ["a"], links: [] },
    { at: 100, stars: [], links: ["ab"] },
    { at: 5000, stars: [], links: ["bc"] },
    { at: 6000, stars: [], links: ["dc"] },
  ],
  path: ["ab", "bc"],
  ...over,
});

test("short gaps are stretched to the minimum and long ones cut to the maximum", () => {
  const p = planWalk(walk(), ends);
  const gaps = p.steps.slice(1).map((t, i) => t - p.steps[i]);
  assert.deepEqual(gaps, [PLAN_DEFAULTS.minGap, PLAN_DEFAULTS.maxGap, 1000]);
  assert.equal(p.steps[0], PLAN_DEFAULTS.lead);
});

test("speed divides every time on the plan", () => {
  const one = planWalk(walk(), ends);
  const two = planWalk(walk({ speed: 2 }), ends);
  assert.equal(two.duration, one.duration / 2);
  for (const [id, t] of one.stars) assert.equal(two.stars.get(id), t / 2);
  assert.equal(two.speed, 2);
});

test("a bad speed falls back to 1", () => {
  assert.equal(planWalk(walk({ speed: 0 }), ends).speed, 1);
  assert.equal(planWalk(walk({ speed: -3 }), ends).speed, 1);
});

test("a line is drawn from the star that is already lit", () => {
  const p = planWalk(walk(), ends);
  // d>c is stored from d to c, but c was lit first by b>c, so it is drawn from c.
  const dc = p.links.get("dc");
  assert.equal(dc.from, "c");
  assert.equal(dc.to, "d");
  assert.ok(p.stars.get("c") <= dc.t0);
  assert.ok(p.stars.get("d") >= dc.t1);
});

test("a line never leaves a star before that star is lit", () => {
  const p = planWalk({ id: "x", steps: [{ at: 0, stars: [], links: ["ab", "bc", "ce"] }] }, ends);
  for (const l of p.links.values()) assert.ok(p.stars.get(l.from) <= l.t0, `${l.from} lit before its line starts`);
});

test("the answer's path lights after the walk, in the order it was drawn", () => {
  const p = planWalk(walk({ path: ["bc", "ab"] }), ends);
  const ab = p.links.get("ab");
  const bc = p.links.get("bc");
  assert.ok(p.pathAt > Math.max(...[...p.links.values()].filter((l) => l.path === null).map((l) => l.t1)));
  assert.ok(ab.path < bc.path, "ab was drawn first, so it lights first");
  assert.equal(p.links.get("dc").path, null);
});

test("a path line the walk never drew is drawn at the end", () => {
  const p = planWalk(walk({ path: ["ce"] }), ends);
  const ce = p.links.get("ce");
  assert.equal(ce.t0, p.pathAt);
  assert.equal(ce.path, p.pathAt);
  assert.ok(p.duration >= ce.t1);
});

test("unknown links are skipped, not drawn", () => {
  const p = planWalk({ id: "x", steps: [{ at: 0, stars: [], links: ["nope", "ab"] }], path: ["nope"] }, ends);
  assert.deepEqual([...p.links.keys()], ["ab"]);
});

test("the same walk gives the same plan", () => {
  const a = planWalk(walk(), ends);
  const b = planWalk(walk(), ends);
  assert.deepEqual([...a.stars], [...b.stars]);
  assert.deepEqual([...a.links], [...b.links]);
});

test("line progress eases from 0 to 1 and a flare settles", () => {
  const l = { from: "a", to: "b", t0: 100, t1: 200, path: null };
  assert.equal(lineProgress(l, 50), 0);
  assert.equal(lineProgress(l, 250), 1);
  const mid = lineProgress(l, 150);
  assert.ok(mid > 0.5 && mid < 1, "ease out is past half at half time");
  assert.equal(flare(undefined, 10), 0);
  assert.equal(flare(100, 50), 0);
  assert.ok(flare(100, 160) > flare(100, 1500));
});

test("steps done counts the steps up to a time", () => {
  const p = planWalk(walk(), ends);
  assert.equal(stepsDone(p, 0), 0);
  assert.equal(stepsDone(p, p.steps[1]), 2);
  assert.equal(stepsDone(p, Infinity), 4);
});
