// Shortest paths in the store: breadth first from both ends, one Cypher statement per level.
// A port of src/edgewise/shortest.py. Relate's ALL SHORTEST over a quantified pattern whose every step
// carries a WHERE enumerates trails, seconds a call on a large region; here each level is one statement
// over a whole frontier, and the search grows from whichever end has the smaller frontier until the two
// meet. Of several shortest paths, the one whose node ids, then links (from id, type, to id), sort first.

import { cmp, sorted, type PyValue } from "./py.ts";
import type { Row as DbRow } from "./relate.ts";

export type Edge = [string, string, string];
/** One link found at one level: the frontier node, the link, and the node it reaches. */
export type Row = [string, Edge, string];

export interface Route {
  nodes: string[];
  edges: Edge[];
}

/** Every allowed link at ``frontier``: grown from the start, each step leaves a frontier node; grown back
 * from the target (``back``), each step arrives at one. ``first`` marks the first level of either end. */
export type Expand = (frontier: readonly string[], opts: { back: boolean; first: boolean }) => Row[];

export type Template = (
  frontier: readonly string[],
  outTypes: readonly string[],
  inTypes: readonly string[],
  labels: readonly string[] | null,
  opts: { back: boolean; first: boolean },
) => string;

/** An Expand that runs ``template`` with ``run``: steps follow a type of ``out`` leaving the node they
 * stand on or a type of ``into`` arriving at it, and land on a label of ``labels`` (any when null). */
export function expander(
  run: (cypher: string, params: Record<string, unknown>) => DbRow[],
  labelOf: (id: string) => string | null,
  out: Iterable<string>,
  into: Iterable<string>,
  labels: Iterable<string> | null,
  template: Template,
): Expand {
  const outTypes = sorted(new Set(out));
  const inTypes = sorted(new Set(into));
  const wanted = labels === null ? null : sorted(new Set(labels));
  return (frontier, { back, first }) => {
    // Grown back from the target, a step arrives at the frontier node: the types swap ends.
    const [leave, arrive] = back ? [inTypes, outTypes] : [outTypes, inTypes];
    const groups = new Map<string, string[]>();
    for (const id of frontier) {
      const label = labelOf(id);
      if (label === null) continue;
      const group = groups.get(label);
      if (group) group.push(id);
      else groups.set(label, [id]);
    }
    if (!(leave.length || arrive.length) || !groups.size) return [];
    const names = sorted(groups.keys());
    const params: Record<string, unknown> = {};
    names.forEach((name, i) => {
      params[`f${i}`] = groups.get(name);
    });
    return run(template(names, leave, arrive, wanted, { back, first }), params).map((r) => {
      const here = String(r.h);
      const rel = String(r.t);
      const there = String(r.n);
      const edge: Edge = r.out ? [here, rel, there] : [there, rel, here];
      return [here, edge, there] as Row;
    });
  };
}

/** One end of the search: each node's distance from it, its levels, and at each level the links that
 * reached the next one. */
class End {
  readonly dist: Map<string, number>;
  readonly levels: string[][];
  readonly links: Row[][] = [];
  constructor(dist: Map<string, number>, first: string[]) {
    this.dist = dist;
    this.levels = [first];
  }

  get depth(): number {
    return this.levels.length - 1;
  }

  get frontier(): string[] {
    return this.levels[this.levels.length - 1] as string[];
  }

  grow(rows: Row[], avoid: ReadonlySet<string>): string[] {
    const k = this.depth;
    const reached = new Set<string>();
    const links: Row[] = [];
    for (const [here, edge, there] of rows) {
      if (avoid.has(there)) continue;
      const d = this.dist.get(there);
      if (d === undefined) {
        this.dist.set(there, k + 1);
        reached.add(there);
      } else if (d !== k + 1) continue;
      links.push([here, edge, there]);
    }
    this.levels.push(sorted(reached));
    this.links.push(links);
    return this.frontier;
  }
}

/** The shortest path of at most ``bound`` steps from any of ``starts`` to ``target``, every step allowed
 * by ``expand``, never on a node of ``avoid``; of several, the one that sorts first. Null when none. */
export function shortest(
  expand: Expand,
  starts: Iterable<string>,
  target: string,
  bound: number,
  avoid: ReadonlySet<string> = new Set(),
): Route | null {
  if (bound < 0 || avoid.has(target)) return null;
  const first = sorted(new Set([...starts].filter((s) => !avoid.has(s))));
  if (first.includes(target)) return { nodes: [target], edges: [] };
  if (!first.length || bound === 0) return null;
  const a = new End(new Map(first.map((s) => [s, 0])), first);
  const b = new End(new Map([[target, 0]]), [target]);
  while (a.frontier.length && b.frontier.length && a.depth + b.depth < bound) {
    const growA = a.frontier.length <= b.frontier.length;
    const [end, other] = growA ? [a, b] : [b, a];
    const rows = expand(end.frontier, { back: !growA, first: end.depth === 0 });
    if (end.grow(rows, avoid).some((n) => other.dist.has(n))) return route(a, b);
  }
  return null;
}

function least<T>(items: T[], key: (item: T) => PyValue): T {
  let best = items[0] as T;
  let bestKey = key(best);
  for (const item of items.slice(1)) {
    const k = key(item);
    if (cmp(k, bestKey) < 0) {
      best = item;
      bestKey = k;
    }
  }
  return best;
}

/** The path that sorts first once the ends have met: every node at distance ka from the start and kb
 * from the target is on a shortest path, and only those. */
function route(a: End, b: End): Route {
  const ka = a.depth;
  const kb = b.depth;
  const on: Set<string>[] = Array.from({ length: ka + 1 }, () => new Set<string>());
  on[ka] = new Set((a.levels[ka] as string[]).filter((n) => b.dist.get(n) === kb));
  for (let i = ka - 1; i >= 0; i--) {
    const next = on[i + 1] as Set<string>;
    on[i] = new Set((a.links[i] as Row[]).filter(([, , there]) => next.has(there)).map(([here]) => here));
  }
  let here = sorted(on[0] as Set<string>)[0] as string;
  const nodes = [here];
  const edges: Edge[] = [];
  for (let i = 0; i < ka; i++) {
    const next = on[i + 1] as Set<string>;
    const from = here;
    const options = (a.links[i] as Row[]).filter(([h, , there]) => h === from && next.has(there));
    const [, edge, there] = least(options, ([, e, t]) => [t, e]);
    here = there;
    nodes.push(here);
    edges.push(edge);
  }
  for (let j = kb - 1; j >= 0; j--) {
    const from = here;
    const options = (b.links[j] as Row[]).filter(([, , there]) => there === from);
    const [h, edge] = least(options, ([h2, e]) => [h2, e]);
    here = h;
    nodes.push(here);
    edges.push(edge);
  }
  return { nodes, edges };
}
