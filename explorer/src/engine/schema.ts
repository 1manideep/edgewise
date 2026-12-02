// The schema as the bundle carries it (Schema.model_dump(by_alias=True)), with the helpers of schema.py.

export type PropType = "string" | "text" | "datetime" | "int" | "float" | "bool";

export interface LabelSpec {
  key: string;
  properties: Record<string, PropType>;
  embed: string[];
  search: string[];
  title: string[];
}

export interface RelSpec {
  from: string[];
  to: string[];
}

export interface SchemaJson {
  store: { name: string; embedding_model: string; embedding_dimensions: number; analyzer: string };
  labels: Record<string, LabelSpec>;
  relationships: Record<string, RelSpec>;
}

export const IDENT = /^[A-Za-z][A-Za-z0-9_]{0,62}$/;
export const META_LABEL = "EdgewiseMeta";

export class SchemaError extends Error {
  override name = "SchemaError";
}

export class Schema {
  readonly store: SchemaJson["store"];
  readonly labels: ReadonlyMap<string, LabelSpec>;
  readonly relationships: ReadonlyMap<string, RelSpec>;

  constructor(json: SchemaJson) {
    this.store = json.store;
    this.labels = new Map(Object.entries(json.labels));
    this.relationships = new Map(Object.entries(json.relationships));
    for (const name of [...this.labels.keys(), ...this.relationships.keys()]) {
      if (!IDENT.test(name)) throw new SchemaError(`${name} is not a valid name`);
    }
    for (const spec of this.labels.values()) {
      for (const p of Object.keys(spec.properties)) {
        if (!IDENT.test(p)) throw new SchemaError(`${p} is not a valid property name`);
      }
    }
  }

  label(name: string): LabelSpec {
    const spec = this.labels.get(name);
    if (spec === undefined) throw new SchemaError(`Unknown label '${name}'.`);
    return spec;
  }

  static nodeId(label: string, key: string): string {
    return `${label}:${key}`;
  }

  /** The label part of a node id, if it names a schema label (str.partition(":")). */
  labelOf(nodeId: unknown): string | null {
    if (typeof nodeId !== "string") return null;
    const i = nodeId.indexOf(":");
    if (i < 0) return null;
    const label = nodeId.slice(0, i);
    const key = nodeId.slice(i + 1);
    if (!key || !this.labels.has(label)) return null;
    return label;
  }
}

export function fulltextIndex(label: string, prop: string): string {
  return `ft_${label}_${prop}`;
}

export function vectorIndex(label: string, prop: string | null): string {
  return prop === null ? `vec_${label}` : `vec_${label}_${prop}`;
}

export function vectorProperty(prop: string | null): string {
  return prop === null ? "_embedding" : `_emb_${prop}`;
}
