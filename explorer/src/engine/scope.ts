// Scopes: what an agent may see. A port of src/edgewise/scope.py, kept line for line so the region a
// grant gives is the same in the page as in the Python engine (explorer/tests/parity.test.ts checks).

import { canonicalJson, sorted } from "./py.ts";
import type { Schema } from "./schema.ts";
import { sha256Hex } from "./sha256.ts";

export type Direction = "out" | "in";
export type Allowed = "out" | "in" | "both";

export interface Limits {
  max_hops_per_session: number;
  max_items_per_session: number;
  max_chars_per_session: number;
  max_items_per_call: number;
}

/** What a region never enters: every node this rule reaches from its own start nodes, through its link
 * types in their directions, through any label, in at most ``depth`` steps (ExcludeSpec). */
export interface ExcludeSpec {
  start: string[];
  depth: number;
  relationships: Record<string, Allowed>;
}

/** Where a region starts, how far it reaches, and what it never enters. Depth 0 is the start nodes
 * alone. */
export interface RegionSpec {
  start: string[];
  depth: number;
  exclude?: ExcludeSpec | null;
}

/** A scope as Scope.model_dump(mode="json") writes it: already validated by pydantic. */
export interface ScopeJson {
  id: string;
  description: string;
  labels: string[];
  relationships: Record<string, Allowed>;
  properties: Record<string, string[]>;
  limits: Limits;
  region?: RegionSpec | null;
}

/** ``{BLOCKS: "both"}`` as sorted [type, direction] pairs. */
function pairs(relationships: Record<string, Allowed>): [string, Direction][] {
  const out: [string, Direction][] = [];
  for (const [rel, allowed] of Object.entries(relationships)) {
    for (const d of ["out", "in"] as const) if (allowed === d || allowed === "both") out.push([rel, d]);
  }
  return sorted(out);
}

/** The region rule as canonical JSON: start nodes, depth, labels, (type, direction) pairs, and the
 * exclude rule when there is one (left out otherwise, so a rule without one keeps its digest)
 * (Scope.rule). Properties and limits change what an agent sees of a node, never which nodes exist
 * for it, so they are left out. */
export function scopeRule(scope: ScopeJson): string {
  const region = scope.region ?? null;
  const body: Record<string, unknown> = {
    start: region ? sorted(region.start) : null,
    depth: region ? region.depth : null,
    labels: sorted(scope.labels),
    relationships: pairs(scope.relationships),
  };
  const ex = region?.exclude ?? null;
  if (ex !== null) body.exclude = { start: sorted(ex.start), depth: ex.depth, relationships: pairs(ex.relationships) };
  return canonicalJson(body);
}

export class ScopeError extends Error {
  override name = "ScopeError";
}

/** A compiled exclude rule: its start nodes, its depth, and the (type, direction) pairs it follows. */
export class Exclusion {
  readonly start: readonly string[];
  readonly depth: number;
  /** Followed (type, direction) pairs, as "TYPE>out" strings. */
  readonly edges: ReadonlySet<string>;

  constructor(start: string[], depth: number, edges: Set<string>) {
    this.start = start;
    this.depth = depth;
    this.edges = edges;
  }

  types(direction: Direction): string[] {
    return sorted([...this.edges].filter((e) => e.endsWith(`>${direction}`)).map((e) => e.split(">")[0] as string));
  }
}

export class CompiledScope {
  readonly id: string;
  readonly description: string;
  readonly schema: Schema;
  readonly labels: ReadonlySet<string>;
  /** Allowed (type, direction) pairs, as "TYPE>out" strings. */
  readonly edges: ReadonlySet<string>;
  readonly props: ReadonlyMap<string, readonly string[]>;
  readonly limits: Limits;
  /** The region's start nodes, sorted, or null for a start-less region (every node of the labels). */
  readonly start: readonly string[] | null;
  readonly depth: number | null;
  readonly rule: string;
  readonly ruleDigest: string;
  /** ``<scope id>@<first 12 hex digits of the rule digest>``: every grant of the rule shares it. */
  readonly regionId: string;
  /** What the region never enters, or null. */
  readonly exclude: Exclusion | null;

  constructor(
    id: string,
    description: string,
    schema: Schema,
    labels: Set<string>,
    edges: Set<string>,
    props: Map<string, string[]>,
    limits: Limits,
    region: { start: string[] | null; depth: number | null; rule: string; exclude?: Exclusion | null } = {
      start: null,
      depth: null,
      rule: "",
    },
  ) {
    this.id = id;
    this.description = description;
    this.schema = schema;
    this.labels = labels;
    this.edges = edges;
    this.props = props;
    this.limits = limits;
    this.start = region.start;
    this.depth = region.depth;
    this.rule = region.rule;
    this.ruleDigest = sha256Hex(region.rule);
    this.regionId = `${id}@${this.ruleDigest.slice(0, 12)}`;
    this.exclude = region.exclude ?? null;
  }

  visibleProps(label: string): readonly string[] {
    return this.props.get(label) ?? [];
  }

  searchProps(label: string): string[] {
    const visible = new Set(this.visibleProps(label));
    return this.schema.label(label).search.filter((p) => visible.has(p));
  }

  titleProps(label: string): string[] {
    const visible = new Set(this.visibleProps(label));
    return this.schema.label(label).title.filter((p) => visible.has(p));
  }

  /** Which vector indexes this scope may rank ``label`` by (null: the index over every embed property). */
  vectorSources(label: string): (string | null)[] {
    const embed = this.schema.label(label).embed;
    const visible = new Set(this.visibleProps(label));
    const allowed = embed.filter((p) => visible.has(p));
    if (allowed.length === 0) return [];
    if (allowed.length === embed.length) return [null];
    return allowed;
  }

  types(direction: Direction): string[] {
    const out: string[] = [];
    for (const e of this.edges) {
      const [t, d] = e.split(">") as [string, Direction];
      if (d === direction) out.push(t);
    }
    return sorted(out);
  }

  get allTypes(): Set<string> {
    return new Set([...this.edges].map((e) => e.split(">")[0] as string));
  }

  hasEdge(rel: string, direction: Direction): boolean {
    return this.edges.has(`${rel}>${direction}`);
  }

  /** May an agent standing on a ``here`` node follow ``rel`` in ``direction`` to a ``there`` node? */
  edgeOk(rel: string, direction: Direction, here: string, there: string): boolean {
    if (!this.hasEdge(rel, direction) || !this.labels.has(here) || !this.labels.has(there)) return false;
    const spec = this.schema.relationships.get(rel);
    if (spec === undefined) return false;
    if (direction === "out") return spec.from.includes(here) && spec.to.includes(there);
    return spec.to.includes(here) && spec.from.includes(there);
  }

  summary(): string {
    const labels = join(sorted(this.labels));
    const n = this.allTypes.size;
    const lim = this.limits;
    return (
      `You can see ${labels}, follow ${n} relationship type${n !== 1 ? "s" : ""}, and use up to ` +
      `${lim.max_hops_per_session} hops, ${lim.max_items_per_session} items and ` +
      `${lim.max_chars_per_session} characters for this question.`
    );
  }
}

/** Python's repr() of a str, for error messages: 'name' (or "name" when it holds a single quote). */
export function pyRepr(s: string): string {
  const quote = s.includes("'") && !s.includes('"') ? '"' : "'";
  let body = "";
  for (const ch of s) {
    const code = ch.codePointAt(0) as number;
    if (ch === "\\") body += "\\\\";
    else if (ch === quote) body += `\\${quote}`;
    else if (ch === "\n") body += "\\n";
    else if (ch === "\r") body += "\\r";
    else if (ch === "\t") body += "\\t";
    else if (code < 0x20 || code === 0x7f) body += `\\x${code.toString(16).padStart(2, "0")}`;
    else body += ch;
  }
  return quote + body + quote;
}

export function compileScope(scope: ScopeJson, schema: Schema): CompiledScope {
  const labels = [...scope.labels];
  if (labels.length === 0) throw new ScopeError(`scope ${scope.id} allows no labels`);
  if (new Set(labels).size !== labels.length) throw new ScopeError(`scope ${scope.id} lists a label twice`);
  for (const label of labels) {
    if (!schema.labels.has(label)) {
      throw new ScopeError(`scope ${scope.id} names the label ${pyRepr(label)}, which is not in the schema`);
    }
  }

  const edges = edgesOf(scope.id, scope.relationships, schema);

  const props = new Map<string, string[]>();
  for (const [label, names] of Object.entries(scope.properties)) {
    if (!schema.labels.has(label)) {
      throw new ScopeError(`scope ${scope.id} lists properties for ${pyRepr(label)}, which is not in the schema`);
    }
    if (!labels.includes(label)) {
      throw new ScopeError(`scope ${scope.id} lists properties for ${label}, which the scope does not allow`);
    }
    if (new Set(names).size !== names.length) throw new ScopeError(`scope ${scope.id} lists a ${label} property twice`);
    const spec = schema.label(label);
    for (const name of names) {
      if (!(name in spec.properties)) throw new ScopeError(`scope ${scope.id}: ${label} has no property ${pyRepr(name)}`);
    }
    if (!names.includes(spec.key)) {
      throw new ScopeError(
        `scope ${scope.id}: ${label} must show its key ${pyRepr(spec.key)}, because the key is part of ` +
          `every ${label} id`,
      );
    }
  }
  for (const label of labels) {
    const spec = schema.label(label);
    const chosen = new Set(scope.properties[label] ?? Object.keys(spec.properties));
    props.set(
      label,
      Object.keys(spec.properties).filter((p) => chosen.has(p)), // schema order
    );
  }

  let start: string[] | null = null;
  const region = scope.region ?? null;
  if (region !== null) {
    if (new Set(region.start).size !== region.start.length) throw new ScopeError(`scope ${scope.id} lists a start node twice`);
    for (const nodeId of region.start) {
      const startLabel = schema.labelOf(nodeId);
      if (startLabel === null) {
        throw new ScopeError(`scope ${scope.id}: the start ${pyRepr(nodeId)} is not a node id like Project:ORB`);
      }
      if (!labels.includes(startLabel)) {
        throw new ScopeError(`scope ${scope.id}: the start ${nodeId} is a ${startLabel}, a label the scope hides`);
      }
    }
    start = sorted(region.start);
  }
  const exclude = exclusion(scope, schema);

  return new CompiledScope(scope.id, scope.description, schema, new Set(labels), edges, props, scope.limits, {
    start,
    depth: region ? region.depth : null,
    rule: scopeRule(scope),
    exclude,
  });
}

function edgesOf(scopeId: string, relationships: Record<string, Allowed>, schema: Schema, where = ""): Set<string> {
  const edges = new Set<string>();
  for (const [rel, allowed] of Object.entries(relationships)) {
    if (!schema.relationships.has(rel)) {
      throw new ScopeError(`scope ${scopeId}${where} names the relationship ${pyRepr(rel)}, which is not in the schema`);
    }
    if (allowed === "out" || allowed === "both") edges.add(`${rel}>out`);
    if (allowed === "in" || allowed === "both") edges.add(`${rel}>in`);
  }
  return edges;
}

/** Check and compile ``[region.exclude]``. Its start nodes may have any label of the schema (a region
 * may exclude what it could never enter anyway), but none may be a start of the region. */
function exclusion(scope: ScopeJson, schema: Schema): Exclusion | null {
  const region = scope.region ?? null;
  const ex = region?.exclude ?? null;
  if (region === null || ex === null) return null;
  if (new Set(ex.start).size !== ex.start.length) throw new ScopeError(`scope ${scope.id} lists an excluded start node twice`);
  for (const nodeId of ex.start) {
    if (schema.labelOf(nodeId) === null) {
      throw new ScopeError(`scope ${scope.id}: the excluded start ${pyRepr(nodeId)} is not a node id like Project:ORB`);
    }
    if (region.start.includes(nodeId)) throw new ScopeError(`scope ${scope.id}: ${nodeId} is both a start node and excluded`);
  }
  const edges = edgesOf(scope.id, ex.relationships, schema, " (in region.exclude)");
  return new Exclusion(sorted(ex.start), ex.depth, edges);
}

function join(items: Iterable<string>): string {
  const xs = [...items];
  if (xs.length <= 1) return xs.join("");
  return `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;
}

