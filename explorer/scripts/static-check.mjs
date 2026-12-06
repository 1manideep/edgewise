// Check the built page as a plain static host serves it from a sub-path, the way GitHub Pages serves a
// project site (https://<user>.github.io/<repo>/): no console error, no failed request, no request
// outside the sub-path, the engine ready, and one call by hand answered. Reports the bytes over the
// wire by kind, the time to the first usable state, the wasm's content type, and two screenshots.
//
// The server is not started here, so the check sees exactly what that server sends. For example:
//
//   npx vite build --outDir /tmp/site/edgewise --emptyOutDir
//   python3 -m http.server 8870 --bind 127.0.0.1 --directory /tmp/site
//   node scripts/static-check.mjs --url "http://127.0.0.1:8870/edgewise/?world=relate" --shots DIR
//
// "Usable" is the moment the page marks itself ready (body[data-ready=true]: the store is loaded and
// the engine answers); the call by hand after it is timed on its own.

import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { chromium } from "playwright";

const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : fallback;
};
const URL_ = opt("url", null);
const SHOTS = resolve(opt("shots", "shots"));
if (!URL_) {
  console.error('Pass --url, the page\'s address under its sub-path, for example "http://127.0.0.1:8870/edgewise/?world=relate".');
  process.exit(2);
}
const page_url = new URL(URL_);
// Everything the page asks for must sit under the folder the page is served from.
const BASE = new URL(".", page_url).href;
const NAME = page_url.searchParams.get("world") ?? "demo";

const kindOf = (url) => {
  if (url.endsWith(".wasm")) return "wasm";
  if (url.endsWith(".bundle.json")) return "bundle";
  if (/\.(js|mjs)$/.test(url)) return "script";
  if (/\.(woff2?|ttf|otf)$/.test(url)) return "font";
  if (url.endsWith(".css")) return "style";
  if (url.endsWith(".html") || url === BASE || url.startsWith(`${BASE}?`)) return "page";
  return "other";
};

const browser = await chromium.launch({ channel: "chromium", args: ["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
const report = { url: URL_, base: BASE, at: new Date().toISOString() };
let failed = false;
try {
  const context = await browser.newContext({ reducedMotion: "reduce", viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  const errors = [];
  const warnings = [];
  const outside = [];
  const bad = [];
  const bytes = new Map();
  const types = new Map();
  const encodings = new Map();
  const watch = (target) => {
    target.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
      else if (m.type() === "warning") warnings.push(m.text());
    });
    target.on("pageerror", (e) => errors.push(`page error: ${e.message}`));
  };
  watch(page);
  page.on("worker", (w) => w.on("console", (m) => m.type() === "error" && errors.push(`worker: ${m.text()}`)));
  page.on("request", (r) => {
    const u = r.url();
    if (!u.startsWith(BASE) && !u.startsWith("data:") && !u.startsWith("blob:")) outside.push(u);
  });
  page.on("requestfailed", (r) => bad.push(`${r.url()}: ${r.failure()?.errorText}`));
  page.on("response", (r) => {
    if (r.status() >= 400) bad.push(`${r.url()}: HTTP ${r.status()}`);
    types.set(r.url(), r.headers()["content-type"] ?? null);
    encodings.set(r.url(), r.headers()["content-encoding"] ?? "identity");
  });
  page.on("requestfinished", async (r) => {
    const sizes = await r.sizes().catch(() => null);
    if (sizes) bytes.set(r.url(), sizes.responseBodySize + sizes.responseHeadersSize);
  });

  const t0 = Date.now();
  await page.goto(URL_);
  await page.waitForSelector("body[data-ready]", { timeout: 180_000 });
  const state = await page.evaluate(() => document.body.dataset.ready);
  const wall = Date.now() - t0;
  const ready = await page.evaluate(() => ({ at: performance.now(), timings: window.explorerTimings ?? null }));
  report.ready = { state, wall_ms: wall, page_ms: Math.round(ready.at), timings: ready.timings };
  if (state !== "true") throw new Error(`the page did not get ready: data-ready=${state}`);
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, `static-${NAME}-ready.png`) });

  // One call by hand: walk from a node outside the grant. The engine refuses it, with a receipt.
  const c0 = Date.now();
  await page.locator(".outside button").first().click();
  await page.click(".actions button:text-is('Walk')");
  await page.waitForSelector(".call.is-refused", { timeout: 60_000 });
  report.first_call_ms = Date.now() - c0;
  await page.waitForSelector("body[data-sky]", { timeout: 120_000 });
  report.sky = await page.evaluate(() => ({ kind: document.body.dataset.sky, at_ms: Math.round(window.explorerTimings?.sky ?? 0) }));
  await page.waitForTimeout(300);
  await page.screenshot({ path: join(SHOTS, `static-${NAME}-call.png`), fullPage: true });

  const by = {};
  for (const [u, n] of bytes) {
    const k = kindOf(u);
    by[k] = (by[k] ?? 0) + n;
  }
  report.transferred = { bytes: [...bytes.values()].reduce((a, b) => a + b, 0), requests: bytes.size, by_kind: by };
  report.wasm_content_type = [...types.entries()].find(([u]) => u.endsWith(".wasm"))?.[1] ?? null;
  report.bundle_content_type = [...types.entries()].find(([u]) => u.endsWith(".bundle.json"))?.[1] ?? null;
  // A plain static server sends files as they are on disk; a host that compresses says so here.
  report.content_encodings = [...new Set([...encodings.values()])];
  report.errors = errors;
  report.warnings = warnings;
  report.outside_base = outside;
  report.failed_requests = bad;
  report.shots = [`static-${NAME}-ready.png`, `static-${NAME}-call.png`].map((f) => join(SHOTS, f));
  failed = errors.length > 0 || outside.length > 0 || bad.length > 0;
  await context.close();
} catch (e) {
  report.crash = String(e);
  failed = true;
} finally {
  await browser.close();
}
mkdirSync(SHOTS, { recursive: true });
writeFileSync(join(SHOTS, `static-${NAME}.json`), `${JSON.stringify(report, null, 2)}\n`);
console.log(JSON.stringify(report, null, 2));
if (failed) process.exitCode = 1;
