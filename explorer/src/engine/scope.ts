// Scopes: what an agent may see. A port of src/edgewise/scope.py, kept line for line so the region a
// grant gives is the same in the page as in the Python engine (explorer/tests/parity.test.ts checks).

import { sorted } from "./py.ts";
import type { Schema } from "./schema.ts";

export type Direction = "out" | "in";
export type Allowed = "out" | "in" | "both";

export interface Limits {
  max_hops_per_session: number;
  max_items_per_session: number;
  max_chars_per_session: number;
  max_items_per_call: number;
}

/** A scope as Scope.model_dump(mode="json") writes it: already validated by pydantic. */
export interface ScopeJson {
  id: string;
  description: string;
  labels: string[];
  relationships: Record<string, Allowed>;
  properties: Record<string, string[]>;
  limits: Limits;
}

export class ScopeError extends Error {
  override name = "ScopeError";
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

  constructor(
    id: string,
    description: string,
    schema: Schema,
    labels: Set<string>,
    edges: Set<string>,
    props: Map<string, string[]>,
    limits: Limits,
  ) {
    this.id = id;
    this.description = description;
    this.schema = schema;
    this.labels = labels;
    this.edges = edges;
    this.props = props;
    this.limits = limits;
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

  const edges = new Set<string>();
  for (const [rel, allowed] of Object.entries(scope.relationships)) {
    if (!schema.relationships.has(rel)) {
      throw new ScopeError(`scope ${scope.id} names the relationship ${pyRepr(rel)}, which is not in the schema`);
    }
    if (allowed === "out" || allowed === "both") edges.add(`${rel}>out`);
    if (allowed === "in" || allowed === "both") edges.add(`${rel}>in`);
  }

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

  return new CompiledScope(scope.id, scope.description, schema, new Set(labels), edges, props, scope.limits);
}

function join(items: Iterable<string>): string {
  const xs = [...items];
  if (xs.length <= 1) return xs.join("");
  return `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;
}

