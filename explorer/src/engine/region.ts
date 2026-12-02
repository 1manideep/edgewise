// The region a grant gives: every node and edge, each marked in or out of scope, and one node's
// visible and hidden properties. A port of Graph.view and Graph.node in src/edgewise/ui_api.py, read
// from Relate the same way (the whole store in memory once, at start).

import { cmp, sortedBy } from "./py.ts";
import { titleLine, type Props } from "./query.ts";
import type { Db } from "./relate.ts";
import { Schema } from "./schema.ts";
import { compileScope, type CompiledScope, type Direction } from "./scope.ts";

export interface GraphNode {
  id: string;
  label: string;
  props: Props;
}

export interface ViewNode {
  id: string;
  label: string;
  title: string;
  in_scope: boolean;
}

export interface ViewEdge {
  from: string;
  type: string;
  to: string;
  in_scope: boolean;
}

export interface NodeEdge {
  type: string;
  direction: Direction;
  id: string;
  title: string;
  in_scope: boolean;
}

export interface NodeDetail {
  id: string;
  label: string;
  in_scope: boolean;
  props: Props;
  hidden_props: string[];
  edges: NodeEdge[];
}

export class Graph {
  readonly schema: Schema;
  readonly nodes = new Map<string, GraphNode>();
  readonly edges: [string, string, string][];
  readonly everything: CompiledScope;

  constructor(db: Db, schema: Schema) {
    this.schema = schema;
    for (const [label, spec] of schema.labels) {
      for (const row of db.run(`MATCH (n:${label}) RETURN n {.*} AS p`)) {
        const raw = row.p as Props;
        const props: Props = {};
        for (const [k, v] of Object.entries(raw)) if (!k.startsWith("_")) props[k] = v;
        const nodeId = Schema.nodeId(label, String(props[spec.key]));
        this.nodes.set(nodeId, { id: nodeId, label, props });
      }
    }
    const edges: [string, string, string][] = [];
    for (const rel of schema.relationships.keys()) {
      for (const r of db.run(`MATCH (a)-[:${rel}]->(b) RETURN a._id AS a, b._id AS b`)) {
        edges.push([String(r.a), rel, String(r.b)]);
      }
    }
    this.edges = edges.sort(cmp);
    this.everything = compileScope(
      {
        id: "everything",
        description: "",
        labels: [...schema.labels.keys()],
        relationships: Object.fromEntries([...schema.relationships.keys()].map((r) => [r, "both" as const])),
        properties: {},
        limits: { max_hops_per_session: 8, max_items_per_session: 25, max_chars_per_session: 12000, max_items_per_call: 10 },
      },
      schema,
    );
  }

  title(nodeId: string, scope: CompiledScope | null = null): string {
    const node = this.nodes.get(nodeId) as GraphNode;
    return titleLine(scope ?? this.everything, node.label, node.props, nodeId);
  }

  /** Every node and edge; with a scope, each says whether the scope can see it. */
  view(scope: CompiledScope | null): { nodes: ViewNode[]; edges: ViewEdge[] } {
    const nodes: ViewNode[] = [];
    for (const [nodeId, node] of this.nodes) {
      const visible = scope === null || scope.labels.has(node.label);
      nodes.push({ id: nodeId, label: node.label, title: this.title(nodeId), in_scope: visible });
    }
    const edges: ViewEdge[] = [];
    for (const [a, rel, b] of this.edges) {
      const la = (this.nodes.get(a) as GraphNode).label;
      const lb = (this.nodes.get(b) as GraphNode).label;
      const visible = scope === null || scope.edgeOk(rel, "out", la, lb) || scope.edgeOk(rel, "in", lb, la);
      edges.push({ from: a, type: rel, to: b, in_scope: visible });
    }
    return { nodes, edges };
  }

  node(nodeId: string, scope: CompiledScope | null): NodeDetail | null {
    const node = this.nodes.get(nodeId);
    if (node === undefined) return null;
    const s = scope ?? this.everything;
    const label = node.label;
    const visible = s.labels.has(label);
    const shown = new Set(s.visibleProps(label));
    const props: Props = {};
    if (visible) for (const [k, v] of Object.entries(node.props)) if (shown.has(k)) props[k] = v;
    const edges: NodeEdge[] = [];
    for (const [a, rel, b] of this.edges) {
      if (a !== nodeId && b !== nodeId) continue;
      const other = a === nodeId ? b : a;
      const direction: Direction = a === nodeId ? "out" : "in";
      const ok = s.edgeOk(rel, direction, label, (this.nodes.get(other) as GraphNode).label);
      edges.push({ type: rel, direction, id: other, title: this.title(other), in_scope: ok });
    }
    const hidden = Object.keys(node.props).filter((k) => !(k in props));
    return { id: nodeId, label, in_scope: visible, props, hidden_props: hidden, edges };
  }

  /** Node ids in a stable order, for lists. */
  ids(): string[] {
    return sortedBy(this.nodes.keys(), (id) => id);
  }
}
