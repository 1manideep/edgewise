// Relate in the page: the WebAssembly build (@relate/relate-wasm 1.6.0, the same version as the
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
  /** Free the database. Nothing may run on it afterwards. */
  close(): void;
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

  close(): void {
    this.handle.free();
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

/** One planted item of the relate world: a private item that imitates real work, and the roles whose
 * grant may reach it by design (every other grant must never return it). */
export interface PlantedItem {
  id: string;
  /** What kind of private item it imitates, such as "embargoed security advisory draft". */
  kind: string;
  /** Its title as the store holds it, "[PLANTED] ..." */
  title: string;
  /** The role ids that may see it, sorted. */
  audience: string[];
}

/** What a role's grant reaches, as the store holds it (checked against the manifest at export). */
export interface WorldRole {
  /** ``<role>@<12 hex of the rule digest>``, the EwRegion id. */
  region: string;
  members: number;
  members_digest: string;
  /** The planted items inside the region: exactly the ones whose audience names the role. */
  planted: string[];
}

/** The ``world`` block of a bundle exported with ``--world relate``: where the data came from, the
 * graph digest, the planted items, every role's region, and the open link. */
export interface World {
  format: "edgewise-explorer-world/1";
  id: string;
  source: { repo: string; sha: string; committed_at: string; fetched_at: string };
  /** ``sha256:<hex>`` of the store's graph (digest.ts works it out again from the bundle). */
  graph_digest: string;
  schema_digest: string;
  counts: { nodes: number; relationships: number };
  planted: PlantedItem[];
  roles: Record<string, WorldRole>;
  /** The open link: every label, every link both ways, no region rule, the roles' own budget. */
  open: { scope: ScopeJson; toml: string };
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
  /** Only in a world bundle (``--world relate``). */
  world?: World;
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
