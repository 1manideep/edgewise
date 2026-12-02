// Answers and their provenance: a port of src/edgewise/provenance.py's connect().

import { sorted } from "./py.ts";

export type Edge = [string, string, string]; // (from_id, type, to_id), in the relationship's own direction

const key = (e: Edge): string => JSON.stringify(e);

/** The nodes and edges that join ``cites`` over the edges a session walked, in a stable order. */
export function connect(cites: readonly string[], walked: Iterable<Edge>): [string[], Edge[]] {
  const unique = new Map<string, Edge>();
  for (const e of walked) unique.set(key(e), e);
  const adjacency = new Map<string, [string, Edge][]>();
  for (const edge of sorted([...unique.values()])) {
    const [a, , b] = edge;
    adjacency.set(a, [...(adjacency.get(a) ?? []), [b, edge]]);
    adjacency.set(b, [...(adjacency.get(b) ?? []), [a, edge]]);
  }
  const nodes: string[] = [];
  const edges: Edge[] = [];
  const edgeKeys = new Set<string>();
  const inTree = new Set<string>();
  const addNode = (node: string): void => {
    if (!inTree.has(node)) {
      inTree.add(node);
      nodes.push(node);
    }
  };

  for (const cited of cites) {
    if (inTree.has(cited)) continue;
    if (inTree.size === 0) {
      addNode(cited);
      continue;
    }
    // Breadth-first from the new cited node until it meets the tree.
    const cameFrom = new Map<string, [string, Edge] | null>([[cited, null]]);
    const queue = [cited];
    let meet: string | null = null;
    while (queue.length && meet === null) {
      const here = queue.shift() as string;
      for (const [there, edge] of adjacency.get(here) ?? []) {
        if (cameFrom.has(there)) continue;
        cameFrom.set(there, [here, edge]);
        if (inTree.has(there)) {
          meet = there;
          break;
        }
        queue.push(there);
      }
    }
    if (meet === null) {
      addNode(cited);
      continue;
    }
    let step = meet;
    const chain: [string, Edge][] = [];
    for (let prev = cameFrom.get(step); prev; prev = cameFrom.get(step)) {
      chain.push(prev);
      step = prev[0];
    }
    // chain runs from the node next to the tree out to the new cited node: path order.
    for (const [node, edge] of chain) {
      addNode(node);
      if (!edgeKeys.has(key(edge))) {
        edgeKeys.add(key(edge));
        edges.push(edge);
      }
    }
  }
  return [nodes, edges];
}
