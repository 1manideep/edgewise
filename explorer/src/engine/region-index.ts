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
//
// Relate 1.6.0 reads a quoted query word that its analyzer cuts into several tokens (`アb`, `abアイ`,
// `中文`) as an exact phrase; Relate 1.5.0 refused the statement. The page keeps 1.5.0's reading, as
// the Python engine's postings do (region_index.query_stems): `keyword` fails such a statement with
// 1.5.0's own error, so find drops the word and searches the others, as before. Which words those are is
// asked of the running Relate (`tokens`), never written down here.

import { sortedBy } from "./py.ts";
import { fulltextSearch, keywordQuery, QueryError } from "./query.ts";
import type { Props } from "./query.ts";
import { fulltextIndexDdl, RelateError, type Db, type Row } from "./relate.ts";
import { fulltextIndex, IDENT } from "./schema.ts";
import type { CompiledScope } from "./scope.ts";

const BATCH = 256;
// A word of word characters, as query.keywordTerms gives them. Any other term goes to Relate's parser as
// it is, as in Python (region_index._plain).
const WORDLIKE = /^[\p{L}\p{N}_]+$/u;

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
    return this.ready(labels).run(cypher, params);
  }

  /** What query.fulltextSearch on the region index returns for the quoted ``terms`` and ``k``, as Relate
   * 1.5.0 answers it: ``id``, ``score``, best first. A word the analyzer reads as several tokens fails the
   * statement with 1.5.0's RelateError, which names the first such word, after the label is built. */
  keyword(label: string, prop: string, terms: readonly string[], k: number): Row[] {
    const cypher = fulltextSearch(this.scope, label, prop); // the same checks on label and property
    const db = this.ready([label]);
    for (const term of terms) {
      if (WORDLIKE.test(term) && tokens(() => db.fresh(), this.analyzer, term) === "several") {
        throw new RelateError(
          `syntax error: Invalid fulltext query term '${term}': a literal term the analyzer reads as several ` +
            "is a phrase, which is not supported",
        );
      }
    }
    return db.run(cypher, { q: keywordQuery(terms), k });
  }

  /** The database, with each of ``labels`` built. */
  private ready(labels: Iterable<string>): Db {
    this.db ??= this.open();
    for (const label of sortedBy(new Set(labels), (l) => l)) {
      if (!this.built.includes(label)) this.build(this.db, label);
    }
    return this.db;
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

// How the analyzer reads one quoted word ------------------------------------------------------------------

export type Reading = "none" | "one" | "several";

const PROBE_LABEL = "T";
const PROBE_PROP = "t";
const PROBE_WORD = "zq"; // one token, and no stopword
const readings = new Map<string, Reading>();
const references = new Map<string, number>();

/** How many tokens ``analyzer`` reads in the quoted ``word`` once its stopwords are gone: none, one or
 * several. Asked of Relate the first time a word is seen, each question in a fresh database from
 * ``open``, and kept for the page's life.
 *
 * The word is searched in a database that holds only itself. A word of one token scores exactly what
 * PROBE_WORD scores in a database that holds only PROBE_WORD: one document, one match, its length the
 * average. Several tokens are a phrase there, scored by the sum of their idfs, so higher. No row means
 * the word has no token, or is a phrase that missed its own text: then the documents `zq` and `zq <word>`
 * score alike for `zq` exactly when the word adds no token to the second one's length. */
export function tokens(open: () => Db, analyzer: string, word: string): Reading {
  const key = `${analyzer}\u0000${word}`;
  let reading = readings.get(key);
  if (reading === undefined) {
    reading = read(open, analyzer, word);
    readings.set(key, reading);
  }
  return reading;
}

function read(open: () => Db, analyzer: string, word: string): Reading {
  const own = probe(open, analyzer, [word], word, 1);
  if (own.length === 1) return own[0] === reference(open, analyzer) ? "one" : "several";
  const pair = probe(open, analyzer, [PROBE_WORD, `${PROBE_WORD} ${word}`], PROBE_WORD, 2);
  return pair[0] === pair[1] ? "none" : "several";
}

/** The score of a one-token word in a database that holds only itself. */
function reference(open: () => Db, analyzer: string): number {
  let score = references.get(analyzer);
  if (score === undefined) {
    score = probe(open, analyzer, [PROBE_WORD], PROBE_WORD, 1)[0] as number;
    references.set(analyzer, score);
  }
  return score;
}

/** The scores of a full-text search for the quoted ``word`` in a fresh database whose only documents are
 * ``texts``. ``most`` is the number of rows it may give; more is an error, and so is fewer for PROBE_WORD,
 * which every document holds. */
function probe(open: () => Db, analyzer: string, texts: string[], word: string, most: number): number[] {
  const db = open();
  try {
    db.run(`UNWIND $texts AS t CREATE (n:${PROBE_LABEL}) SET n.${PROBE_PROP} = t`, { texts });
    db.run(fulltextIndexDdl(PROBE_LABEL, PROBE_PROP, analyzer));
    const rows = db.run(
      `MATCH (n:${PROBE_LABEL}) ` +
        `SEARCH n IN (FULLTEXT INDEX ${fulltextIndex(PROBE_LABEL, PROBE_PROP)} FOR $q LIMIT ${most + 1}) ` +
        "SCORE AS score RETURN score",
      { q: keywordQuery([word]) },
    );
    if (rows.length > most || (word === PROBE_WORD && rows.length !== most)) {
      throw new RelateError(`the probe for '${word}' gave ${rows.length} rows`);
    }
    return rows.map((r) => Number(r.score));
  } finally {
    db.close();
  }
}
