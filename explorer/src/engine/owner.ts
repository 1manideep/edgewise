// The owner's two questions about a grant: why is a node outside its region (why-not), and which
// regions hold a node, by which path (who-can-see). A port of region.why_not and region.who_can_see in
// src/edgewise/region.py: the same checks in the same order, the same shortest-path searches
// (shortest.ts), the same sentences byte for byte. The page's store holds no fences and no withdrawn
// notes (the bundle carries neither), so those two checks find nothing, as they do in Python on the
// same store.
//
// Each answer also carries what a page can draw and prove: the path the sentence shows, as nodes and
// links, and a Cypher statement that returns that path from the loaded store, with one more that shows
// whether the region holds the node.

import { cmpStr, pyStr, sorted } from "./py.ts";
import { REGION_LABEL, shortestLevel } from "./query.ts";
import { excluded, load, type Region } from "./regions.ts";
import type { Db } from "./relate.ts";
import { IDENT, type Schema } from "./schema.ts";
import { pyRepr, type CompiledScope, type Direction } from "./scope.ts";
import { expander, shortest, type Edge, type Route } from "./shortest.ts";

/** How far a why-not search looks, in steps (scope.MAX_DEPTH in Python). */
export const MAX_DEPTH = 12;
export const REFRESH = "The region is older than the data: run edgewise region refresh.";

export class OwnerError extends Error {
  override name = "OwnerError";
}

/** ``Project:ORB <-IN_PROJECT- Ticket:ORB-3 -BLOCKS-> Ticket:ORB-7``: each arrow reads from the node
 * before it (Route.text in Python). */
export function routeText(route: Route): string {
  const out = route.nodes.length ? [route.nodes[0] as string] : [];
  route.edges.forEach(([start, rel], i) => {
    const here = route.nodes[i] as string;
    const there = route.nodes[i + 1] as string;
    out.push(start === here ? `-${rel}->` : `<-${rel}-`, there);
  });
  return out.join(" ");
}

/** ``a``, ``a and b``, ``a, b and c`` (scope.join_words). */
export function joinWords(items: readonly string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** A Cypher string literal. */
export function cypherString(s: string): string {
  return `'${s.replaceAll("\\", "\\\\").replaceAll("'", "\\'")}'`;
}

function ident(name: string): string {
  if (!IDENT.test(name)) throw new OwnerError(`'${name}' is not a valid name`);
  return name;
}

/** A statement that returns ``route`` from the store, node by node and link by link, as one row:
 * ``nodes`` (the ids in order) and ``links`` (the types in order). Every node is named by label and id,
 * and every link by type and direction, so the row comes back only if that very path is there. */
export function routeCypher(schema: Schema, route: Route): string {
  const parts: string[] = [];
  route.nodes.forEach((id, i) => {
    const label = schema.labelOf(id);
    if (label === null) throw new OwnerError(`'${id}' is not a node id of this store's schema.`);
    if (i > 0) {
      const [start, rel] = route.edges[i - 1] as Edge;
      const forward = start === route.nodes[i - 1];
      parts.push(forward ? `-[:${ident(rel)}]->` : `<-[:${ident(rel)}]-`);
    }
    parts.push(`(:${ident(label)} {_id: ${cypherString(id)}})`);
  });
  return `MATCH p = ${parts.join("")}\nRETURN [n IN nodes(p) | n._id] AS nodes, [r IN relationships(p) | type(r)] AS links`;
}

/** A statement that returns whether region ``regionId`` holds ``nodeId``, and at what depth. */
export function membershipCypher(schema: Schema, regionId: string, nodeId: string): string {
  const label = schema.labelOf(nodeId);
  if (label === null) throw new OwnerError(`'${nodeId}' is not a node id of this store's schema.`);
  return (
    `MATCH (g:${REGION_LABEL} {id: ${cypherString(regionId)}})\n` +
    `OPTIONAL MATCH (g)-[s:SEES]->(n:${ident(label)} {_id: ${cypherString(nodeId)}})\n` +
    "RETURN g.id AS region, s IS NOT NULL AS holds, s.depth AS depth"
  );
}

/** The shortest path of at most ``bound`` steps from any start node to ``target`` (region._shortest):
 * each step follows a type of ``out`` leaving the node it stands on or a type of ``into`` arriving at
 * it, lands on a label of ``labels`` (any when null), and never on a node of ``avoid``. */
export function shortestRoute(
  db: Db,
  schema: Schema,
  starts: Iterable<string>,
  target: string,
  out: Iterable<string>,
  into: Iterable<string>,
  options: { labels?: Iterable<string> | null; avoid?: ReadonlySet<string>; bound?: number } = {},
): Route | null {
  const expand = expander(
    (cypher, params) => db.run(cypher, params),
    (id) => schema.labelOf(id),
    out,
    into,
    options.labels ?? null,
    (frontier, outTypes, inTypes, labels, { back, first }) =>
      shortestLevel(frontier, outTypes, inTypes, labels, { back, region: false, first }),
  );
  return shortest(expand, starts, target, options.bound ?? MAX_DEPTH, options.avoid ?? new Set());
}

/** Which check decided a why-not answer, in the order the checks run. */
export type WhyNotKind =
  /** There is no such node. */
  | "missing"
  /** The rule does not allow its label. */
  | "label"
  /** It is a start node of the rule's exclude. */
  | "exclude-start"
  /** The rule's exclude reaches it (``path`` is the exclude's path, when there is one). */
  | "excluded"
  /** A rule without start nodes: every node of an allowed label is in the region. */
  | "every-node"
  /** A rule without start nodes whose stored region lacks the node. */
  | "every-node-missing"
  /** It is a start node of the rule. */
  | "start"
  /** The rule allows no link types. */
  | "no-types"
  /** Every path within MAX_DEPTH passes through a node the exclude reaches (``via``). */
  | "through-excluded"
  /** No start node links to it at all within MAX_DEPTH. */
  | "unlinked"
  /** Only link types the rule does not allow reach it (``needs``). */
  | "needs-types"
  /** Every path follows a link the wrong way (``via`` is that link, as ``TYPE (in)``). */
  | "wrong-way"
  /** Every path passes through a label the rule does not allow (``needs``). */
  | "hidden-label"
  /** It is further than the rule's depth. */
  | "too-deep"
  /** It is in the region, at ``depth``. */
  | "in-region"
  /** The rule reaches it, but the stored region lacks it. */
  | "not-stored";

export interface WhyNot {
  node: string;
  /** The scope's id, and the id of the region its rule gives. */
  scope: string;
  region: string;
  kind: WhyNotKind;
  /** Whether the region holds the node: only "every-node", "start" and "in-region" say it does. */
  in_region: boolean;
  /** The sentence, exactly as Python's region.why_not writes it. */
  text: string;
  /** The path the sentence shows, or null when it shows none. */
  path: Route | null;
  /** ``routeText(path)``. */
  path_text: string | null;
  /** A statement that returns ``path`` from the loaded store (routeCypher), or null without a path. */
  cypher: string | null;
  /** A statement that shows whether the stored region holds the node (membershipCypher). */
  membership: string;
  /** "through-excluded": the excluded node; "wrong-way": the link, as ``TYPE (in)``. */
  via: string | null;
  /** "needs-types": the link types the path needs; "hidden-label": the labels it passes through. */
  needs: string[];
  /** The member's depth for "in-region" (null for a rule without start nodes). */
  depth: number | null;
}

type Rule = [readonly string[], readonly string[], ReadonlySet<string> | null, ReadonlySet<string>];

/** The shortest path to one node under a chain of rules, strictest first (region._Rules). */
class Rules {
  private readonly found = new Map<number, Route | null>();
  private readonly db: Db;
  private readonly schema: Schema;
  private readonly starts: readonly string[];
  private readonly target: string;
  private readonly rules: readonly Rule[];

  constructor(db: Db, schema: Schema, starts: readonly string[], target: string, rules: readonly Rule[]) {
    this.db = db;
    this.schema = schema;
    this.starts = starts;
    this.target = target;
    this.rules = rules;
  }

  path(k: number): Route | null {
    if (!this.found.has(k)) {
      let looser: number | null = null;
      for (let j = k + 1; j < this.rules.length; j++) {
        if (this.found.has(j)) {
          looser = j;
          break;
        }
      }
      const route = looser !== null ? (this.found.get(looser) ?? null) : null;
      if (looser !== null && (route === null || this.keeps(route, k))) this.found.set(k, route);
      else {
        const [out, into, labels, avoid] = this.rules[k] as Rule;
        this.found.set(k, shortestRoute(this.db, this.schema, this.starts, this.target, out, into, { labels, avoid }));
      }
    }
    return this.found.get(k) ?? null;
  }

  loosestFirst(): void {
    for (let k = this.rules.length - 1; k >= 0; k--) this.path(k);
  }

  private keeps(route: Route, k: number): boolean {
    const [out, into, labels, avoid] = this.rules[k] as Rule;
    if (route.nodes.some((n) => avoid.has(n))) return false;
    for (let i = 0; i < route.edges.length; i++) {
      const here = route.nodes[i] as string;
      const there = route.nodes[i + 1] as string;
      const [start, rel] = route.edges[i] as Edge;
      if (!(start === here ? out : into).includes(rel)) return false;
      if (labels !== null && !labels.has(this.schema.labelOf(there) ?? "")) return false;
    }
    return true;
  }
}

/** ``[depth]`` when the stored region holds ``nodeId``, else null: one member, not all of them. */
function storedDepth(db: Db, scope: CompiledScope, label: string, nodeId: string): [number | null] | null {
  const rows = db.run(
    `MATCH (n:${ident(label)} {_id: $node}) MATCH (:${REGION_LABEL} {id: $id})-[s:SEES]->(n) RETURN s.depth AS depth`,
    { node: nodeId, id: scope.regionId },
  );
  if (!rows.length) return null;
  const depth = rows[0]?.depth;
  return [depth === null || depth === undefined ? null : Number(depth)];
}

/** The first link of ``path`` walked in a direction the rule does not allow, as ``TYPE (in)``. */
function wrongWay(path: Route, scope: CompiledScope): string {
  for (let i = 0; i < path.edges.length; i++) {
    const [start, rel] = path.edges[i] as Edge;
    const direction: Direction = start === path.nodes[i] ? "out" : "in";
    if (!scope.hasEdge(rel, direction)) return `${rel} (${direction})`;
  }
  throw new OwnerError("a path with no link walked the wrong way is a directed path");
}

/** The first rule of ``scope`` that keeps ``nodeId`` out of its region, with the path it shows and the
 * Cypher that proves the path (region.why_not). Reads the region the store holds for the rule: open a
 * Walker for the scope first (it writes the region), as Python reads the region a grant wrote. */
export function whyNot(db: Db, schema: Schema, scope: CompiledScope, nodeId: string): WhyNot {
  let kind: WhyNotKind = "missing";
  let path: Route | null = null;
  let via: string | null = null;
  let needs: string[] = [];
  let depth: number | null = null;
  const answer = (text: string): WhyNot => ({
    node: nodeId,
    scope: scope.id,
    region: scope.regionId,
    kind,
    in_region: kind === "every-node" || kind === "start" || kind === "in-region",
    text,
    path,
    path_text: path === null ? null : routeText(path),
    cypher: path === null ? null : routeCypher(schema, path),
    membership: schema.labelOf(nodeId) === null ? "" : membershipCypher(schema, scope.regionId, nodeId),
    via,
    needs,
    depth,
  });

  const label = schema.labelOf(nodeId);
  const exists = label !== null && db.run(`MATCH (n:${ident(label)} {_id: $id}) RETURN n._id AS id`, { id: nodeId }).length > 0;
  if (label === null || !exists) return answer(`There is no node ${nodeId} in this store.`);
  if (!scope.labels.has(label)) {
    kind = "label";
    return answer(`The rule does not allow the label ${label}.`);
  }
  // No fence and no withdrawn note on the page's store: nothing is kept from every reader.
  const walls: ReadonlySet<string> = new Set();
  const keptOut = excluded(db, schema, scope);
  if (scope.exclude !== null && keptOut.has(nodeId)) {
    const never = "and a region never enters what its exclude reaches.";
    if (scope.exclude.start.includes(nodeId)) {
      kind = "exclude-start";
      return answer(`The rule excludes ${nodeId}: it is a start node of the exclude, ${never}`);
    }
    const ex = scope.exclude;
    kind = "excluded";
    path = shortestRoute(db, schema, ex.start, nodeId, ex.types("out"), ex.types("in"), { avoid: walls, bound: ex.depth });
    if (path === null) return answer(`The rule excludes ${nodeId}: its exclude reaches it, ${never}`);
    return answer(`The rule excludes ${nodeId}: its exclude reaches it (${routeText(path)}), ${never}`);
  }
  if (scope.start === null) {
    if (storedDepth(db, scope, label, nodeId) !== null) {
      kind = "every-node";
      return answer(`${nodeId} is in the region: the rule reaches every ${label}.`);
    }
    kind = "every-node-missing";
    return answer(`${nodeId} is allowed by the rule but missing from the stored region. ${REFRESH}`);
  }
  if (scope.start.includes(nodeId)) {
    kind = "start";
    depth = 0;
    return answer(`${nodeId} is a start node of the rule, so it is in the region at depth 0.`);
  }
  const types = sorted([...scope.allTypes]);
  if (!types.length) {
    kind = "no-types";
    return answer("The rule allows no link types, so only its start nodes are in the region.");
  }
  const out = scope.types("out");
  const into = scope.types("in");
  const union = new Set([...keptOut, ...walls]);
  const rules = new Rules(db, schema, scope.start, nodeId, [
    [out, into, scope.labels, union], // every rule
    [out, into, scope.labels, walls], // through what the exclude reaches
    [out, into, null, walls], // through any label
    [types, types, null, walls], // either way along an allowed type
  ]);
  const stored = storedDepth(db, scope, label, nodeId);
  if (stored === null) rules.loosestFirst();
  const allowed = rules.path(0);
  const around = allowed === null ? rules.path(1) : null;
  if (allowed === null && around !== null) {
    kind = "through-excluded";
    path = around;
    via = around.nodes.find((n) => keptOut.has(n)) as string;
    return answer(
      `Every path within ${MAX_DEPTH} steps passes through a node the rule excludes (${via}). ` +
        `The shortest: ${routeText(around)}.`,
    );
  }
  if (allowed === null) {
    const anyWay = rules.path(3);
    if (anyWay === null) {
      const everything = sorted([...schema.relationships.keys()]);
      const anything = shortestRoute(db, schema, scope.start, nodeId, everything, everything, { avoid: walls });
      if (anything === null) {
        kind = "unlinked";
        return answer(`No start node is linked to ${nodeId} within ${MAX_DEPTH} steps, by any link.`);
      }
      kind = "needs-types";
      path = anything;
      needs = sorted([...new Set(anything.edges.map(([, rel]) => rel))].filter((rel) => !scope.allTypes.has(rel)));
      return answer(
        `No start node reaches ${nodeId} through the link types the rule allows, even ignoring ` +
          `their directions. The shortest path through any link needs ${joinWords(needs)}, which ` +
          `the rule does not allow: ${routeText(anything)}.`,
      );
    }
    const directed = rules.path(2);
    if (directed === null) {
      kind = "wrong-way";
      path = anyWay;
      via = wrongWay(anyWay, scope);
      return answer(
        `Every path within ${MAX_DEPTH} steps follows a link in a direction the rule does not ` +
          `allow. The shortest: ${routeText(anyWay)}; ${via} goes the wrong way.`,
      );
    }
    kind = "hidden-label";
    path = directed;
    const seen = new Set<string>();
    for (const n of directed.nodes) {
      const lab = schema.labelOf(n);
      if (lab) seen.add(lab);
    }
    needs = [...seen].filter((lab) => !scope.labels.has(lab)).sort(cmpStr);
    return answer(
      `Every path within ${MAX_DEPTH} steps passes through a label the rule does not allow ` +
        `(${needs.join(", ")}). The shortest: ${routeText(directed)}.`,
    );
  }
  path = allowed;
  const limit = scope.depth as number; // a scope with start nodes always has a depth
  if (allowed.edges.length > limit) {
    kind = "too-deep";
    return answer(`${nodeId} is ${allowed.edges.length} steps away and the depth is ${limit}: ${routeText(allowed)}.`);
  }
  if (stored !== null) {
    kind = "in-region";
    depth = stored[0];
    return answer(`${nodeId} is in the region at depth ${pyStr(stored[0])}: ${routeText(allowed)}.`);
  }
  kind = "not-stored";
  return answer(`${nodeId} is within the rule (${routeText(allowed)}) but missing from the stored region. ${REFRESH}`);
}

/** One stored region that holds a node, with the path from one of its start nodes (region.Sighting). */
export interface Sighting {
  region: Region;
  /** The member's depth in the region (null for a rule without start nodes). */
  depth: number | null;
  /** The rule's own shortest path from a start node, or null without start nodes or without the
   * region's scope among those given. */
  path: Route | null;
  path_text: string | null;
  cypher: string | null;
}

/** Every stored region with a SEES link to ``nodeId``, by region id, each with the path from a start
 * node (region.who_can_see). ``scopes`` maps region ids to their compiled scopes, for the path; a
 * region whose scope is not given is still listed, without a path. Only regions the store holds are
 * listed: on the page, those of the walkers opened so far. */
export function whoCanSee(db: Db, schema: Schema, nodeId: string, scopes: ReadonlyMap<string, CompiledScope>): Sighting[] {
  const label = schema.labelOf(nodeId);
  if (label === null) throw new OwnerError(`${pyRepr(nodeId)} is not a node id of this store's schema.`);
  const rows = db.run(
    `MATCH (g:${REGION_LABEL})-[s:SEES]->(n:${ident(label)} {_id: $id}) RETURN g.id AS id, s.depth AS depth ORDER BY g.id`,
    { id: nodeId },
  );
  const out: Sighting[] = [];
  for (const row of rows) {
    const region = load(db, String(row.id)) as Region;
    const depth = row.depth === null || row.depth === undefined ? null : Number(row.depth);
    const scope = scopes.get(region.id);
    let path: Route | null = null;
    if (scope !== undefined && region.start !== null && depth !== null) {
      path = shortestRoute(db, schema, region.start, nodeId, scope.types("out"), scope.types("in"), {
        labels: scope.labels,
        avoid: excluded(db, schema, scope),
        bound: depth,
      });
    }
    out.push({
      region,
      depth,
      path,
      path_text: path === null ? null : routeText(path),
      cypher: path === null ? null : routeCypher(schema, path),
    });
  }
  return out;
}
