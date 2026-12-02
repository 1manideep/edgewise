import { test } from "node:test";
import assert from "node:assert/strict";

// A page opened through a link: everything it fetches or links to must stay under the link's prefix.
globalThis.window = { location: { pathname: "/v/link-secret-123/walks/abc", search: "", origin: "http://localhost" } };
const { BASE, ON_LINK, withBase, stripBase } = await import("../src/lib/base.ts");

test("a link's pages keep the link's prefix on every path", () => {
  assert.equal(BASE, "/v/link-secret-123");
  assert.equal(ON_LINK, true);
  assert.equal(withBase("/api/graph"), "/v/link-secret-123/api/graph");
  assert.equal(withBase("/graph?walk=w1"), "/v/link-secret-123/graph?walk=w1");
  assert.equal(withBase("/api/events"), "/v/link-secret-123/api/events");
  // Already inside the link, or not an app path: unchanged, so nothing is prefixed twice.
  assert.equal(withBase("/v/link-secret-123/walks"), "/v/link-secret-123/walks");
  assert.equal(withBase("https://example.org/"), "https://example.org/");
});

test("the router sees app paths without the prefix", () => {
  assert.equal(stripBase("/v/link-secret-123/walks/abc"), "/walks/abc");
  assert.equal(stripBase("/v/link-secret-123"), "/");
  assert.equal(stripBase("/v/link-secret-1234/graph"), "/v/link-secret-1234/graph"); // another link is not ours
  assert.equal(stripBase("/graph"), "/graph");
});
