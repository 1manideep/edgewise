// The budget meters: hops, items and characters used against the grant's limits.

import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { budgetMeters } from "../src/app/meters.ts";
import { Explorer } from "../src/app/explorer.ts";
import { RelateWasm } from "../src/engine/relate.ts";
import { demoBundle, relateDb } from "./helpers.ts";

const limits = { max_hops_per_session: 8, max_items_per_session: 25, max_chars_per_session: 12000, max_items_per_call: 10 };

describe("budget meters", () => {
  test("before the first call nothing is used, and nothing reads as full", () => {
    const m = budgetMeters(limits, null);
    assert.deepEqual(
      m.map((x) => [x.name, x.used, x.total, x.share, x.full]),
      [
        ["hops", 0, 8, 0, false],
        ["items", 0, 25, 0, false],
        ["characters", 0, 12000, 0, false],
      ],
    );
  });

  test("used is the limit minus what the walker says is left", () => {
    const [hops, items, chars] = budgetMeters(limits, { hops_left: 5, items_left: 20, chars_left: 10739 });
    assert.equal(hops?.used, 3);
    assert.equal(items?.used, 5);
    assert.equal(chars?.used, 1261);
    assert.equal(items?.share, 0.2);
  });

  test("a spent limit reads as full", () => {
    const [hops] = budgetMeters(limits, { hops_left: 0, items_left: 25, chars_left: 12000 });
    assert.equal(hops?.used, 8);
    assert.equal(hops?.full, true);
    assert.equal(hops?.share, 1);
  });

  test("after a demo walk, each meter shows what the walker spent", () => {
    const ex = new Explorer(new RelateWasm(relateDb()), demoBundle());
    const scope = ex.info().scopes[0]?.id as string;
    const q = ex.info().questions[0]?.id as string;
    const { calls } = ex.plan(scope, q);
    let last = null;
    for (const c of calls) last = ex.call(scope, c);
    assert.ok(last?.budget);
    for (const m of budgetMeters(last.limits, last.budget)) {
      assert.ok(m.used >= 0 && m.used <= m.total, m.name);
    }
    const items = budgetMeters(last.limits, last.budget).find((m) => m.name === "items");
    assert.equal(items?.used, last.limits.max_items_per_session - last.budget.items_left);
  });
});
