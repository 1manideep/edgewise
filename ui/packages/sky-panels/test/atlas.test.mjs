import { test } from "node:test";
import assert from "node:assert/strict";
import { atlasName, cardSpot, nameSpots } from "../src/atlas.ts";

const box = { w: 400, h: 300 };
const card = { w: 120, h: 80 };

test("a card sits to the star's right when it fits", () => {
  assert.deepEqual(cardSpot({ x: 100, y: 100 }, card, box), { left: 120, top: 86, side: "right" });
});

test("near the right edge it flips to the left; with no room either side it goes under", () => {
  assert.equal(cardSpot({ x: 350, y: 100 }, card, box).side, "left");
  const narrow = { w: 200, h: 300 };
  const s = cardSpot({ x: 100, y: 60 }, card, narrow);
  assert.equal(s.side, "below");
  assert.equal(s.left, 40);
  assert.equal(cardSpot({ x: 100, y: 260 }, card, narrow).side, "above");
});

test("a card never leaves the view or covers the room kept clear", () => {
  for (const [x, y] of [[0, 0], [399, 299], [200, 2], [5, 298]]) {
    const s = cardSpot({ x, y }, card, box, { clear: { top: 40, bottom: 30 } });
    assert.ok(s.left >= 6 && s.left + card.w <= box.w - 6, `x ${x},${y}`);
    assert.ok(s.top >= 46 && s.top + card.h <= box.h - 36, `y ${x},${y}`);
  }
  const under = cardSpot({ x: 100, y: 10 }, card, { w: 200, h: 300 }, { clear: { top: 40 } });
  assert.equal(under.side, "below");
  assert.equal(under.top, 46);
});

test("names are spaced capitals", () => {
  assert.equal(atlasName("Claude Code"), "C L A U D E   C O D E");
});

const view = { k: 1, tx: 0, ty: 0 };
const measure = (t) => t.length * 7;
const square = (x, y, s) => [x, y, x + s, y, x + s, y + s, x, y + s, x, y];

test("a name sits above its border's top, inside the view", () => {
  const [s] = nameSpots([{ id: "a", text: "A", lines: [square(100, 100, 80)] }], view, box, { measure });
  assert.equal(s.y, 92);
  assert.ok(s.box[0] >= 0 && s.box[2] <= box.w);
});

test("a name that would overlap another goes below, and one with no clear place is left out", () => {
  const lines = [square(100, 100, 80)];
  const spots = nameSpots(
    [
      { id: "a", text: "AAAA", lines },
      { id: "b", text: "BBBB", lines },
      { id: "c", text: "CCCC", lines },
    ],
    view,
    box,
    { measure },
  );
  assert.deepEqual(spots.map((s) => s.id), ["a", "b"]);
  assert.ok(spots[1].y > 180);
  for (let i = 0; i < spots.length; i++)
    for (let j = i + 1; j < spots.length; j++) {
      const p = spots[i].box, q = spots[j].box;
      assert.ok(!(p[0] < q[2] && q[0] < p[2] && p[1] < q[3] && q[1] < p[3]));
    }
});

test("names keep out of the room kept clear at the top", () => {
  const spots = nameSpots([{ id: "a", text: "A", lines: [square(100, 10, 80)] }], view, box, { measure, clear: { top: 40 } });
  assert.equal(spots[0].y, 108);
});
