// What the sky draws: an agent's stars and lines, what each call adds, and when each call lands.

import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { PLAN_DEFAULTS, planWalk } from "../../ui/packages/night-sky/src/walk.ts";
import { Explorer } from "../src/app/explorer.ts";
import { edgeKey, PLAY_GAP, PLAY_LEAD, playback, skyWalk, visibleSky, walkSteps, type SkyStep } from "../src/app/skyview.ts";
import type { Edge } from "../src/engine/provenance.ts";
import { RelateWasm } from "../src/engine/relate.ts";
import { demoBundle, relateDb } from "./helpers.ts";

const node = (id: string, in_scope = true) => ({ id, label: id.split(":")[0] as string, title: id, in_scope });
const edge = (from: string, type: string, to: string, in_scope = true) => ({ from, type, to, in_scope });

describe("an agent's sky", () => {
  test("holds only nodes in scope, and edges in scope between two of them", () => {
    const nodes = [node("Ticket:A"), node("Ticket:B"), node("Ticket:C"), node("Person:P", false)];
    const edges = [
      edge("Ticket:A", "BLOCKS", "Ticket:B"),
      edge("Ticket:B", "RELATES_TO", "Ticket:C"),
      edge("Ticket:A", "ASSIGNED_TO", "Person:P", false),
      // In scope by type, but one end is outside: still not drawn.
      edge("Ticket:C", "REPORTED_BY", "Person:P"),
    ];
    const v = visibleSky(nodes, edges);
    assert.deepEqual(v.nodes.map((n) => n.id), ["Ticket:A", "Ticket:B", "Ticket:C"]);
    assert.deepEqual(v.edges.map((e) => e.type), ["BLOCKS", "RELATES_TO"]);
    assert.equal(v.partial, true);
    // B has two lines; A and C one each.
    assert.equal(v.revealFrom, "Ticket:B");
  });

  test("a grant that sees everything is the whole sky, rising brightest first", () => {
    const nodes = [node("Ticket:A"), node("Ticket:B")];
    const edges = [edge("Ticket:A", "BLOCKS", "Ticket:B")];
    const v = visibleSky(nodes, edges);
    assert.equal(v.partial, false);
    assert.equal(v.revealFrom, null);
    assert.equal(v.nodes.length, 2);
    assert.equal(v.edges.length, 1);
  });

  test("ties for the best connected star go to the first id, so the sky rises the same way each time", () => {
    const nodes = [node("Ticket:B"), node("Ticket:A"), node("Person:P", false)];
    const v = visibleSky(nodes, [edge("Ticket:A", "BLOCKS", "Ticket:B")]);
    assert.equal(v.revealFrom, "Ticket:A");
  });

  test("lines are keyed in their relationship's own direction, as the main UI keys them", () => {
    assert.equal(edgeKey(["Ticket:A", "BLOCKS", "Ticket:B"]), "Ticket:A|BLOCKS|Ticket:B");
  });
});

describe("walk steps", () => {
  const ab: Edge = ["Ticket:A", "BLOCKS", "Ticket:B"];
  const bc: Edge = ["Ticket:B", "RELATES_TO", "Ticket:C"];

  test("each call adds only what the session had not seen or walked before", () => {
    const steps = walkSteps([
      { seen: [], walked: [] },
      { seen: ["Ticket:A"], walked: [] },
      { seen: ["Ticket:A", "Ticket:B"], walked: [ab] },
      { seen: ["Ticket:A", "Ticket:B", "Ticket:C"], walked: [ab, bc] },
    ]);
    assert.deepEqual(steps, [
      { stars: [], edges: [] },
      { stars: ["Ticket:A"], edges: [] },
      { stars: ["Ticket:B"], edges: [ab] },
      { stars: ["Ticket:C"], edges: [bc] },
    ]);
  });

  test("a refused call is an empty step that still takes its turn", () => {
    const steps = walkSteps([
      { seen: ["Ticket:A"], walked: [] },
      { seen: [], walked: [] },
      { seen: ["Ticket:A", "Ticket:B"], walked: [ab] },
    ]);
    assert.equal(steps.length, 3);
    assert.deepEqual(steps[1], { stars: [], edges: [] });
    assert.deepEqual(steps[2], { stars: ["Ticket:B"], edges: [ab] });
  });

  test("a real demo walk adds up to the session's whole record", () => {
    const ex = new Explorer(new RelateWasm(relateDb()), demoBundle());
    const scope = ex.info().scopes[0]?.id as string;
    const q = ex.info().questions[0]?.id as string;
    const outcomes = ex.plan(scope, q).calls.map((c) => ex.call(scope, c));
    const steps = walkSteps(outcomes);
    assert.equal(steps.length, outcomes.length);
    const last = outcomes[outcomes.length - 1];
    assert.ok(last);
    assert.deepEqual(new Set(steps.flatMap((s) => s.stars)), new Set(last.seen));
    assert.deepEqual(new Set(steps.flatMap((s) => s.edges.map(edgeKey))), new Set(last.walked.map(edgeKey)));
    // Every star and line on the walk is in the agent's sky.
    const v = visibleSky(ex.region(scope).nodes, ex.region(scope).edges);
    const stars = new Set(v.nodes.map((n) => n.id));
    const lines = new Set(v.edges.map((e) => edgeKey([e.from, e.type, e.to])));
    for (const s of steps) {
      for (const id of s.stars) assert.ok(stars.has(id), id);
      for (const e of s.edges) assert.ok(lines.has(edgeKey(e)), edgeKey(e));
    }
  });
});

describe("playback", () => {
  const ab: Edge = ["Ticket:A", "BLOCKS", "Ticket:B"];
  const fresh: SkyStep[] = [
    { stars: ["Ticket:A"], edges: [] },
    { stars: ["Ticket:B"], edges: [ab] },
    { stars: [], edges: [] },
  ];

  test("a first walk gives each call its own turn, at an even pace", () => {
    const p = playback([], fresh);
    assert.deepEqual(p.times, [PLAY_LEAD, PLAY_LEAD + PLAY_GAP, PLAY_LEAD + 2 * PLAY_GAP]);
    assert.deepEqual(p.reveal, p.times);
    assert.deepEqual(p.steps, fresh);
  });

  test("what the sky already showed is drawn first, stars then lines, and new calls follow", () => {
    const shown: SkyStep[] = [
      { stars: ["Ticket:C"], edges: [] },
      { stars: ["Ticket:D"], edges: [["Ticket:C", "RELATES_TO", "Ticket:D"]] },
    ];
    const p = playback(shown, fresh);
    assert.deepEqual(p.steps[0], { stars: ["Ticket:C", "Ticket:D"], edges: [] });
    assert.deepEqual(p.steps[1], { stars: [], edges: [["Ticket:C", "RELATES_TO", "Ticket:D"]] });
    assert.equal(p.steps.length, 2 + fresh.length);
    assert.deepEqual(p.reveal, [p.times[2], p.times[3], p.times[4]]);
  });

  test("the night-sky package lands each step when the page reveals its call", () => {
    // The page's pace only holds if the package keeps it: same lead, and a gap it neither stretches nor cuts.
    assert.equal(PLAN_DEFAULTS.lead, PLAY_LEAD);
    assert.ok(PLAY_GAP >= PLAN_DEFAULTS.minGap && PLAY_GAP <= PLAN_DEFAULTS.maxGap);
    // And a gap long enough for a step's lines to finish drawing before the next step starts.
    assert.ok(PLAY_GAP > PLAN_DEFAULTS.lineMs);
    const p = playback([], fresh);
    const ends = new Map([[edgeKey(ab), { from: ab[0], to: ab[2] }]]);
    const plan = planWalk(
      { id: "t", steps: p.steps.map((s, i) => ({ at: p.times[i] as number, stars: s.stars, links: s.edges.map(edgeKey) })) },
      (id) => ends.get(id),
    );
    assert.deepEqual(plan.steps, p.times);
    assert.equal(plan.stars.get("Ticket:A"), p.times[0]);
    assert.equal(plan.links.get(edgeKey(ab))?.t0, p.times[1]);
  });
});

describe("the walk on the sky", () => {
  const ab: Edge = ["Ticket:A", "BLOCKS", "Ticket:B"];
  const walk = {
    id: "walk-1",
    steps: [
      { stars: ["Ticket:A"], edges: [] },
      { stars: ["Ticket:B"], edges: [ab] },
    ],
    times: [PLAY_LEAD, PLAY_LEAD + PLAY_GAP],
    path: [ab],
  };

  test("keeps the page's times, and names lines and the answer's path the way the sky keys them", () => {
    const w = skyWalk(walk);
    assert.equal(w.id, "walk-1");
    assert.deepEqual(
      w.steps.map((s) => s.at),
      [PLAY_LEAD, PLAY_LEAD + PLAY_GAP],
    );
    assert.deepEqual(w.steps[1], { at: PLAY_LEAD + PLAY_GAP, stars: ["Ticket:B"], links: ["Ticket:A|BLOCKS|Ticket:B"] });
    assert.deepEqual(w.path, ["Ticket:A|BLOCKS|Ticket:B"]);
    assert.equal(w.drawn, false);
  });

  test("with reduced motion the walk is drawn at once, every step still in it", () => {
    const w = skyWalk({ ...walk, times: null });
    assert.equal(w.drawn, true);
    assert.deepEqual(w.steps.flatMap((s) => s.stars), ["Ticket:A", "Ticket:B"]);
  });

  test("a walk the page began before the sky was up is drawn at once, so the sky is never behind the log", () => {
    const w = skyWalk(walk, true);
    assert.equal(w.drawn, true);
    assert.deepEqual(w.steps.flatMap((s) => s.links), ["Ticket:A|BLOCKS|Ticket:B"]);
  });
});
