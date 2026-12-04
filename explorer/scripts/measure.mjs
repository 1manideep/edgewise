// Measure the built page in headless Chromium: bytes over the wire, time until the engine is ready,
// time for the first full walk, when the night sky is drawn, and screenshots. Run `npm run build` first.
//
//   node scripts/measure.mjs [--runs 3] [--shots DIR] [--port 8860] [--world relate]
//
// With --world the page opens that world (`?world=relate`). A world without written questions has no
// first walk to time; its screenshots show a walk by hand instead.
//
// The page is served from dist/ by a small static server that gzips text and wasm and sends a
// ten-minute cache header, close to what GitHub Pages does. Each profile loads the page cold (a new
// browser context, empty cache) `runs` times and reports the median.

import { createServer } from "node:http";
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";
import { chromium } from "playwright";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const DIST = resolve(HERE, "../dist");
const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : fallback;
};
const RUNS = Number(opt("runs", "3"));
const PORT = Number(opt("port", "8860"));
const SHOTS = resolve(opt("shots", join(HERE, "../shots")));
const WORLD = opt("world", null);

if (!existsSync(join(DIST, "index.html"))) {
  console.error("No dist/index.html: run `npm run build` first.");
  process.exit(1);
}

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".wasm": "application/wasm",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
};
const COMPRESS = new Set([".html", ".js", ".css", ".json", ".wasm"]);
const gzipped = new Map();

const server = createServer((req, res) => {
  const path = decodeURIComponent(new URL(req.url ?? "/", "http://x").pathname);
  let file = normalize(join(DIST, path === "/" ? "index.html" : path));
  if (!file.startsWith(DIST)) {
    res.writeHead(403).end();
    return;
  }
  if (existsSync(file) && statSync(file).isDirectory()) file = join(file, "index.html");
  if (!existsSync(file)) {
    res.writeHead(404).end();
    return;
  }
  const ext = extname(file);
  let body = readFileSync(file);
  const headers = { "content-type": TYPES[ext] ?? "application/octet-stream", "cache-control": "max-age=600" };
  if (COMPRESS.has(ext) && /\bgzip\b/.test(req.headers["accept-encoding"] ?? "")) {
    if (!gzipped.has(file)) gzipped.set(file, gzipSync(body, { level: 6 }));
    body = gzipped.get(file);
    headers["content-encoding"] = "gzip";
  }
  res.writeHead(200, { ...headers, "content-length": body.length }).end(body);
});
await new Promise((r) => server.listen(PORT, "127.0.0.1", r));
const URL_ = `http://127.0.0.1:${PORT}/`;
/** The page's address with these parameters, in the chosen world. */
const at = (params = {}) => {
  const query = new URLSearchParams({ ...(WORLD ? { world: WORLD } : {}), ...params }).toString();
  return query ? `${URL_}?${query}` : URL_;
};
/** Whether the open page has written questions to walk. */
const hasQuestions = async (page) => (await page.locator("#question option").count()) > 0;

const PROFILES = [
  { name: "local", conditions: null },
  // A good home connection: 50 Mbit/s down, 20 ms round trip.
  { name: "50 Mbit/s, 20 ms", conditions: { latency: 20, downloadThroughput: (50e6 / 8) | 0, uploadThroughput: (10e6 / 8) | 0 } },
  // A plain 4G phone: 9 Mbit/s down, 85 ms round trip.
  { name: "9 Mbit/s, 85 ms", conditions: { latency: 85, downloadThroughput: (9e6 / 8) | 0, uploadThroughput: (2e6 / 8) | 0 } },
];

const median = (xs) => {
  const s = [...xs].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)];
};

async function coldLoad(browser, profile) {
  const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  if (profile.conditions) await cdp.send("Network.emulateNetworkConditions", { offline: false, ...profile.conditions });
  const bytes = new Map();
  page.on("requestfinished", async (request) => {
    const sizes = await request.sizes().catch(() => null);
    if (sizes) bytes.set(request.url(), sizes.responseBodySize + sizes.responseHeadersSize);
  });
  const t0 = Date.now();
  await page.goto(at());
  await page.waitForSelector("body[data-ready=true]", { timeout: 120_000 });
  const wall = Date.now() - t0;
  const nav = await page.evaluate(() => {
    const n = performance.getEntriesByType("navigation")[0];
    return { ready: performance.now(), dcl: n ? n.domContentLoadedEventEnd : 0, timings: window.explorerTimings };
  });
  // First walk: press Walk and wait for the why path. Reduced motion takes out the pauses between calls.
  let walk = null;
  let calls = 0;
  if (await hasQuestions(page)) {
    const w0 = await page.evaluate(() => performance.now());
    await page.click("#walk");
    await page.waitForSelector("#why blockquote", { timeout: 60_000 });
    walk = (await page.evaluate(() => performance.now())) - w0;
    calls = await page.locator("#log > li").count();
  }
  // The sky loads on its own after the page is ready; the walk above never waits for it.
  await page.waitForSelector("body[data-sky]", { timeout: 60_000 });
  const sky = await page.evaluate(() => ({ kind: document.body.dataset.sky, at: window.explorerTimings.sky }));
  await page.waitForTimeout(200);
  const sum = (match) => [...bytes.entries()].filter(([u]) => match(u)).reduce((a, [, b]) => a + b, 0);
  const wasmBytes = sum((u) => u.endsWith(".wasm"));
  const skyBytes = sum((u) => /\/night-[^/]*\.js$/.test(u));
  const total = sum(() => true);
  await context.close();
  return { ready: nav.ready, wall, dcl: nav.dcl, timings: nav.timings, walk, calls, sky, wasmBytes, skyBytes, total, requests: bytes.size };
}

async function shots(browser) {
  return WORLD ? worldShots(browser) : demoShots(browser);
}

async function demoShots(browser) {
  mkdirSync(SHOTS, { recursive: true });
  const out = [];
  const desktop = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const page = await desktop.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

  await page.goto(`${URL_}?scope=no-people&q=${encodeURIComponent((await firstQuestion(page)) ?? "")}`);
  await page.waitForSelector("body[data-ready=true]");
  await page.screenshot({ path: join(SHOTS, "1-ready.png") });
  out.push("1-ready.png");

  await page.click("#walk");
  await page.waitForSelector("#why blockquote");
  // Pick a node outside the scope and walk from it: the engine refuses, with a receipt.
  await page.locator(".outside button").first().click();
  await page.click(".actions button:text-is('Walk')");
  await page.waitForSelector(".call.is-refused");
  await page.screenshot({ path: join(SHOTS, "2-walked.png"), fullPage: true });
  out.push("2-walked.png");

  await page.click("#chain-status button");
  await page.locator("#receipts-title").scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(SHOTS, "3-receipts.png") });
  out.push("3-receipts.png");
  await desktop.close();

  const phone = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true });
  const mobile = await phone.newPage();
  mobile.on("pageerror", (e) => errors.push(e.message));
  await mobile.goto(`${URL_}?scope=project-only`);
  await mobile.waitForSelector("body[data-ready=true]");
  await mobile.click("#walk");
  await mobile.waitForSelector("#why blockquote");
  // A page wider than the phone makes the browser zoom out, so compare with the device width itself.
  const overflow = await mobile.evaluate(() => Math.max(document.documentElement.scrollWidth, window.innerWidth) - 390);
  await mobile.screenshot({ path: join(SHOTS, "4-phone.png"), fullPage: true });
  out.push("4-phone.png");
  await phone.close();

  // Without WebGL 2 the page draws the ledger in the sky slot, and the walk works the same.
  const plain = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 } });
  await plain.addInitScript(() => {
    const getContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (type, ...rest) {
      return type === "webgl2" ? null : getContext.call(this, type, ...rest);
    };
  });
  const ledger = await plain.newPage();
  ledger.on("pageerror", (e) => errors.push(e.message));
  await ledger.goto(`${URL_}?scope=no-people`);
  await ledger.waitForSelector("body[data-sky]");
  const fallback = await ledger.evaluate(() => document.body.dataset.sky);
  await ledger.click("#walk");
  await ledger.waitForSelector("#why blockquote");
  await ledger.screenshot({ path: join(SHOTS, "5-ledger.png"), fullPage: true });
  out.push("5-ledger.png");
  await plain.close();
  return { files: out.map((f) => join(SHOTS, f)), errors, phoneOverflow: overflow, fallback };
}

/** Another world's page: ready, a walk by hand from a node outside the scope (refused), the phone width,
 * and the ledger without WebGL 2. */
async function worldShots(browser) {
  mkdirSync(SHOTS, { recursive: true });
  const out = [];
  const errors = [];
  const listen = (page) => {
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  };
  const desktop = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const page = await desktop.newPage();
  listen(page);
  await page.goto(at());
  await page.waitForSelector("body[data-sky]", { timeout: 120_000 });
  await page.screenshot({ path: join(SHOTS, `${WORLD}-1-ready.png`) });
  out.push(`${WORLD}-1-ready.png`);
  await page.locator(".outside button").first().click();
  await page.click(".actions button:text-is('Walk')");
  await page.waitForSelector(".call.is-refused");
  await page.screenshot({ path: join(SHOTS, `${WORLD}-2-refused.png`), fullPage: true });
  out.push(`${WORLD}-2-refused.png`);
  await desktop.close();

  const phone = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true });
  const mobile = await phone.newPage();
  listen(mobile);
  await mobile.goto(at());
  await mobile.waitForSelector("body[data-sky]", { timeout: 120_000 });
  const overflow = await mobile.evaluate(() => Math.max(document.documentElement.scrollWidth, window.innerWidth) - 390);
  await mobile.screenshot({ path: join(SHOTS, `${WORLD}-3-phone.png`), fullPage: true });
  out.push(`${WORLD}-3-phone.png`);
  await phone.close();

  const plain = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 } });
  await plain.addInitScript(() => {
    const getContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (type, ...rest) {
      return type === "webgl2" ? null : getContext.call(this, type, ...rest);
    };
  });
  const ledger = await plain.newPage();
  listen(ledger);
  await ledger.goto(at());
  await ledger.waitForSelector("body[data-sky]", { timeout: 120_000 });
  const fallback = await ledger.evaluate(() => document.body.dataset.sky);
  await ledger.screenshot({ path: join(SHOTS, `${WORLD}-4-ledger.png`), fullPage: true });
  out.push(`${WORLD}-4-ledger.png`);
  await plain.close();
  return { files: out.map((f) => join(SHOTS, f)), errors, phoneOverflow: overflow, fallback };
}

async function firstQuestion(page) {
  await page.goto(URL_);
  await page.waitForSelector("body[data-ready=true]");
  // A question whose written walk asks about a person: under no-people that part is refused.
  return page.evaluate(() => {
    const options = [...document.querySelectorAll("#question option")];
    const pick = options.find((o) => /who|assign|review/i.test(o.textContent ?? "")) ?? options[0];
    return pick?.value;
  });
}

// Chromium's new headless mode draws WebGL with the machine's GPU, as a visitor's browser does. On a
// machine without one, SwiftShader draws it in software (slower); the results name the renderer.
const browser = await chromium.launch({ channel: "chromium", args: ["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
const renderer = await (async () => {
  const page = await browser.newPage();
  const name = await page.evaluate(() => {
    const gl = document.createElement("canvas").getContext("webgl2");
    const info = gl?.getExtension("WEBGL_debug_renderer_info");
    return gl ? String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)) : "no WebGL 2";
  });
  await page.close();
  return name;
})();
console.log("renderer", renderer);
const results = {};
try {
  for (const profile of PROFILES) {
    const runs = [];
    for (let i = 0; i < RUNS; i++) runs.push(await coldLoad(browser, profile));
    results[profile.name] = {
      runs: runs.length,
      ready_ms: Math.round(median(runs.map((r) => r.ready))),
      wasm_ms: Math.round(median(runs.map((r) => r.timings.wasm))),
      bundle_ms: Math.round(median(runs.map((r) => r.timings.bundle))),
      load_ms: Math.round(median(runs.map((r) => r.timings.load))),
      first_walk_ms: runs[0].walk === null ? null : Math.round(median(runs.map((r) => r.walk))),
      first_walk_calls: runs[0].calls,
      sky: runs[0].sky.kind,
      sky_after_ready_ms: Math.round(median(runs.map((r) => r.sky.at - r.ready))),
      transferred_bytes: median(runs.map((r) => r.total)),
      wasm_transferred_bytes: median(runs.map((r) => r.wasmBytes)),
      sky_transferred_bytes: median(runs.map((r) => r.skyBytes)),
      requests: runs[0].requests,
    };
    console.log(profile.name, JSON.stringify(results[profile.name]));
  }
  results.shots = await shots(browser);
  console.log("shots", JSON.stringify(results.shots));
} finally {
  await browser.close();
  server.close();
}
mkdirSync(SHOTS, { recursive: true });
writeFileSync(
  join(SHOTS, WORLD ? `measure-${WORLD}.json` : "measure.json"),
  `${JSON.stringify({ chromium: chromium.name(), renderer, world: WORLD ?? "demo", at: new Date().toISOString(), results }, null, 2)}\n`,
);
if (results.shots.errors.length || results.shots.phoneOverflow > 0 || results.shots.fallback !== "ledger") process.exitCode = 1;
