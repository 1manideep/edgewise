// The shapes the panels show and the rules for what each viewer may see of them. Pure: no React, no DOM,
// so the rules have their own tests.

/** A link as `[from id, type, to id]`, in the direction it is stored. */
export type Link = readonly [string, string, string];

/** A path from a region's start to a node: its node ids in order and the links between them. */
export interface Route {
  nodes: readonly string[];
  edges: readonly Link[];
}

/** Someone who holds a region: an agent with a grant. */
export interface Holder {
  name: string;
  status?: string;
}

/** One region's answer about one node. */
export interface AccessRow {
  /** The region's id. */
  region: string;
  /** The rule's name, e.g. the scope id. */
  scope: string;
  holders: readonly Holder[];
  sees: boolean;
  /** Steps from the region's start, when it sees the node and has a start. */
  depth?: number | null;
  /** How the region's start reaches the node, when it sees it. */
  path?: Route | null;
  /** When it does not see the node: the rule that keeps it out, in a few words. */
  line?: string | null;
  /** The same, in full, with the path it rests on. */
  detail?: string | null;
  /** A short name for that rule, for grouping or icons. */
  rule?: string | null;
}

/**
 * Whose panel this is. The owner sees every region, with why-not for the ones that cannot see the node.
 * An agent sees only its own sky: a node it cannot see does not exist for it, so it never gets a row
 * that does not see, and never a why-not.
 */
export type Viewer = "owner" | "agent";

/** The rows a viewer may be shown, in a stable order: the regions that see the node first, then by name. */
export function visibleRows(rows: readonly AccessRow[], viewer: Viewer): AccessRow[] {
  const kept = viewer === "owner" ? rows.map((r) => r) : rows.filter((r) => r.sees).map(({ line: _l, detail: _d, rule: _r, ...r }) => r);
  return kept.sort((a, b) => Number(b.sees) - Number(a.sees) || a.scope.localeCompare(b.scope) || a.region.localeCompare(b.region));
}

/** One step of a route, read from the node before it: `out` when the link starts there. */
export interface RouteStep {
  from: string;
  type: string;
  to: string;
  way: "out" | "in";
}

export function routeSteps(route: Route): RouteStep[] {
  const out: RouteStep[] = [];
  for (let i = 0; i < route.edges.length; i++) {
    const here = route.nodes[i];
    const there = route.nodes[i + 1];
    const [a, type] = route.edges[i]!;
    if (here === undefined || there === undefined) break;
    out.push({ from: here, type, to: there, way: a === here ? "out" : "in" });
  }
  return out;
}

/** `Project:ORB <-IN_PROJECT- Ticket:ORB-3 -BLOCKS-> Ticket:ORB-7`, as the owner's command line prints a path. */
export function routeText(route: Route): string {
  const steps = routeSteps(route);
  if (!route.nodes.length) return "";
  return [route.nodes[0], ...steps.map((s) => (s.way === "out" ? `-${s.type}-> ${s.to}` : `<-${s.type}- ${s.to}`))].join(" ");
}

/** "claude-code", "claude-code and chatgpt", "claude-code, chatgpt and gemini"; "no one" for none. */
export function joinNames(names: readonly string[]): string {
  if (!names.length) return "no one";
  if (names.length === 1) return names[0]!;
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** Who can see the node, in one line: the holders of every region that sees it. */
export function seenBy(rows: readonly AccessRow[]): string {
  const names = rows.filter((r) => r.sees).flatMap((r) => (r.holders.length ? r.holders.map((h) => h.name) : [r.scope]));
  return joinNames([...new Set(names)]);
}
