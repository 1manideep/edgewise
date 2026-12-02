// The page's engine facade, driven the way the page drives it: pick a scope, walk a demo question,
// read the region, the receipts and the boundary.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { honestAnswer } from "../src/app/answer.ts";
import { Explorer, type Call } from "../src/app/explorer.ts";
import { RELATE_WASM } from "../src/app/version.ts";
import { RelateWasm } from "../src/engine/relate.ts";
import { demoBundle, EXPLORER, relateDb } from "./helpers.ts";

const fresh = (): Explorer => new Explorer(new RelateWasm(relateDb()), demoBundle());

describe("the page names the Relate build it runs", () => {
  test("version, package.json and the page text agree", () => {
    const pkg = JSON.parse(readFileSync(join(EXPLORER, "package.json"), "utf8")) as { dependencies: Record<string, string> };
    const wasm = JSON.parse(
      readFileSync(join(EXPLORER, "node_modules/@relate/relate-wasm/package.json"), "utf8"),
    ) as { version: string };
    assert.equal(pkg.dependencies["@relate/relate-wasm"], RELATE_WASM);
    assert.equal(wasm.version, RELATE_WASM);
    assert.match(readFileSync(join(EXPLORER, "index.html"), "utf8"), new RegExp(`Relate ${RELATE_WASM.replaceAll(".", "\\.")} compiled`));
  });
});

describe("scope cards", () => {
  const ex = fresh();

  test("the demo store, its three scopes and twenty questions", () => {
    const info = ex.info();
    assert.equal(info.load.nodes, 285);
    assert.equal(info.load.edges, 612);
    assert.deepEqual(
      info.scopes.map((s) => s.id),
      ["no-people", "open", "project-only"],
    );
    assert.equal(info.questions.length, 20);
  });

  test("no-people hides every person, the edges to them and two ticket fields", () => {
    const card = ex.card("no-people");
    const person = card.labels.find((l) => l.label === "Person");
    assert.equal(person?.visible, false);
    assert.equal(card.nodes.total, 285);
    assert.equal(card.nodes.visible, 285 - (person?.nodes ?? 0));
    for (const r of card.relationships) {
      const touchesPeople = r.from.includes("Person") || r.to.includes("Person");
      assert.equal(r.allowed === null, touchesPeople, r.type);
      if (r.allowed === null) assert.equal(r.visible, 0, r.type);
    }
    assert.deepEqual(card.labels.find((l) => l.label === "Ticket")?.hidden, ["body", "created"]);
    assert.ok(card.toml.includes('id = "no-people"'));
  });

  test("open sees everything", () => {
    const card = ex.card("open");
    assert.equal(card.nodes.visible, card.nodes.total);
    assert.equal(card.edges.visible, card.edges.total);
  });

  test("a node outside the scope shows no fields", () => {
    const person = ex.region("no-people").nodes.find((n) => n.label === "Person");
    assert.ok(person);
    const d = ex.node("no-people", person.id);
    assert.equal(d?.in_scope, false);
    assert.deepEqual(d?.props, {});
    assert.ok(d?.edges.every((e) => !e.in_scope));
  });
});

describe("walking as the agent", () => {
  test("a call with no question open starts one, and its first result states the budget and region", () => {
    const ex = fresh();
    const first = ex.call("no-people", { op: "find", text: "export" });
    assert.equal(first.error, null);
    assert.equal(first.receipt?.reason, "OK");
    assert.ok(first.session);
    assert.equal(first.ended, false);
    const card = ex.card("no-people");
    assert.equal(first.opening?.region, card.nodes.visible, "the region is every node the scope may see");
    assert.equal(first.opening?.region, 273);
    assert.deepEqual(
      { hops: first.opening?.hops, nodes: first.opening?.nodes, chars: first.opening?.chars },
      { hops: card.limits.max_hops_per_session, nodes: card.limits.max_items_per_session, chars: card.limits.max_chars_per_session },
    );
    assert.ok(first.text.startsWith(`session ${first.session}. Budget: `), first.text);
    assert.match(first.text.split("\n")[0] ?? "", /Region: 273 nodes; /);
    assert.ok(!first.text.includes("Person"), "the opening names no hidden label");

    const second = ex.call("no-people", { op: "find", text: "release" });
    assert.equal(second.session, first.session, "the next call stays on the open question");
    assert.equal(second.opening, null, "only the first result states the opening");
    assert.equal(second.text.split("\n")[0], `session ${first.session}`);
  });

  test("a refusal is the tool error the agent reads, and still leaves a receipt", () => {
    const ex = fresh();
    const o = ex.call("open", { op: "walk", node: "Ticket" });
    assert.ok(o.error);
    assert.equal(o.result, null);
    assert.equal(o.text, `Error executing tool walk: ${o.error}`);
    assert.equal(o.receipt?.reason, "REFUSED");
    assert.equal(ex.receipts("open").breaksAt, null);
  });

  test("a demo walk under no-people: people are refused, budgets fall, the chain holds", () => {
    const ex = fresh();
    const q = ex.info().questions.find((x) => /assigned/i.test(x.question));
    assert.ok(q);
    const { question, calls } = ex.plan("no-people", q.id);
    assert.ok(calls.every((c) => c.op === "find" || c.op === "walk"), "the written walk is finds and walks only");
    const outcomes = calls.map((c: Call) => ex.call("no-people", c));
    assert.equal(outcomes[0]?.error, null);
    assert.ok(outcomes.some((o) => o.error !== null), "the ASSIGNED_TO hop is refused");
    assert.equal(new Set(outcomes.map((o) => o.session)).size, 1, "the whole walk is one question");
    const last = outcomes[outcomes.length - 1];
    assert.ok(last?.budget && last.budget.items_left < last.limits.max_items_per_session);
    assert.ok(last?.seen.length);
    assert.ok(last.seen.every((id) => !id.startsWith("Person:")), "no person is ever shown");

    const answer = honestAnswer(question, last.seen);
    assert.notEqual(answer.text, question.answer, "the scope hides part of the answer");
    const a = ex.call("no-people", { op: "answer", text: answer.text, cites: answer.cites });
    assert.equal(a.error, null);
    assert.equal(a.ended, true, "answer ends the question");
    assert.equal(a.session, last.session);
    assert.deepEqual(a.seen, last.seen, "what the question saw still shows after its answer");
    const why = ex.call("no-people", { op: "why", answer_id: (a.result as { answer_id: string }).answer_id });
    assert.equal(why.error, null);
    assert.equal(why.session, a.session, "why starts no question");

    const r = ex.receipts("no-people");
    assert.equal(r.entries.length, calls.length + 2);
    assert.equal(r.breaksAt, null);
    assert.ok(r.entries.some((e) => e.reason === "REFUSED"));
    assert.equal(ex.tamper("no-people", 2), 2, "editing an entry breaks the chain there");
    assert.equal(ex.receipts("no-people").breaksAt, null, "the real log is untouched");
  });

  test("after an answer, the next call starts a new question with the whole budget", () => {
    const ex = fresh();
    const f = ex.call("open", { op: "find", text: "export" });
    const a = ex.call("open", { op: "answer", text: "The export.", cites: f.seen.slice(0, 1) });
    assert.equal(a.error, null);
    assert.equal(a.ended, true);
    const next = ex.call("open", { op: "find", text: "export" });
    assert.notEqual(next.session, f.session);
    assert.equal(next.ended, false);
    assert.ok(next.opening, "a new question states its opening again");
    assert.deepEqual(next.budget, f.budget, "the same first call costs the same on a fresh budget");
  });

  test("the same walk under open answers in full", () => {
    const ex = fresh();
    const q = ex.info().questions.find((x) => /assigned/i.test(x.question));
    assert.ok(q);
    const { question, calls } = ex.plan("open", q.id);
    const outcomes = calls.map((c) => ex.call("open", c));
    assert.ok(outcomes.every((o) => o.error === null));
    const seen = outcomes[outcomes.length - 1]?.seen ?? [];
    assert.deepEqual(honestAnswer(question, seen), { text: question.answer, cites: question.needs });
  });

  test("start over gives a fresh grant and an empty log", () => {
    const ex = fresh();
    const f = ex.call("open", { op: "find", text: "What blocks the export?" });
    const a = ex.call("open", { op: "answer", text: "The export.", cites: f.seen.slice(0, 1) });
    const answerId = (a.result as { answer_id: string }).answer_id;
    assert.equal(ex.receipts("open").entries.length, 2);
    ex.restart("open");
    assert.equal(ex.receipts("open").entries.length, 0);
    assert.match(ex.call("open", { op: "why", answer_id: answerId }).error ?? "", /Unknown answer id/);
  });
});

describe("the honest answer", () => {
  const q = { answer: "Ana fixed it in abc123.", needs: ["Person:ana", "Commit:abc123"] };

  test("everything needed was shown: the question's answer", () => {
    assert.deepEqual(honestAnswer(q, ["Commit:abc123", "Person:ana", "Ticket:X-1"]), { text: q.answer, cites: q.needs });
  });

  test("part was shown: say so, cite only that", () => {
    const a = honestAnswer(q, ["Commit:abc123"]);
    assert.deepEqual(a.cites, ["Commit:abc123"]);
    assert.ok(!a.text.includes("Ana"));
  });

  test("nothing was shown: no answer, no cites", () => {
    assert.deepEqual(honestAnswer(q, []).cites, []);
  });
});
