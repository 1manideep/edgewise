// The graph digest: SHA-256 of a store's graph in the canonical JSON form, the same value Python's
// graph_digest(dump_store(store)) gives (src/edgewise/graphio.py, src/edgewise/demo/generate_v2.py).
// The relate world's manifest records it, and so does the bundle's world block; worked out again here
// from the very nodes and links the page loads, it shows the page holds the real store, unchanged.
//
// The canonical form: nodes by label (labels sorted, empty ones left out), each node's properties
// without the store's own ones (a leading underscore) and without empty values, keys sorted, the nodes of
// a label sorted by their key as text; links by type (sorted, empty ones left out), each a sorted list of
// distinct [from id, to id] pairs. Written as json.dumps(sort_keys=True, ensure_ascii=False,
// separators=(",", ":")) writes it, then hashed as UTF-8.

import { cmpStr, pyFloatRepr } from "./py.ts";
import type { Bundle } from "./relate.ts";
import type { SchemaJson } from "./schema.ts";
import { sha256Hex } from "./sha256.ts";

/** What a value is, as the schema types it: a float property keeps Python's float spelling (1.0). */
type Kinds = ReadonlyMap<string, string>;

const SHORT: Record<string, string> = {
  '"': '\\"',
  "\\": "\\\\",
  "\n": "\\n",
  "\r": "\\r",
  "\t": "\\t",
  "\b": "\\b",
  "\f": "\\f",
};

/** A string as json.dumps(ensure_ascii=False) writes it: only quotes, backslashes and control
 * characters are escaped. */
export function jsonString(s: string): string {
  let out = '"';
  for (let i = 0; i < s.length; i++) {
    const ch = s[i] as string;
    const short = SHORT[ch];
    if (short) out += short;
    else if (s.charCodeAt(i) < 0x20) out += `\\u${s.charCodeAt(i).toString(16).padStart(4, "0")}`;
    else out += ch;
  }
  return `${out}"`;
}

function value(v: unknown, kind: string | undefined): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return kind === "float" || !Number.isInteger(v) ? pyFloatRepr(v) : String(v);
  if (typeof v === "string") return jsonString(v);
  if (Array.isArray(v)) return `[${v.map((x) => value(x, kind)).join(",")}]`;
  throw new TypeError(`a node property cannot hold ${typeof v}`);
}

function node(props: Record<string, unknown>, kinds: Kinds): string {
  const keys = Object.keys(props)
    .filter((k) => !k.startsWith("_") && props[k] !== null && props[k] !== undefined)
    .sort(cmpStr);
  return `{${keys.map((k) => `${jsonString(k)}:${value(props[k], kinds.get(k))}`).join(",")}}`;
}

/** The canonical JSON text of a graph given as the bundle carries it: nodes by label, links by type. */
export function canonicalGraph(
  schema: SchemaJson,
  nodes: Readonly<Record<string, readonly Record<string, unknown>[]>>,
  edges: Readonly<Record<string, readonly (readonly [string, string])[]>>,
): string {
  const labels = Object.keys(nodes)
    .filter((label) => (nodes[label] ?? []).length > 0)
    .sort(cmpStr);
  const nodeParts = labels.map((label) => {
    const spec = schema.labels[label];
    if (spec === undefined) throw new TypeError(`the label ${label} is not in the schema`);
    const kinds: Kinds = new Map(Object.entries(spec.properties));
    const rows = [...(nodes[label] ?? [])]
      .map((p) => [String(p[spec.key]), node(p, kinds)] as const)
      .sort(([a], [b]) => cmpStr(a, b));
    return `${jsonString(label)}:[${rows.map(([, text]) => text).join(",")}]`;
  });
  const types = Object.keys(edges)
    .filter((rel) => (edges[rel] ?? []).length > 0)
    .sort(cmpStr);
  const edgeParts = types.map((rel) => {
    const seen = new Set<string>();
    const pairs: [string, string][] = [];
    for (const [a, b] of edges[rel] ?? []) {
      const key = `${a}\u0000${b}`;
      if (seen.has(key)) continue;
      seen.add(key);
      pairs.push([a, b]);
    }
    pairs.sort(([a1, b1], [a2, b2]) => cmpStr(a1, a2) || cmpStr(b1, b2));
    return `${jsonString(rel)}:[${pairs.map(([a, b]) => `[${jsonString(a)},${jsonString(b)}]`).join(",")}]`;
  });
  // "edges" sorts before "nodes", as sort_keys puts them.
  return `{"edges":{${edgeParts.join(",")}},"nodes":{${nodeParts.join(",")}}}`;
}

/** ``sha256:<hex>`` of the bundle's graph: equal to the store's graph digest when the bundle holds the
 * store's every node, property and link, and nothing else. */
export function graphDigest(bundle: Pick<Bundle, "schema" | "nodes" | "edges">): string {
  return `sha256:${sha256Hex(canonicalGraph(bundle.schema, bundle.nodes, bundle.edges))}`;
}

/** The graph digest of what the page loaded, next to the one the world's manifest recorded. */
export interface DigestCheck {
  /** The digest the export recorded from the store (``bundle.world.graph_digest``), or null. */
  recorded: string | null;
  /** The digest worked out here from the bundle's nodes and links. */
  computed: string;
  /** Whether the two are equal: the page holds the store the manifest describes. */
  ok: boolean;
}

export function checkDigest(bundle: Bundle): DigestCheck {
  const recorded = bundle.world?.graph_digest ?? null;
  const computed = graphDigest(bundle);
  return { recorded, computed, ok: recorded !== null && recorded === computed };
}
