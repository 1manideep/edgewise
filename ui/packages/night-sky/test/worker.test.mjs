// The package's worker gives the same sky as the page: the same layout, number for number, and the
// same field of background stars. The worker module runs here in a Node worker thread, with `self`
// standing in for a browser worker's scope, exactly as the page posts to it.

import { test, after } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { Worker } from "node:worker_threads";
import { computeLayout, layoutFromResult, layoutInWorker, layoutJob, runLayoutJob } from "../src/layout.ts";
import { buildField } from "../src/scene.ts";

const WORKER = new URL("../src/sky.worker.ts", import.meta.url).href;

// A browser worker's scope, over a Node worker thread: onmessage in, postMessage out.
const shim = `
  const { parentPort, workerData } = require("node:worker_threads");
  globalThis.self = {
    postMessage: (message, transfer) => parentPort.postMessage(message, transfer),
    set onmessage(fn) { parentPort.on("message", (data) => fn({ data })); },
  };
  import(workerData);
`;
const thread = new Worker(shim, { eval: true, workerData: WORKER });
after(() => thread.terminate());

let nextId = 1;
function ask(job) {
  const id = nextId++;
  return new Promise((resolve, reject) => {
    const on = (reply) => {
      if (reply.id !== id) return;
      thread.off("message", on);
      if (reply.ok) resolve(reply.result);
      else reject(new Error(reply.error));
    };
    thread.on("message", on);
    thread.postMessage({ id, ...job });
  });
}

function graph(n, seed = 1) {
  let s = seed;
  const r = () => ((s = (s * 1103515245 + 12345) % 2147483648) / 2147483648);
  const stars = Array.from({ length: n }, (_, i) => ({ id: `s${i}`, kind: i < 6 ? "hub" : "task" }));
  const links = [];
  for (let i = 6; i < n; i++) {
    links.push({ id: `in${i}`, from: `s${i}`, to: `s${i % 6}`, kind: "in" });
    if (r() < 0.6) links.push({ id: `x${i}`, from: `s${i}`, to: `s${6 + Math.floor(r() * (n - 6))}`, kind: "relates" });
  }
  return { stars, links };
}

const plain = (layout) => [...layout].map(([id, p]) => [id, p.x, p.y]);

test("the worker lays out the same sky as the page, number for number", async () => {
  for (const [n, seed] of [[285, 7], [1200, 11]]) {
    const { stars, links } = graph(n, seed);
    const options = { seed, storageKey: null };
    const page = computeLayout(stars, links, options);
    const fromWorker = layoutFromResult(await ask({ type: "layout", job: layoutJob(stars, links, options) }));
    assert.equal(fromWorker.size, n);
    assert.deepEqual(plain(fromWorker), plain(page), `${n} stars, seed ${seed}`);
  }
});

test("a layout job holds only plain data, and gives the same result after crossing threads", () => {
  const { stars, links } = graph(300, 3);
  const job = layoutJob(stars, links, { seed: 3, aspect: 1.6, storageKey: "x", linkLength: undefined });
  assert.deepEqual(Object.keys(job.stars[0]), ["id"]);
  assert.deepEqual(Object.keys(job.links[0]).sort(), ["from", "id", "to"]);
  assert.deepEqual(job.options, { seed: 3, aspect: 1.6, spread: undefined, ticks: undefined });
  const direct = runLayoutJob(job);
  const cloned = runLayoutJob(structuredClone(job));
  assert.deepEqual(cloned.ids, direct.ids);
  assert.deepEqual([...cloned.xy], [...direct.xy]);
});

test("the worker makes the same field of background stars as the page", async () => {
  for (const [seed, w, h] of [[7, 1600, 1000], [3, 450, 900]]) {
    const page = buildField(seed, w, h);
    const fromWorker = await ask({ type: "field", seed, w, h });
    assert.equal(fromWorker.count, page.count);
    assert.deepEqual([...fromWorker.data], [...page.data]);
  }
});

test("a refused job comes back as an error, not a dead worker", async () => {
  await assert.rejects(ask({ type: "layout", job: null }), Error);
  const again = await ask({ type: "field", seed: 1, w: 200, h: 200 });
  assert.ok(again.count > 0);
});

test("where no worker can run, layoutInWorker lays out on the page and gives the same sky", async () => {
  assert.equal(typeof globalThis.Worker, "undefined");
  const { stars, links } = graph(200, 5);
  const options = { seed: 5, storageKey: null, ticks: 150 };
  const fresh = await layoutInWorker(stars, links, options);
  assert.deepEqual(plain(fresh), plain(layoutFromResult(runLayoutJob(layoutJob(stars, links, options)))));
  assert.equal(await layoutInWorker(stars, links, options), fresh, "a second ask is served from the cache");
});

test("the worker's sky is the sky the page drew before the worker existed", async () => {
  // Digests of the layout computed on the page by the package before the worker (commit 855e794),
  // for the same graphs and seeds: positions sorted by id, one "id x y" line each, SHA-256.
  const before = { 285: "bb94d3099c359078", 4000: "2027a5d5ec244db5" };
  for (const [n, seed] of [[285, 7], [4000, 1]]) {
    const { stars, links } = graph(n, seed);
    const l = layoutFromResult(await ask({ type: "layout", job: layoutJob(stars, links, { seed, storageKey: null }) }));
    const h = createHash("sha256");
    for (const [id, p] of [...l].sort((a, b) => (a[0] < b[0] ? -1 : 1))) h.update(`${id} ${p.x} ${p.y}\n`);
    assert.equal(h.digest("hex").slice(0, 16), before[n], `${n} stars`);
  }
});
