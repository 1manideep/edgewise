import type { GraphEdge, GraphNode, GraphResponse } from "./api";

// What a viewpoint on the graph is allowed to draw. Kept apart from the screen so the rule has its own
// tests: an agent's view holds nothing from outside its grant, not even a dimmed star.

/**
 * What an agent's view draws: only nodes and edges inside its grant. Its stars rise from the best
 * connected one.
 */
export function visibleSky(data: GraphResponse): { nodes: GraphNode[]; edges: GraphEdge[]; revealFrom: string | null } {
  const nodes = data.nodes.filter((n) => n.in_scope);
  const ids = new Set(nodes.map((n) => n.id));
  const edges = data.edges.filter((e) => e.in_scope && ids.has(e.from) && ids.has(e.to));
  const deg = new Map<string, number>();
  for (const e of edges) {
    deg.set(e.from, (deg.get(e.from) ?? 0) + 1);
    deg.set(e.to, (deg.get(e.to) ?? 0) + 1);
  }
  let revealFrom: string | null = null;
  let best = -1;
  for (const n of nodes) {
    const d = deg.get(n.id) ?? 0;
    if (d > best || (d === best && revealFrom !== null && n.id < revealFrom)) {
      best = d;
      revealFrom = n.id;
    }
  }
  return { nodes, edges, revealFrom };
}
