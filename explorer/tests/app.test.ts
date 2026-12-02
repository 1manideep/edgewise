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
  test("a call before begin is refused, and still leaves a receipt", () => {
    const ex = fresh();
    const o = ex.call("open", { op: "find", text: "export", k: 5 });
    assert.match(o.error ?? "", /Call begin first/);
    assert.equal(o.receipt?.reason, "REFUSED");
    assert.equal(ex.receipts("open").breaksAt, null);
  });

  test("a demo walk under no-people: people are refused, budgets fall, the chain holds", () => {
    const ex = fresh();
    const q = ex.info().questions.find((x) => /assigned/i.test(x.question));
    assert.ok(q);
    const { question, calls } = ex.plan("no-people", q.id);
    const outcomes = calls.map((c: Call) => ex.call("no-people", c));
    assert.equal(outcomes[0]?.error, null);
    assert.ok(outcomes.some((o) => o.error !== null), "the ASSIGNED_TO hop is refused");
    const last = outcomes[outcomes.length - 1];
    assert.ok(last?.budget && last.budget.items_left < last.limits.max_items_per_session);
    assert.ok(last?.seen.length);
    assert.ok(last.seen.every((id) => !id.startsWith("Person:")), "no person is ever shown");

    const answer = honestAnswer(question, last.seen);
    assert.notEqual(answer.text, question.answer, "the scope hides part of the answer");
    const a = ex.call("no-people", { op: "answer", text: answer.text, cites: answer.cites });
    assert.equal(a.error, null);
    const why = ex.call("no-people", { op: "why", answer_id: (a.result as { answer_id: string }).answer_id });
    assert.equal(why.error, null);

    const r = ex.receipts("no-people");
    assert.equal(r.entries.length, calls.length + 2);
    assert.equal(r.breaksAt, null);
    assert.ok(r.entries.some((e) => e.reason === "REFUSED"));
    assert.equal(ex.tamper("no-people", 2), 2, "editing an entry breaks the chain there");
    assert.equal(ex.receipts("no-people").breaksAt, null, "the real log is untouched");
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
    ex.call("open", { op: "begin", question: "What blocks the export?" });
    assert.equal(ex.receipts("open").entries.length, 1);
    ex.restart("open");
    assert.equal(ex.receipts("open").entries.length, 0);
    assert.match(ex.call("open", { op: "end" }).error ?? "", /Unknown session/);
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
