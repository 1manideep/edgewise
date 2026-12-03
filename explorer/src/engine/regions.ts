// Regions: the nodes a grant reaches, stored in Relate as an EwRegion node with a SEES link to every
// member. A port of compute, write and open_region in src/edgewise/region.py, over the same Cypher.
//
// The Python engine writes a scope's region into the store when a grant is issued. The page has no
// grants to issue, so the walker writes its scope's region when it opens, if the in-memory store does
// not hold it yet, and every walker of the same rule shares it, as grants of one rule do in Python.

import { sorted } from "./py.ts";
import { REGION_LABEL } from "./query.ts";
import type { Db } from "./relate.ts";
import { IDENT, type Schema } from "./schema.ts";
import type { CompiledScope } from "./scope.ts";
import { sha256Hex } from "./sha256.ts";

export const WRITE_BATCH = 5000;

export class RegionError extends Error {
  override name = "RegionError";
}

/** What the EwRegion node holds (no timestamps: the same rule on the same data writes the same node). */
export interface Region {
  id: string;
  scope: string;
  rule: string;
  rule_digest: string;
  start: string[] | null;
  depth: number | null;
  members: number;
  members_digest: string;
}

/** SHA-256 of the sorted member ids, one per line: stored on the region node and checked at open. */
export function membersDigest(ids: Iterable<string>): string {
  return sha256Hex(sorted([...ids]).join("\n"));
}

function ident(name: string): string {
  if (!IDENT.test(name)) throw new RegionError(`'${name}' is not a valid name`);
  return name;
}

function byLabel(schema: Schema, ids: Iterable<string>): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const nodeId of ids) {
    const label = schema.labelOf(nodeId);
    if (label === null) throw new RegionError(`'${nodeId}' is not a node id of this store's schema.`);
    groups.set(ident(label), [...(groups.get(label) ?? []), nodeId]);
  }
  return sorted([...groups.keys()]).map((label) => [label, sorted(groups.get(label) as string[])]);
}

function checkPresent(db: Db, schema: Schema, ids: readonly string[], what: string): void {
  const present = new Set<string>();
  for (const [label, group] of byLabel(schema, ids)) {
    for (const r of db.run(`MATCH (n:${label}) WHERE n._id IN $ids RETURN n._id AS id`, { ids: group })) present.add(String(r.id));
  }
  const missing = ids.filter((s) => !present.has(s));
  if (missing.length) throw new RegionError(`The ${what} ${missing[0]} is not in this store.`);
}

interface StepParams {
  out_types: string[];
  in_types: string[];
  labels: string[];
}

/** Breadth first from ``starts``: node id to its fewest steps, through steps that ``params`` allow and
 * onto nodes that ``admit(id)`` accepts, in at most ``depth`` steps (region._reach). */
function reach(
  db: Db,
  schema: Schema,
  starts: readonly string[],
  params: StepParams,
  depth: number,
  admit: (nodeId: string) => boolean,
): Map<string, number | null> {
  const depthOf = new Map<string, number | null>(starts.map((s) => [s, 0]));
  let frontier = [...starts];
  for (let level = 1; level <= depth; level++) {
    const reached = new Set<string>();
    for (const [label, ids] of byLabel(schema, frontier)) {
      const rows = db.run(
        `UNWIND $frontier AS fid MATCH (x:${label} {_id: fid})-[r]-(y) ` +
          "WHERE ((startNode(r) = x AND type(r) IN $out_types) " +
          "OR (endNode(r) = x AND type(r) IN $in_types)) " +
          "AND any(l IN labels(y) WHERE l IN $labels) " +
          "RETURN DISTINCT y._id AS id",
        { frontier: ids, ...params },
      );
      for (const row of rows) {
        const nodeId = String(row.id);
        if (!depthOf.has(nodeId) && admit(nodeId)) reached.add(nodeId);
      }
    }
    if (!reached.size) break;
    for (const nodeId of reached) depthOf.set(nodeId, level);
    frontier = sorted(reached);
  }
  return depthOf;
}

/** Every node the scope's exclude reaches (none without one). An excluded start node that is not in
 * the store fails, as a missing start does: a typo must never quietly exclude nothing. */
export function excluded(db: Db, schema: Schema, scope: CompiledScope): ReadonlySet<string> {
  const ex = scope.exclude;
  if (ex === null) return new Set();
  checkPresent(db, schema, ex.start, "excluded start node");
  const params = { out_types: ex.types("out"), in_types: ex.types("in"), labels: sorted(schema.labels.keys()) };
  return new Set(reach(db, schema, ex.start, params, ex.depth, () => true).keys());
}

/** Member id to depth (the fewest allowed steps from a start node; null without a start). Breadth
 * first, one statement per depth level and label of the frontier, so every lookup uses the label's
 * _id index. With an exclude, its nodes are found first and the search never steps onto one. */
export function compute(db: Db, schema: Schema, scope: CompiledScope): Map<string, number | null> {
  if (scope.start === null) {
    const found = new Map<string, number | null>();
    for (const label of sorted(scope.labels)) {
      for (const row of db.run(`MATCH (n:${ident(label)}) RETURN n._id AS id`)) found.set(String(row.id), null);
    }
    return found;
  }
  checkPresent(db, schema, scope.start, "start node");
  const avoid = excluded(db, schema, scope);
  const inside = scope.start.filter((s) => avoid.has(s));
  if (inside.length) throw new RegionError(`The start node ${inside[0]} is inside what the rule excludes.`);
  const params = { out_types: scope.types("out"), in_types: scope.types("in"), labels: sorted(scope.labels) };
  return reach(db, schema, scope.start, params, scope.depth ?? 0, (n) => {
    const label = schema.labelOf(n);
    return !avoid.has(n) && label !== null && scope.labels.has(label);
  });
}

/** Write (or rewrite) the region for ``scope``. The in-memory store has one writer, the page itself. */
export function write(db: Db, schema: Schema, scope: CompiledScope, members: Map<string, number | null>): Region {
  const region: Region = {
    id: scope.regionId,
    scope: scope.id,
    rule: scope.rule,
    rule_digest: scope.ruleDigest,
    start: scope.start === null ? null : [...scope.start],
    depth: scope.depth,
    members: members.size,
    members_digest: membersDigest(members.keys()),
  };
  db.run(`CREATE CONSTRAINT ${REGION_LABEL}_id IF NOT EXISTS FOR (g:${REGION_LABEL}) REQUIRE g.id IS UNIQUE`);
  db.run(`MATCH (g:${REGION_LABEL} {id: $id}) DETACH DELETE g`, { id: region.id });
  db.run(`CREATE (g:${REGION_LABEL}) SET g = $props`, { props: region });
  for (const [label, ids] of byLabel(schema, members.keys())) {
    for (let i = 0; i < ids.length; i += WRITE_BATCH) {
      const rows = ids.slice(i, i + WRITE_BATCH).map((n) => ({ id: n, depth: members.get(n) ?? null }));
      const made = db.run(
        `MATCH (g:${REGION_LABEL} {id: $rid}) UNWIND $rows AS row ` +
          `MATCH (n:${label} {_id: row.id}) CREATE (g)-[s:SEES]->(n) SET s.depth = row.depth ` +
          "RETURN count(*) AS made",
        { rid: region.id, rows },
      );
      if (Number(made[0]?.made) !== rows.length) throw new RegionError(`A ${label} member left the store while its region was written.`);
    }
  }
  for (const [label, ids] of byLabel(schema, region.start ?? [])) {
    db.run(
      `MATCH (g:${REGION_LABEL} {id: $rid}) UNWIND $ids AS sid ` +
        `MATCH (n:${label} {_id: sid}) CREATE (g)-[:STARTS_AT]->(n)`,
      { rid: region.id, ids },
    );
  }
  return region;
}

export function load(db: Db, regionId: string): Region | null {
  const rows = db.run(`MATCH (g:${REGION_LABEL} {id: $id}) RETURN g {.*} AS g`, { id: regionId });
  if (!rows.length) return null;
  const g = rows[0]?.g as Record<string, unknown>;
  return {
    id: String(g.id),
    scope: String(g.scope),
    rule: String(g.rule),
    rule_digest: String(g.rule_digest),
    start: Array.isArray(g.start) ? g.start.map(String) : null,
    depth: typeof g.depth === "number" ? g.depth : null,
    members: Number(g.members),
    members_digest: String(g.members_digest),
  };
}

/** Member id to depth, as stored. */
export function members(db: Db, regionId: string): Map<string, number | null> {
  const rows = db.run(`MATCH (:${REGION_LABEL} {id: $id})-[s:SEES]->(n) RETURN n._id AS id, s.depth AS depth`, { id: regionId });
  return new Map(rows.map((r) => [String(r.id), r.depth === null || r.depth === undefined ? null : Number(r.depth)]));
}

/** The region for ``scope``, written first if the store does not hold it (region.ensure). */
export function ensure(db: Db, schema: Schema, scope: CompiledScope): [Region, boolean] {
  const found = load(db, scope.regionId);
  if (found !== null && found.rule_digest === scope.ruleDigest) return [found, false];
  return [write(db, schema, scope, compute(db, schema, scope)), true];
}

/** The stored region for ``scope`` and its member ids, checked: the rule digest must match the
 * scope's, and the members must match the count and digest on the region node (open_region). */
export function openRegion(db: Db, scope: CompiledScope): [Region, ReadonlySet<string>] {
  const region = load(db, scope.regionId);
  if (region === null || region.rule_digest !== scope.ruleDigest) {
    throw new RegionError(`This store has no region for the scope '${scope.id}' yet.`);
  }
  const ids = new Set(members(db, region.id).keys());
  if (ids.size !== region.members || membersDigest(ids) !== region.members_digest) {
    throw new RegionError(`The region ${region.id} does not match its digest: its links were changed.`);
  }
  return [region, ids];
}
