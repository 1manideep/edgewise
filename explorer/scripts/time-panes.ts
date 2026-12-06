// What each step of the two-pane facade costs on the relate world, in Node with Relate's WebAssembly
// build: loading the bundle, opening each view, the digest, every recorded contrast on both panes, the
// owner's why-not for each, and who-can-see. The numbers in docs/specs/browser-explorer.md section 11
// come from here.
//
//   node scripts/time-panes.ts            (needs public/relate.bundle.json; see that section)
//
// Each step runs once, on a fresh store, in the order a page would run it, so the first call of each
// kind carries its one-off work (a view's region, the digest) and later ones do not.

import { readFileSync } from "node:fs";
import { CONTRASTS_FORMAT, OPEN, Panes, type ContrastsFile } from "../src/engine/panes.ts";
import { RelateWasm } from "../src/engine/relate.ts";
import { RELATE_CONTRASTS, relateBundle, relateDb } from "../tests/helpers.ts";

const ms = (t0: number): number => Math.round(performance.now() - t0);
const rows: [string, number][] = [];
const time = <T>(what: string, work: () => T): T => {
  const t0 = performance.now();
  const out = work();
  rows.push([what, ms(t0)]);
  return out;
};

const bundle = time("read and parse relate.bundle.json", relateBundle);
const db = new RelateWasm(relateDb());
const panes = time("Panes.open: load the bundle into Relate", () => Panes.open(db, bundle));
const file = JSON.parse(readFileSync(RELATE_CONTRASTS, "utf8")) as ContrastsFile;
if (file.format !== CONTRASTS_FORMAT) throw new Error(`unknown contrasts format ${file.format}`);
const role = file.role;
time(`open the ${role} view (its region)`, () => panes.walker(role));
time("open the open link's view", () => panes.walker(OPEN));
const digest = time("digest (once, then kept)", () => panes.digest());
const each: number[] = [];
for (const c of file.contrasts) {
  const t0 = performance.now();
  const side = panes.compare(role, c.call, c.setup);
  each.push(performance.now() - t0);
  if (side.leaks.length > 0) throw new Error(`contrast ${c.n} leaks ${side.leaks.join(", ")}`);
}
rows.push([`compare, ${each.length} recorded contrasts (median)`, Math.round(median(each))]);
rows.push(["compare, slowest", Math.round(Math.max(...each))]);
const why: number[] = [];
for (const c of file.contrasts) {
  const t0 = performance.now();
  panes.whyNot(c.planted.id, role);
  why.push(performance.now() - t0);
}
rows.push(["whyNot (median)", Math.round(median(why))]);
const first = file.contrasts[0]?.planted.id as string;
time("whoCanSee, first call (writes every region)", () => panes.whoCanSee(first));
time("whoCanSee, later calls", () => panes.whoCanSee(first));

console.log(`relate world: ${panes.loaded?.nodes} nodes, ${panes.loaded?.edges} edges, digest ok: ${digest.ok}`);
for (const [what, n] of rows) console.log(`${String(n).padStart(6)} ms  ${what}`);

function median(xs: number[]): number {
  const s = [...xs].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? (s[mid] as number) : ((s[mid - 1] as number) + (s[mid] as number)) / 2;
}
