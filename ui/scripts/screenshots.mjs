// Screenshots of every screen with headless Chromium, and the browser console while they load.
//
//   node scripts/screenshots.mjs <out-dir> [--base http://127.0.0.1:7470] [--only bench]
//
// The API must be running (edgewise ui --port 7470 --no-open). Exits 1 if the console showed any
// error or warning, or a request failed.

import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

const args = process.argv.slice(2);
const out = args.find((a) => !a.startsWith("--") && !["--base", "--only"].includes(args[args.indexOf(a) - 1]));
if (!out) {
  console.error("usage: node scripts/screenshots.mjs <out-dir> [--base URL] [--only bench]");
  process.exit(2);
}
const base = args.includes("--base") ? args[args.indexOf("--base") + 1] : "http://127.0.0.1:7470";
const only = args.includes("--only") ? args[args.indexOf("--only") + 1] : null;
await mkdir(out, { recursive: true });

const sessions = (await (await fetch(`${base}/api/sessions`)).json()).sessions;
const refused = sessions.find((s) => s.refused > 0) ?? sessions[0];
const longest = [...sessions].sort((a, b) => b.step_count - a.step_count)[0] ?? sessions[0];

const DESKTOP = { viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 };
const PHONE = { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true };

const shots = [];
const add = (name, url, opts = {}) => shots.push({ name, url, ...opts });

if (only !== "bench") {
  for (const [size, dev] of [
    ["1280", DESKTOP],
    ["390", PHONE],
  ]) {
    add(`graph-owner-${size}`, "/graph", { dev, wait: "canvas", settle: 900 });
    add(`graph-scoped-node-${size}`, "/graph?view=demo-scoped&node=Ticket%3AQRY-3", {
      dev,
      wait: ".node-panel .props",
      settle: 900,
      full: size === "390",
    });
    add(`graph-scoped-person-${size}`, "/graph?view=demo-scoped&node=Person%3Aorla", {
      dev,
      wait: ".node-panel .notice-out",
      settle: 900,
      full: size === "390",
    });
    add(`graph-walk-${size}`, `/graph?walk=${longest.id}`, { dev, wait: ".walk-banner-text", settle: 1400 });
    add(`agents-${size}`, "/agents", { dev, wait: ".compare-table", full: true });
    add(`walks-${size}`, "/walks", { dev, wait: ".session-item", full: true });
    add(`walks-selected-${size}`, `/walks/${refused.id}`, { dev, wait: ".walk-detail", full: true });
    add(`walks-selected-long-${size}`, `/walks/${longest.id}`, { dev, wait: ".walk-detail", full: true });
    add(`receipts-${size}`, "/receipts", { dev, wait: ".receipts-table", verify: true });
    add(`bench-${size}`, "/bench", { dev, wait: ".screen-head", settle: 600, full: true });
  }
  add("graph-legend-closed-390", "/graph?view=demo-scoped", { dev: PHONE, wait: "canvas", settle: 900, closeLegend: true });
  add("missing-1280", "/nowhere", { dev: DESKTOP, wait: "h1" });
} else {
  for (const [size, dev] of [
    ["1280", DESKTOP],
    ["390", PHONE],
  ]) {
    add(`bench-scripted-${size}`, "/bench", { dev, wait: ".arms-table", full: true });
    add(`bench-scripted-report-${size}`, "/bench", { dev, wait: ".arms-table", full: true, openReport: true });
  }
}

const browser = await chromium.launch();
const problems = [];
const log = [];
for (const s of shots) {
  const ctx = await browser.newContext({ ...s.dev, reducedMotion: "reduce" });
  const page = await ctx.newPage();
  page.on("console", (m) => {
    const line = `[${s.name}] console.${m.type()}: ${m.text()}`;
    log.push(line);
    if (m.type() === "error" || m.type() === "warning") problems.push(line);
  });
  page.on("pageerror", (e) => {
    const line = `[${s.name}] pageerror: ${e.message}`;
    log.push(line);
    problems.push(line);
  });
  page.on("requestfailed", (r) => {
    const f = r.failure()?.errorText ?? "";
    // EventSource and in-flight fetches are aborted when the page closes; that is not a fault.
    if (f.includes("ERR_ABORTED")) return;
    const line = `[${s.name}] requestfailed: ${r.url()} ${f}`;
    log.push(line);
    problems.push(line);
  });
  page.on("response", (r) => {
    if (r.status() >= 400) {
      const line = `[${s.name}] HTTP ${r.status()} ${r.url()}`;
      log.push(line);
      problems.push(line);
    }
  });
  await page.goto(base + s.url, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(s.wait, { timeout: 15000 });
  if (s.settle) await page.waitForTimeout(s.settle);
  if (s.closeLegend) {
    const t = page.locator(".legend-toggle");
    if ((await t.getAttribute("aria-expanded")) === "true") await t.click();
  }
  if (s.verify) {
    await page.getByRole("button", { name: "Verify chain" }).click();
    await page.waitForSelector(".verify-result", { timeout: 10000 });
  }
  if (s.openReport) {
    await page.getByRole("button", { name: /Show report/ }).click();
    await page.waitForSelector(".markdown");
  }
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(250);
  const file = path.join(out, `${s.name}.png`);
  await page.screenshot({ path: file, fullPage: Boolean(s.full) });
  // A cheap check for sideways scrolling at this width.
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  if (overflow > 0) problems.push(`[${s.name}] page is ${overflow}px wider than the viewport`);
  console.log(`saved ${file}`);
  await ctx.close();
}
await browser.close();
await writeFile(path.join(out, only === "bench" ? "console-bench.txt" : "console.txt"), log.join("\n") + "\n");
if (problems.length) {
  console.log(`\n${problems.length} problem(s):\n${problems.join("\n")}`);
  process.exit(1);
}
console.log(`\nconsole clean (${log.length} messages, none errors or warnings)`);
