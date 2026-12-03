import { test } from "node:test";
import assert from "node:assert/strict";
import { canDrawSky, NO_WEBGL } from "../src/lib/webgl.ts";

const browser = (getContext) => ({ createElement: () => ({ getContext }) });

test("a browser without WebGL 2 is caught before the graph loads", () => {
  assert.equal(canDrawSky(browser(() => null)), false);
  assert.equal(
    canDrawSky(
      browser(() => {
        throw new Error("Web page caused context loss and was blocked");
      }),
    ),
    false,
  );
});

test("a browser with WebGL 2 draws the sky, and the test context is given back", () => {
  let released = 0;
  const gl = { getExtension: (name) => (name === "WEBGL_lose_context" ? { loseContext: () => released++ } : null) };
  assert.equal(canDrawSky(browser((kind) => (kind === "webgl2" ? gl : null))), true);
  assert.equal(released, 1);
});

test("the message says what to do, in one line", () => {
  assert.match(NO_WEBGL.line, /hardware acceleration/);
  assert.match(NO_WEBGL.line, /another browser/);
  assert.doesNotMatch(NO_WEBGL.line, /\n/);
  assert.doesNotMatch(`${NO_WEBGL.title} ${NO_WEBGL.line}`, /—|--/);
});
