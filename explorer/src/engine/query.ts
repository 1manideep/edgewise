// Cypher templates for everything an agent can cause, and the projection of their results.
// A port of src/edgewise/query.py: the Cypher text is the same, character for character, so the
// WebAssembly build of Relate runs exactly what relate-db runs in Python.

import { pyLen, pyRstrip, pySlice, pySplit, pyStr } from "./py.ts";
import { fulltextIndex, IDENT, vectorIndex, vectorProperty } from "./schema.ts";
import type { CompiledScope } from "./scope.ts";

export const MAX_TERMS = 32;
export const MAX_TERM_CHARS = 64;
// Python's \w on str patterns: letters, numbers and the underscore (str.isalnum() or "_").
const WORD = /[\p{L}\p{N}_]+/gu;
// Scripts written without spaces: one term per character (Han, Hiragana) or per run (Katakana).
const UNSPACED = /[぀-ゟ㐀-䶿一-鿿豈-﫿\u{20000}-\u{3134f}]/u;

export class QueryError extends Error {
  override name = "QueryError";
}

function ident(name: string, allowed: Iterable<string>, kind: string): string {
  if (!new Set(allowed).has(name) || !IDENT.test(name)) {
    throw new QueryError(`${kind} '${name}' is not allowed here`);
  }
  return name;
}

// Keyword text ---------------------------------------------------------------------------------------

/** Python's str.strip(chars) for one character. */
function stripChar(s: string, ch: string): string {
  let a = 0;
  let b = s.length;
  while (a < b && s[a] === ch) a++;
  while (b > a && s[b - 1] === ch) b--;
  return s.slice(a, b);
}

/** Plain words from agent text, lowercased, deduplicated, at most MAX_TERMS. */
export function keywordTerms(text: string): string[] {
  const terms: string[] = [];
  const seen = new Set<string>();
  for (const word of text.normalize("NFKC").toLowerCase().match(WORD) ?? []) {
    for (let piece of splitUnspaced(stripChar(word, "_"))) {
      piece = pySlice(piece, MAX_TERM_CHARS);
      if (piece && !seen.has(piece)) {
        seen.add(piece);
        terms.push(piece);
        if (terms.length === MAX_TERMS) return terms;
      }
    }
  }
  return terms;
}

function splitUnspaced(word: string): string[] {
  if (!UNSPACED.test(word)) return [word];
  const out: string[] = [];
  let buf = "";
  for (const ch of word) {
    if (UNSPACED.test(ch)) {
      if (buf) {
        out.push(buf);
        buf = "";
      }
      out.push(ch);
    } else {
      buf += ch;
    }
  }
  if (buf) out.push(buf);
  return out;
}

/** Quote each term so it is literal ("and" is the word, not the operator). */
export function keywordQuery(terms: Iterable<string>): string {
  return [...terms].map((t) => `"${t}"`).join(" ");
}

// The region join ------------------------------------------------------------------------------------
//
// Every template that reads the store reads nodes only through the grant's region, $rid: each node it
// matches must be the end of a SEES link from that region node. This is the first of two independent
// checks; the walker checks every returned id against the region's members again (walker.ts, member).
// The search templates never run on the store: they run on the region index (region-index.ts).

export const REGION_LABEL = "EwRegion";

/** A pattern for the region's members of one label, the join first, so a statement starts from members
 * only. regionRows copies them into the region index with it. */
export function member(v: string, label: string): string {
  return `(:${REGION_LABEL} {id: $rid})-[:SEES]->(${v}:${label})`;
}

/** Binds g, the grant's region node, for the inRegion checks that follow. */
export function regionMatch(): string {
  return `MATCH (g:${REGION_LABEL} {id: $rid}) `;
}

/** True when ``v`` is a member. Written after an index lookup of ``v`` by _id. */
export function inRegion(v: string): string {
  return `(g)-[:SEES]->(${v})`;
}

// Search, on the region index -------------------------------------------------------------------------
//
// regionRows reads the store, through the region, to fill the region index (region-index.ts). Every
// other template in this section runs on the region index only, so none carries the join: each node it
// can reach is a member, and so is each node that a word count, an average length or a window counts.

/** What the region index keeps of one label: each member's id, with the search properties the scope
 * shows and the vectors it allows, and nothing else. Params: $rid. Rows: id, props. */
export function regionRows(scope: CompiledScope, label: string): string {
  label = ident(label, scope.labels, "label");
  const names = [...scope.searchProps(label), ...scope.vectorSources(label).map(vectorProperty)];
  const projection = names.length ? "n {" + names.map((p) => `.${p}`).join(", ") + "}" : "{}";
  return `MATCH ${member("n", label)} RETURN n._id AS id, ${projection} AS props`;
}

/** Keyword search over one visible property of one visible label, on the region index. Params: $q, $k. */
export function fulltextSearch(scope: CompiledScope, label: string, prop: string): string {
  label = ident(label, scope.labels, "label");
  prop = ident(prop, scope.searchProps(label), "property");
  return (
    `MATCH (n:${label}) ` +
    `SEARCH n IN (FULLTEXT INDEX ${fulltextIndex(label, prop)} FOR $q LIMIT $k) ` +
    `SCORE AS score RETURN n._id AS id, score`
  );
}

/** Nearest neighbours of $v in one vector index the scope allows, on the region index (unused in the
 * page: no model). Params: $v, $k. */
export function vectorSearch(scope: CompiledScope, label: string, prop: string | null): string {
  label = ident(label, scope.labels, "label");
  if (!scope.vectorSources(label).includes(prop)) {
    throw new QueryError(`vector index ${vectorIndex(label, prop)} is not allowed here`);
  }
  return (
    `MATCH (n:${label}) ` +
    `SEARCH n IN (VECTOR INDEX ${vectorIndex(label, prop)} FOR $v LIMIT $k) ` +
    `SCORE AS score RETURN n._id AS id, score`
  );
}

// Templates on the store -------------------------------------------------------------------------------

/** Members of one label whose key is one of some words. Params: $rid, $words. A scope always shows a
 * label's key, so matching on it reads nothing hidden. */
export function exactKeys(scope: CompiledScope, label: string): string {
  label = ident(label, scope.labels, "label");
  const key = ident(scope.schema.label(label).key, scope.visibleProps(label), "property");
  return (
    `${regionMatch()}MATCH (n:${label}) WHERE n.${key} IN $words AND ${inRegion("n")} ` +
    `RETURN n._id AS id, n.${key} AS key`
  );
}

/** Selected visible properties of members by id. Params: $rid, $ids. */
export function fetchProps(scope: CompiledScope, label: string, props: Iterable<string>): string {
  label = ident(label, scope.labels, "label");
  const names = [...props].map((p) => ident(p, scope.visibleProps(label), "property"));
  const projection = names.length ? `n {${names.map((p) => `.${p}`).join(", ")}}` : "{}";
  return (
    `${regionMatch()}MATCH (n:${label}) WHERE n._id IN $ids AND ${inRegion("n")} ` +
    `RETURN n._id AS id, ${projection} AS props`
  );
}

/** Edges at one member that the scope allows, in the directions it allows, to other members.
 * Params: $rid, $id, $out_types, $in_types, $labels. */
export function neighborEdges(scope: CompiledScope, label: string): string {
  label = ident(label, scope.labels, "label");
  return (
    `${regionMatch()}MATCH (a:${label} {_id: $id}) WHERE ${inRegion("a")} ` +
    `MATCH (a)-[r]-(b) ` +
    `WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types)) ` +
    `AND any(l IN labels(b) WHERE l IN $labels) AND ${inRegion("b")} ` +
    `RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id, labels(b) AS labels`
  );
}

/** One level of a breadth first search (shortest.ts): every link at the frontier nodes h whose type is
 * in ``outTypes`` and leaves h, or is in ``inTypes`` and arrives at h, to a node n. ``frontier`` names the
 * frontier's labels, so each node is looked up by its label's _id index. Params: $f0, $f1, ... (the
 * frontier's ids, one list per label), and $rid with ``region``. Each row is h, the link's type t, n, and
 * out: true when the link leaves h. One branch per label and direction, joined by UNION ALL, each a
 * directed pattern of its types only. With ``labels``, the node a step lands on has one of them: n when
 * the search grows from the start, h when it grows back from the target (``back``). With ``region``, n
 * is a member, and on the ``first`` level so is h. A test on h runs once per frontier node. */
export function shortestLevel(
  frontier: readonly string[],
  outTypes: readonly string[],
  inTypes: readonly string[],
  labels: readonly string[] | null,
  opts: { back: boolean; region: boolean; first: boolean },
): string {
  if (!frontier.length || !(outTypes.length || inTypes.length)) {
    throw new QueryError("a search level needs a frontier and a relationship type");
  }
  for (const name of [...frontier, ...outTypes, ...inTypes, ...(labels ?? [])]) {
    if (!IDENT.test(name)) throw new QueryError(`'${name}' is not a label or relationship type`);
  }
  const atH: string[] = [];
  const atN: string[] = [];
  if (labels !== null) {
    const v = opts.back ? "h" : "n";
    (opts.back ? atH : atN).push(`(${labels.map((label) => `${v}:${label}`).join(" OR ") || "false"})`);
  }
  if (opts.region) {
    atN.push(inRegion("n"));
    if (opts.first) atH.push(inRegion("h"));
  }
  const hWhere = atH.length ? ` WHERE ${atH.join(" AND ")}` : "";
  const nWhere = atN.length ? ` WHERE ${atN.join(" AND ")}` : "";
  const ways: [readonly string[], string, string, string][] = [
    [outTypes, "-", "->", "true"],
    [inTypes, "<-", "-", "false"],
  ];
  const branches: string[] = [];
  frontier.forEach((label, i) => {
    for (const [types, left, right, out] of ways) {
      if (!types.length) continue;
      branches.push(
        `${opts.region ? regionMatch() : ""}UNWIND $f${i} AS id MATCH (h:${label} {_id: id})${hWhere} ` +
          `MATCH (h)${left}[r:${types.join("|")}]${right}(n)${nWhere} ` +
          `RETURN id AS h, type(r) AS t, n._id AS n, ${out} AS out`,
      );
    }
  });
  return branches.join(" UNION ALL ");
}

/** One level of the walker's path search: shortestLevel through the region, every step landing on a
 * member of ``labels``. Each step follows its type only in a direction the scope allows from the node it
 * leaves, so a type allowed only "out" is never walked backwards, and lands on a member, so no path
 * passes outside the region even for one step. */
export function pathLevel(
  scope: CompiledScope,
  frontier: readonly string[],
  outTypes: readonly string[],
  inTypes: readonly string[],
  labels: readonly string[],
  opts: { back: boolean; first: boolean },
): string {
  return shortestLevel(
    frontier.map((label) => ident(label, scope.labels, "label")),
    outTypes.map((rel) => ident(rel, scope.allTypes, "relationship type")),
    inTypes.map((rel) => ident(rel, scope.allTypes, "relationship type")),
    labels.map((label) => ident(label, scope.labels, "label")),
    { ...opts, region: true },
  );
}

/** Whether one relationship still exists between two members. Params: $rid, $a, $b. */
export function edgeExists(scope: CompiledScope, rel: string, fromLabel: string, toLabel: string): string {
  rel = ident(rel, scope.allTypes, "relationship type");
  const a = ident(fromLabel, scope.labels, "label");
  const b = ident(toLabel, scope.labels, "label");
  return (
    `${regionMatch()}MATCH (a:${a} {_id: $a}) WHERE ${inRegion("a")} ` +
    `MATCH (a)-[r:${rel}]->(b:${b} {_id: $b}) WHERE ${inRegion("b")} RETURN count(r) AS n`
  );
}

// Projection -----------------------------------------------------------------------------------------

export type Json = string | number | boolean | null | Json[] | { [k: string]: Json };
export type Props = Record<string, Json>;

/** Keep only the properties the scope shows for ``label``, in schema order. */
export function project(scope: CompiledScope, label: string, props: Props): Props {
  const out: Props = {};
  for (const name of scope.visibleProps(label)) {
    const v = props[name];
    if (v !== undefined && v !== null && !name.startsWith("_")) out[name] = v;
  }
  return out;
}

/** A node's title in protocol v2: its visible title properties other than the key, on one line, whole.
 * The key is left out because the node id already carries it (query.node_title). */
export function nodeTitle(scope: CompiledScope, label: string, props: Props): string {
  const spec = scope.schema.label(label);
  const parts = scope
    .titleProps(label)
    .filter((p) => p !== spec.key && props[p] !== undefined && props[p] !== null && props[p] !== "")
    .map((p) => pyStr(props[p], spec.properties[p]));
  return pySplit(parts.join(" ")).join(" ");
}

/** The visible properties a full line shows after the title, in schema order: everything the scope
 * shows except the key and the title properties (query.node_fields). */
export function nodeFields(scope: CompiledScope, label: string, props: Props): Props {
  const spec = scope.schema.label(label);
  const shown = new Set([spec.key, ...spec.title]);
  const out: Props = {};
  for (const [name, value] of Object.entries(project(scope, label, props))) {
    if (!shown.has(name) && value !== "") out[name] = value;
  }
  return out;
}

/** The short line the owner's views show for a node: its visible title properties, first line, 100 chars. */
export function titleLine(scope: CompiledScope, label: string, props: Props, fallback: string): string {
  const kinds = scope.schema.label(label).properties;
  const parts = scope
    .titleProps(label)
    .filter((p) => props[p] !== undefined && props[p] !== null && props[p] !== "")
    .map((p) => pyStr(props[p], kinds[p]));
  let line = pySplit(parts.join(" ")).join(" ");
  if (pyLen(line) > 100) line = `${pyRstrip(pySlice(line, 97))}...`;
  return line || fallback;
}
