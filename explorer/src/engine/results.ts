// What the walker returns: a port of src/edgewise/results.py. Each interface has the shape of the
// Python model's model_dump(mode="json"), key for key, so the parity test compares them directly.
// An agent never reads these as data: render.ts turns each into the text it reads.

import type { Edge } from "./provenance.ts";
import type { Json } from "./query.ts";
import type { Direction } from "./scope.ts";

export type Way = "out" | "in" | "both";

export interface NodeView {
  id: string;
  label: string;
  /** The visible title properties other than the key, whole (query.nodeTitle). */
  title: string;
  /** The other visible properties, in schema order (query.nodeFields); empty on a title-only view. */
  fields: Record<string, Json>;
}

/** A link seen from the node it was reached from: out leaves that node, in points into it. */
export interface EdgeView {
  type: string;
  direction: Direction;
  node: NodeView;
  /** The goal score, kept for library callers; agents see only the order. */
  score: number | null;
}

export interface PathView {
  nodes: NodeView[];
  edges: Edge[];
}

export interface Budget {
  hops_left: number;
  items_left: number;
  chars_left: number;
}

/** What one call, or a whole question, charged: nodes shown, characters of their lines, hops. */
export interface Spent {
  nodes: number;
  chars: number;
  hops: number;
}

/** What the first result of a question adds: the whole budget, and what the region holds. */
export interface Opening {
  hops: number;
  nodes: number;
  chars: number;
  region: number;
  labels: string[];
  links: [string, Way][];
}

export interface ResultBase {
  session_id: string;
  budget: Budget;
  spent: Spent;
  budget_exhausted: boolean;
  message: string | null;
  opening: Opening | null;
}

export interface FindResult extends ResultBase {
  nodes: NodeView[];
  /** With a goal: the top node's best links for it. */
  neighbors: EdgeView[];
}

export interface WalkResult extends ResultBase {
  node_id: string;
  /** Ranked for a goal, with fields; or every link, titles only. */
  goal: boolean;
  /** How many allowed links the node has; null when no hop was left to look. */
  links: number | null;
  edges: EdgeView[];
  /** Allowed links not shown because of the per-call limit or k. */
  more: number;
}

export interface PathResult extends ResultBase {
  path: PathView | null;
}

export interface AnswerResult extends ResultBase {
  answer_id: string;
  cites: string[];
  /** The walked links that join the cited nodes. */
  path: PathView;
  /** The calls of the question that returned a result, this one included. */
  calls: number;
  /** What the whole question charged. */
  total: Spent;
}

export interface WhyResult {
  answer_id: string;
  session_id: string;
  text: string;
  cites: string[];
  path: PathView;
  message: string | null;
}

export type AnyResult = FindResult | WalkResult | PathResult | AnswerResult | WhyResult;

export function isWhy(r: AnyResult): r is WhyResult {
  return !("budget" in r);
}
export function isAnswer(r: AnyResult): r is AnswerResult {
  return "budget" in r && "answer_id" in r;
}
export function isWalk(r: AnyResult): r is WalkResult {
  return "node_id" in r;
}
export function isFind(r: AnyResult): r is FindResult {
  return "neighbors" in r;
}
