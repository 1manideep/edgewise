// A made-up graph for the demo and the speed test: hubs with clusters around them, a few people who
// link across clusters, and enough cross links to reach the asked-for count. Seeded, so it is the same
// every load.

import { rng, type SkyLink, type SkyStar } from "../src/index.ts";

const WORDS = ["Orbit", "Lumen", "Cinder", "Harbor", "Quill", "Meridian", "Vesper", "Atlas", "Juniper", "Ember", "Solace", "Tide"];

export function synthetic(n: number, m: number, seed = 3): { stars: SkyStar[]; links: SkyLink[] } {
  const r = rng(seed);
  const hubs = Math.max(3, Math.round(n / 260));
  const people = Math.max(4, Math.round(n / 40));
  const stars: SkyStar[] = [];
  for (let i = 0; i < hubs; i++) stars.push({ id: `hub-${i}`, kind: "hub", name: `${WORDS[i % WORDS.length]} ${i >= WORDS.length ? i : ""}`.trim(), designation: `H${i}` });
  for (let i = 0; i < people; i++) stars.push({ id: `person-${i}`, kind: "person", name: `Person ${i}`, designation: `P${i}` });
  const rest = n - hubs - people;
  for (let i = 0; i < rest; i++) {
    const t = r();
    const kind = t < 0.5 ? "task" : t < 0.7 ? "note" : t < 0.85 ? "decision" : "change";
    stars.push({ id: `${kind}-${i}`, kind, name: `${kind} ${i}`, designation: `${kind.slice(0, 1).toUpperCase()}-${i}` });
  }
  const links: SkyLink[] = [];
  const seen = new Set<string>();
  const add = (a: string, b: string, kind: string) => {
    const id = `${a}|${kind}|${b}`;
    if (a === b || seen.has(id)) return;
    seen.add(id);
    links.push({ id, from: a, to: b, kind });
  };
  const cluster = new Map<string, number>();
  for (const s of stars.slice(hubs + people)) {
    const h = Math.floor(Math.pow(r(), 1.4) * hubs);
    cluster.set(s.id, h);
    add(s.id, `hub-${h}`, "in");
  }
  const members: string[][] = Array.from({ length: hubs }, () => []);
  for (const [id, h] of cluster) members[h]!.push(id);
  for (let i = 0; i < people; i++) {
    for (let j = 0; j < 3 + Math.floor(r() * 6); j++) {
      const list = members[Math.floor(r() * hubs)]!;
      if (list.length) add(list[Math.floor(r() * list.length)]!, `person-${i}`, "owns");
    }
  }
  let guard = 0;
  while (links.length < m && guard++ < m * 20) {
    const list = members[Math.floor(r() * hubs)]!;
    if (list.length < 2) continue;
    const a = list[Math.floor(r() * list.length)]!;
    const b = r() < 0.92 ? list[Math.floor(r() * list.length)]! : stars[hubs + people + Math.floor(r() * rest)]!.id;
    add(a, b, r() < 0.5 ? "relates" : r() < 0.7 ? "blocks" : "cites");
  }
  return { stars, links };
}
