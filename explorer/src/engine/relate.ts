// Relate in the page: the WebAssembly build (@relate/relate-wasm 1.5.0, the same version as the
// relate-db the Python engine pins), and the loader that turns the exported bundle back into a store.
//
// A browser cannot open a .rl file, so `loadBundle` replays what Store.create and the importers do:
// one uniqueness constraint per label on _id, one full-text index per search property with the
// store's analyzer, then the nodes (datetimes as Relate datetimes) and the edges by label and _id.
// Vector indexes are left out: the page has no model to embed a question.

import type { RelateDb } from "@relate/relate-wasm";
import type { Json, Props } from "./query.ts";
import { fulltextIndex, META_LABEL, Schema, type SchemaJson } from "./schema.ts";
import type { ScopeJson } from "./scope.ts";

export type Row = Record<string, Json>;

export interface Db {
  run(cypher: string, params?: Record<string, unknown>): Row[];
  /** A new, empty in-memory database on the same engine, for a walker's region index. */
  fresh(): Db;
}

export class RelateError extends Error {
  override name = "RelateError";
}

interface Envelope {
  columns: string[];
  rows: Row[];
  error: string | null;
}

/** A Db over one RelateDb handle. Engine errors arrive in the envelope and are raised here. */
export class RelateWasm implements Db {
  readonly handle: RelateDb;
  statements = 0;
  constructor(handle: RelateDb) {
    this.handle = handle;
  }

  run(cypher: string, params?: Record<string, unknown>): Row[] {
    this.statements++;
    const env = JSON.parse(this.handle.execute(cypher, params ? JSON.stringify(params) : null)) as Envelope;
    if (env.error) throw new RelateError(env.error);
    return env.rows;
  }

  fresh(): Db {
    // The handle's own class: the module is initialised already, and the page imports no second copy.
    const Fresh = this.handle.constructor as new () => RelateDb;
    return new RelateWasm(new Fresh());
  }
}

export interface QuestionStep {
  find?: string;
  neighbors?: string;
  types?: string[];
  expect_empty?: boolean;
}

export interface DemoQuestion {
  id: string;
  kind: string;
  question: string;
  answer: string;
  needs: string[];
  walk: QuestionStep[];
}

export interface StoreMeta {
  store_id: string;
  schema_name: string;
  schema_digest: string;
  embedding_model: string;
  embedding_dimensions: number;
  created_at: string;
  edgewise_version: string;
}

/** What `python -m edgewise.explorer_export bundle` writes. */
export interface Bundle {
  format: "edgewise-explorer/1";
  store: StoreMeta;
  schema: SchemaJson;
  schema_toml: string;
  scopes: { scope: ScopeJson; toml: string }[];
  nodes: Record<string, Props[]>;
  edges: Record<string, [string, string][]>;
  questions: DemoQuestion[];
}

const BATCH = 256;

function batches<T>(items: T[], size = BATCH): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < items.length; i += size) out.push(items.slice(i, i + size));
  return out;
}

/** The statement that makes one full-text index. loadBundle and the region index (region-index.ts) both
 * make theirs with it, so a keyword score means the same in each, as store.fulltext_index_ddl does in
 * Python. */
export function fulltextIndexDdl(label: string, prop: string, analyzer: string): string {
  return (
    `CREATE FULLTEXT INDEX ${fulltextIndex(label, prop)} IF NOT EXISTS ` +
    `FOR (n:${label}) ON EACH [n.${prop}] ` +
    `OPTIONS {indexConfig: {\`fulltext.analyzer\`: '${analyzer}'}}`
  );
}

export interface LoadReport {
  nodes: number;
  edges: number;
  indexes: number;
  statements: number;
}

export function loadBundle(db: Db, bundle: Bundle): LoadReport {
  if (bundle.format !== "edgewise-explorer/1") throw new RelateError(`unknown bundle format ${bundle.format}`);
  const schema = new Schema(bundle.schema);
  const analyzer = schema.store.analyzer;
  const analyzers = new Set(
    db
      .run("CALL db.index.fulltext.listAvailableAnalyzers() YIELD analyzer RETURN analyzer AS name")
      .map((r) => String(r.name)),
  );
  if (!analyzers.has(analyzer)) throw new RelateError(`Relate has no full-text analyzer named '${analyzer}'`);

  let indexes = 0;
  let statements = 1;
  for (const [label, spec] of schema.labels) {
    db.run(`CREATE CONSTRAINT ${label}_id IF NOT EXISTS FOR (n:${label}) REQUIRE n._id IS UNIQUE`);
    statements++;
    for (const prop of spec.search) {
      db.run(fulltextIndexDdl(label, prop, analyzer));
      indexes++;
      statements++;
    }
  }

  const { schema_toml } = bundle;
  db.run(`CREATE (m:${META_LABEL}) SET m = $meta`, { meta: { ...bundle.store, schema_toml } });
  statements++;

  let nodes = 0;
  for (const [label, spec] of schema.labels) {
    const rows = bundle.nodes[label] ?? [];
    const dates = Object.entries(spec.properties)
      .filter(([, kind]) => kind === "datetime")
      .map(([name]) => name);
    const setDates = dates.map((d) => ` SET n.${d} = datetime(r.dates.${d})`).join("");
    for (const chunk of batches(rows)) {
      const payload = chunk.map((p) => {
        const props: Props = {};
        const dated: Props = {};
        for (const [k, v] of Object.entries(p)) {
          if (k === "_id") continue;
          if (dates.includes(k)) dated[k] = v;
          else props[k] = v;
        }
        return { id: p._id, props, dates: dated };
      });
      db.run(`UNWIND $rows AS r CREATE (n:${label}) SET n = r.props SET n._id = r.id${setDates}`, { rows: payload });
      statements++;
    }
    nodes += rows.length;
  }

  let edges = 0;
  for (const rel of schema.relationships.keys()) {
    const groups = new Map<string, { a: string; b: string }[]>();
    for (const [a, b] of bundle.edges[rel] ?? []) {
      const key = `${schema.labelOf(a)}>${schema.labelOf(b)}`;
      const group = groups.get(key) ?? [];
      group.push({ a, b });
      groups.set(key, group);
    }
    for (const [key, rows] of groups) {
      const [la, lb] = key.split(">") as [string, string];
      for (const chunk of batches(rows)) {
        const made = db.run(
          `UNWIND $rows AS r MATCH (a:${la} {_id: r.a}) MATCH (b:${lb} {_id: r.b}) ` +
            `MERGE (a)-[:${rel}]->(b) RETURN count(*) AS c`,
          { rows: chunk },
        );
        statements++;
        if (Number(made[0]?.c) !== chunk.length) throw new RelateError(`${rel}: an edge names a node that is not in the store`);
      }
      edges += rows.length;
    }
  }
  return { nodes, edges, indexes, statements };
}
