// Cypher templates for everything an agent can cause, and the projection of their results.
// A port of src/edgewise/query.py: the Cypher text is the same, character for character, so the
// WebAssembly build of Relate runs exactly what relate-db runs in Python.

import { pyLen, pyRstrip, pySlice, pySplit, pyStr } from "./py.ts";
import { fulltextIndex, IDENT, vectorIndex } from "./schema.ts";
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

// Templates ------------------------------------------------------------------------------------------

/** Keyword search over one visible property of one visible label. Params: $q, $k. */
export function fulltextSearch(scope: CompiledScope, label: string, prop: string): string {
  label = ident(label, scope.labels, "label");
  prop = ident(prop, scope.searchProps(label), "property");
  return (
    `MATCH (n:${label}) SEARCH n IN (FULLTEXT INDEX ${fulltextIndex(label, prop)} FOR $q LIMIT $k) ` +
    `SCORE AS score RETURN n._id AS id, score`
  );
}

/** Nearest neighbours of $v in one vector index the scope allows (unused in the page: no model). */
export function vectorSearch(scope: CompiledScope, label: string, prop: string | null): string {
  label = ident(label, scope.labels, "label");
  if (!scope.vectorSources(label).includes(prop)) {
    throw new QueryError(`vector index ${vectorIndex(label, prop)} is not allowed here`);
  }
  return (
    `MATCH (n:${label}) SEARCH n IN (VECTOR INDEX ${vectorIndex(label, prop)} FOR $v LIMIT $k) ` +
    `SCORE AS score RETURN n._id AS id, score`
  );
}

/** Selected visible properties of nodes by id. Params: $ids. */
export function fetchProps(scope: CompiledScope, label: string, props: Iterable<string>): string {
  label = ident(label, scope.labels, "label");
  const names = [...props].map((p) => ident(p, scope.visibleProps(label), "property"));
  const projection = names.length ? `n {${names.map((p) => `.${p}`).join(", ")}}` : "{}";
  return `MATCH (n:${label}) WHERE n._id IN $ids RETURN n._id AS id, ${projection} AS props`;
}

/** Edges at one node that the scope allows. Params: $id, $out_types, $in_types, $labels. */
export function neighborEdges(scope: CompiledScope, label: string): string {
  label = ident(label, scope.labels, "label");
  return (
    `MATCH (a:${label} {_id: $id})-[r]-(b) ` +
    `WHERE ((startNode(r) = a AND type(r) IN $out_types) OR (endNode(r) = a AND type(r) IN $in_types)) ` +
    `AND any(l IN labels(b) WHERE l IN $labels) ` +
    `RETURN type(r) AS type, startNode(r) = a AS out, b._id AS id, labels(b) AS labels`
  );
}

/** Every shortest allowed path between two nodes. Params: $a, $b, $out_types, $in_types, $labels. */
export function shortestPaths(scope: CompiledScope, fromLabel: string, toLabel: string, maxHops: number): string {
  const a = ident(fromLabel, scope.labels, "label");
  const b = ident(toLabel, scope.labels, "label");
  if (!Number.isInteger(maxHops) || maxHops < 1 || maxHops > 64) {
    throw new QueryError("max_hops must be a whole number from 1 to 64");
  }
  return (
    `MATCH p = ALL SHORTEST (a:${a} {_id: $a}) ` +
    `((x)-[r]-(y) WHERE ((startNode(r) = x AND type(r) IN $out_types) ` +
    `OR (endNode(r) = x AND type(r) IN $in_types)) ` +
    `AND any(l IN labels(y) WHERE l IN $labels)){1,${maxHops}} ` +
    `(b:${b} {_id: $b}) ` +
    `RETURN [n IN nodes(p) | n._id] AS nodes, ` +
    `[r IN relationships(p) | [startNode(r)._id, type(r), endNode(r)._id]] AS edges ` +
    `LIMIT 256`
  );
}

/** Whether one relationship still exists between two nodes. Params: $a, $b. */
export function edgeExists(scope: CompiledScope, rel: string, fromLabel: string, toLabel: string): string {
  rel = ident(rel, scope.allTypes, "relationship type");
  const a = ident(fromLabel, scope.labels, "label");
  const b = ident(toLabel, scope.labels, "label");
  return `MATCH (a:${a} {_id: $a})-[r:${rel}]->(b:${b} {_id: $b}) RETURN count(r) AS n`;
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

/** The short line an agent sees for a node: its visible title properties, first line, 100 chars. */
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
