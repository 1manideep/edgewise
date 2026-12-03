// How long the page's main thread is blocked while a sky opens, in headless Chromium.
//
//   node packages/night-sky/scripts/longtasks.mjs [--n 285,4000] [--port 8862] [--shots DIR] [--runs 3]
//
// Builds the demo for production into a temporary folder, serves it, and opens it cold once per run
// and size. A PerformanceObserver set before any script runs records every long task (over 50 ms) from
// navigation until the sky has drawn its stars and the reveal has finished. Each size reports the
// longest task (median over runs), all long tasks of the median run, when the first star frame was
// drawn, and the layout time. With --shots, a screenshot of each size after the reveal.
//
// Run from ui/ (where vite, react and playwright are installed).

import { createServer } from "node:http";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { build } from "vite";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const DEMO = resolve(HERE, "../demo");
const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : fallback;
};
const SIZES = String(opt("n", "285,4000")).split(",").map(Number);
const PORT = Number(opt("port", "8862"));
const RUNS = Number(opt("runs", "3"));
const SHOTS = opt("shots", null);

const out = mkdtempSync(join(tmpdir(), "night-sky-longtasks-"));
await build({ root: DEMO, logLevel: "error", build: { outDir: out, emptyOutDir: true } });

const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2" };
const server = createServer((req, res) => {
  const path = decodeURIComponent(new URL(req.url ?? "/", "http://x").pathname);
  let file = normalize(join(out, path === "/" ? "index.html" : path));
  if (!file.startsWith(out)) return res.writeHead(403).end();
  if (existsSync(file) && statSync(file).isDirectory()) file = join(file, "index.html");
  if (!existsSync(file)) return res.writeHead(404).end();
  res.writeHead(200, { "content-type": TYPES[extname(file)] ?? "application/octet-stream" });
  res.end(readFileSync(file));
});
await new Promise((r) => server.listen(PORT, "127.0.0.1", r));

// Chromium's new headless mode draws WebGL with the machine's GPU, as a visitor's browser does.
const browser = await chromium.launch({ channel: "chromium", args: ["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });

async function once(n) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await context.addInitScript(() => {
    window.__longTasks = [];
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) window.__longTasks.push({ start: Math.round(e.startTime), ms: Math.round(e.duration) });
    }).observe({ type: "longtask", buffered: true });
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(`http://127.0.0.1:${PORT}/?n=${n}`);
  // The sky is up once its stars are uploaded and drawn; then let the reveal (about 2.5 s) finish.
  await page.waitForFunction((count) => window.__skyStats?.stars === count, n, { timeout: 120_000 });
  const drawn = await page.evaluate(() => window.__skyStats.drawnAt);
  await page.waitForTimeout(3000);
  const result = await page.evaluate(() => ({ tasks: window.__longTasks, stats: window.__skyStats }));
  if (SHOTS && !existsSync(join(SHOTS, `sky-${n}.png`))) {
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: join(SHOTS, `sky-${n}.png`) });
  }
  await context.close();
  const longest = Math.max(0, ...result.tasks.map((t) => t.ms));
  return { n, longest, tasks: result.tasks, drawnAt: Math.round(drawn), layoutMs: Math.round(result.stats.layoutMs ?? -1), renderer: result.stats.renderer, errors };
}

try {
  for (const n of SIZES) {
    const runs = [];
    for (let i = 0; i < RUNS; i++) runs.push(await once(n));
    runs.sort((a, b) => a.longest - b.longest);
    const mid = runs[Math.floor(runs.length / 2)];
    console.log(JSON.stringify({ ...mid, runs: runs.map((r) => r.longest) }));
  }
} finally {
  await browser.close();
  server.close();
  rmSync(out, { recursive: true, force: true });
}
