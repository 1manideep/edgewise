import { test } from "node:test";
import assert from "node:assert/strict";
import { joinNames, routeSteps, routeText, seenBy, visibleRows } from "../src/access.ts";

const kofi = {
  nodes: ["Project:BCN", "Ticket:BCN-3", "Person:kofi"],
  edges: [
    ["Ticket:BCN-3", "IN_PROJECT", "Project:BCN"],
    ["Ticket:BCN-3", "ASSIGNED_TO", "Person:kofi"],
  ],
};
const rows = [
  { region: "r2", scope: "gemini", holders: [], sees: false, line: "The rule leaves out every Ticket.", detail: "x", rule: "label" },
  { region: "r1", scope: "claude-code", holders: [{ name: "claude-code" }], sees: true, depth: 2, path: kofi },
  { region: "r3", scope: "chatgpt", holders: [{ name: "chatgpt" }, { name: "ada" }], sees: true, depth: 1, path: kofi },
];

test("a path reads as the owner's command prints it", () => {
  assert.equal(routeText(kofi), "Project:BCN <-IN_PROJECT- Ticket:BCN-3 -ASSIGNED_TO-> Person:kofi");
  assert.deepEqual(routeSteps(kofi).map((s) => s.way), ["in", "out"]);
  assert.equal(routeText({ nodes: ["a"], edges: [] }), "a");
  assert.equal(routeText({ nodes: [], edges: [] }), "");
});

test("the owner sees every region, the ones that see the node first", () => {
  assert.deepEqual(visibleRows(rows, "owner").map((r) => r.scope), ["chatgpt", "claude-code", "gemini"]);
  assert.equal(visibleRows(rows, "owner")[2].line, "The rule leaves out every Ticket.");
});

test("an agent never gets a region that does not see the node, nor any why-not", () => {
  const mine = visibleRows(rows, "agent");
  assert.deepEqual(mine.map((r) => r.scope), ["chatgpt", "claude-code"]);
  for (const r of mine) {
    assert.equal(r.line, undefined);
    assert.equal(r.detail, undefined);
    assert.equal(r.rule, undefined);
  }
  assert.deepEqual(visibleRows([rows[0]], "agent"), []);
});

test("who can see, in one line", () => {
  assert.equal(seenBy(rows), "claude-code, chatgpt and ada");
  assert.equal(seenBy([rows[0]]), "no one");
  assert.equal(joinNames(["a", "b"]), "a and b");
});
