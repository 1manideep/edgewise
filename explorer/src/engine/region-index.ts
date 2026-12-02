// The region index in the page: a port of src/edgewise/region_index.py.
//
// Relate scores keyword matches by BM25, whose statistics (how many documents an index holds, how many
// contain each word, how long they run on average) cover the whole index. A search on the store, even
// one joined to the region first, would score members with counts that include hidden nodes, so hidden
// text could reorder what an agent reads. So the walker never searches the store: the first time it
// searches a label, it copies that label's members into a fresh in-memory database, through the region
// join (query.regionRows) and the second check, keeping only the search properties the scope shows, in
// id order, and indexes them as the store does. Every search statement runs here, so what find returns
// depends on the region's data and the query alone. Vector indexes are left out, as loadBundle leaves
// them out: the page has no model to embed a question.

import { sortedBy } from "./py.ts";
import { QueryError } from "./query.ts";
import type { Props } from "./query.ts";
import { fulltextIndexDdl, type Db, type Row } from "./relate.ts";
import { IDENT } from "./schema.ts";
import type { CompiledScope } from "./scope.ts";

const BATCH = 256;

export class RegionIndex {
  private readonly open: () => Db;
  private readonly scope: CompiledScope;
  private readonly rows: (label: string) => Row[];
  private readonly analyzer: string;
  private db: Db | null = null;
  private readonly built: string[] = [];

  /** ``rows(label)`` gives what the index may hold of one label, one {id, props} per member, through
   * both checks; ``open`` makes the empty database, on first use. */
  constructor(open: () => Db, scope: CompiledScope, rows: (label: string) => Row[], analyzer: string) {
    this.open = open;
    this.scope = scope;
    this.rows = rows;
    this.analyzer = analyzer;
  }

  /** The labels built so far, in the order they were built. */
  get labels(): readonly string[] {
    return [...this.built];
  }

  /** Run one search statement that reads ``labels``, building each one first if it is not yet. */
  run(labels: Iterable<string>, cypher: string, params: Record<string, unknown>): Row[] {
    this.db ??= this.open();
    for (const label of sortedBy(new Set(labels), (l) => l)) {
      if (!this.built.includes(label)) this.build(this.db, label);
    }
    return this.db.run(cypher, params);
  }

  private build(db: Db, label: string): void {
    if (!this.scope.labels.has(label) || !IDENT.test(label)) throw new QueryError(`label '${label}' is not allowed here`);
    const members = sortedBy(this.rows(label), (row) => String(row.id));
    for (let i = 0; i < members.length; i += BATCH) {
      const rows = members.slice(i, i + BATCH).map((row) => {
        const props: Props = {};
        for (const [k, v] of Object.entries((row.props ?? {}) as Props)) if (v !== null && v !== undefined) props[k] = v;
        return { id: String(row.id), props };
      });
      db.run(`UNWIND $rows AS r CREATE (n:${label}) SET n = r.props SET n._id = r.id`, { rows });
    }
    for (const prop of this.scope.searchProps(label)) db.run(fulltextIndexDdl(label, prop, this.analyzer));
    this.built.push(label);
  }
}
