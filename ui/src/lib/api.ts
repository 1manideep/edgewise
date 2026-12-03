// Types and fetch helpers for the read-only UI API in src/edgewise/ui_api.py.

import { withBase } from "./base";

export type Direction = "out" | "in";

export interface LabelSpec {
  key: string;
  properties: Record<string, string>;
  title: string[];
  count: number;
}

export interface RelationshipSpec {
  from: string[];
  to: string[];
  count: number;
}

export interface Limits {
  max_hops_per_session: number;
  max_items_per_session: number;
  max_chars_per_session: number;
  max_items_per_call: number;
}

export interface ScopeInfo {
  id: string;
  description: string;
  labels: string[];
  edges: [string, Direction][];
  properties: Record<string, string[]>;
  limits: Limits;
  summary: string;
}

export interface SchemaResponse {
  /** `path` is the owner's alone: a link is not told where the store sits on disk. */
  store: { id: string; name: string; path?: string; embedding_model: string };
  labels: Record<string, LabelSpec>;
  relationships: Record<string, RelationshipSpec>;
  scopes: ScopeInfo[];
}

export interface GraphNode {
  id: string;
  label: string;
  title: string;
  in_scope: boolean;
}

export interface GraphEdge {
  from: string;
  type: string;
  to: string;
  in_scope: boolean;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface NodeEdge {
  type: string;
  direction: Direction;
  id: string;
  title: string;
  in_scope: boolean;
}

export interface NodeResponse {
  id: string;
  label: string;
  in_scope: boolean;
  props: Record<string, unknown>;
  hidden_props: string[];
  edges: NodeEdge[];
}

export type GrantStatus = "active" | "expired" | "revoked";

export interface Grant {
  scope: string;
  store_id: string;
  issued_at: string;
  expires_at: number;
  status: GrantStatus;
  token: string;
  this_store: boolean;
}

export interface Agent {
  name: string;
  fingerprint: string;
  grants: Grant[];
  last_session: { id: string; last: string; steps: number } | null;
}

export interface Budget {
  hops_left: number;
  items_left: number;
  chars_left: number;
}

export interface SessionRow {
  id: string;
  agent: string;
  started: string;
  last: string;
  ended: boolean;
  items: number;
  chars: number;
  hops: number;
  refused: number;
  budget: Budget | null;
  step_count: number;
}

export type StepReason = "OK" | "BUDGET_EXHAUSTED" | "REFUSED";
export type EdgeTriple = [string, string, string];

export interface Step {
  line: number;
  at: string;
  tool: string;
  reason: StepReason | string;
  nodes: string[];
  edges: EdgeTriple[];
  items: number;
  chars: number;
  hops: number;
  error: string | null;
}

export interface Answer {
  answer_id: string;
  text: string;
  cites: string[];
  nodes: { id: string; title: string }[];
  edges: EdgeTriple[];
  created_at: string;
}

export interface SessionDetail extends Omit<SessionRow, "step_count"> {
  steps: Step[];
  answers: Answer[];
}

export type Decision = "ALLOW" | "DENY" | "RESULT";

export interface Receipt {
  line: number;
  at: string;
  agent: string;
  tool: string;
  decision: Decision | string;
  reason: string;
  token_id: string | null;
  session_id: string | null;
  nodes: string[];
  edges: EdgeTriple[];
  items: number;
  chars: number;
  hops: number;
  budget: Budget | null;
  error: string | null;
}

export interface VerifyResponse {
  ok: boolean;
  entries: number;
  first_bad_line: number | null;
}

export interface Range {
  median: number;
  min: number;
  max: number;
}

export interface ArmSummary {
  name: string;
  scope: string;
  runs: Record<string, unknown>[];
  correct?: Range;
  questions?: Range;
  items?: Range;
  chars?: Range;
  input_tokens?: Range;
  hops?: Range;
  seconds?: Range;
  out_of_grant_items?: Range;
  out_of_grant_fields?: Range;
  [measure: string]: unknown;
}

export interface BenchBar {
  checked: boolean;
  c_correct_at_least_a: boolean | null;
  c_items_under_half_of_a: boolean | null;
  c_zero_out_of_grant_items: boolean | null;
  met: boolean | null;
}

export interface QuestionCell {
  correct: number;
  runs: number;
}

export interface BenchSummary {
  set?: string;
  model: string;
  provider: string;
  commit?: string;
  dirty?: boolean;
  runs: number;
  scored_against: string;
  arms: Record<string, ArmSummary>;
  bar: BenchBar;
  by_question: Record<string, { kind: string } & Record<string, QuestionCell | string>>;
  undecided: unknown[];
}

export type BenchResponse =
  | { summary: null }
  | { set: string; summary: BenchSummary; report: string }
  /** A counted world-v2 set: its report is the result. */
  | { set: string; world: "v2"; summary: null; report: string };

export class ApiError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** GET a JSON document from the UI API. Network failures become an ApiError with status 0. */
export async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(withBase(path), { signal, headers: { Accept: "application/json" } });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError("Cannot reach the Edgewise API.", 0);
  }
  if (!res.ok) {
    let message = `The API answered ${res.status}.`;
    try {
      const body = (await res.json()) as { error?: string };
      if (body.error) message = body.error;
    } catch {
      // not JSON; keep the status message
    }
    throw new ApiError(message, res.status);
  }
  try {
    return (await res.json()) as T;
  } catch {
    throw new ApiError("The API sent something that is not JSON.", res.status);
  }
}

/** A stored region: the nodes its rule reaches, and the agents whose grants use it. */
export interface RegionRow {
  id: string;
  scope: string;
  description: string;
  count: number;
  members: string[];
  intact?: boolean;
  agents: { name: string; status: string; token: string }[];
}

/** One region's answer about one node: it sees it (and by which path), or the rule that keeps it out. */
export interface AccessAnswer {
  region: string;
  scope: string;
  agents: { name: string; status: string; token: string }[];
  sees: boolean;
  everything: boolean;
  depth: number | null;
  path: { nodes: string[]; edges: [string, string, string][] } | null;
  why_not: string | null;
  rule: string | null;
  line: string | null;
}

export const api = {
  regions: (signal?: AbortSignal) => getJSON<{ regions: RegionRow[] }>("/api/regions", signal),
  access: (id: string, signal?: AbortSignal) =>
    getJSON<{ id: string; regions: AccessAnswer[] }>(`/api/access/${encodeURIComponent(id)}`, signal),
  schema: (signal?: AbortSignal) => getJSON<SchemaResponse>("/api/schema", signal),
  graph: (scope: string | null, signal?: AbortSignal) =>
    getJSON<GraphResponse>(scope ? `/api/graph?scope=${encodeURIComponent(scope)}` : "/api/graph", signal),
  node: (id: string, scope: string | null, signal?: AbortSignal) =>
    getJSON<NodeResponse>(
      `/api/nodes/${encodeURIComponent(id)}${scope ? `?scope=${encodeURIComponent(scope)}` : ""}`,
      signal,
    ),
  agents: (signal?: AbortSignal) => getJSON<{ agents: Agent[] }>("/api/agents", signal),
  sessions: (signal?: AbortSignal) => getJSON<{ sessions: SessionRow[] }>("/api/sessions", signal),
  session: (id: string, signal?: AbortSignal) =>
    getJSON<SessionDetail>(`/api/sessions/${encodeURIComponent(id)}`, signal),
  receipts: (after: number, signal?: AbortSignal) =>
    getJSON<{ receipts: Receipt[] }>(`/api/receipts?after=${after}`, signal),
  verify: (signal?: AbortSignal) => getJSON<VerifyResponse>("/api/audit/verify", signal),
  bench: (signal?: AbortSignal) => getJSON<BenchResponse>("/api/bench/latest", signal),
};

/** The grant an agent works under on this store: the active one that lasts longest. */
export function activeGrant(agent: Agent): Grant | null {
  const live = agent.grants.filter((g) => g.this_store && g.status === "active");
  live.sort((a, b) => b.expires_at - a.expires_at);
  return live[0] ?? null;
}
