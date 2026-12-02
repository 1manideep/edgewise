// The walker in the page: a port of src/edgewise/walker.py over Relate's WebAssembly build.
//
// Same tools (begin, find, neighbors, next_hop, path, answer, why, end), same checks, same messages,
// same budgets and the same receipts. Two things differ, both because a public page holds nothing
// secret and runs no model:
//   * no embedding model: find and next_hop take the walker's own no-model path (keyword and exact-key
//     search; title words for next_hop), exactly as the Python walker does when the model is missing;
//   * no Ratchet token: the grant is the scope itself, and receipts go to an in-page log chained with
//     SHA-256 the way Ratchet chains its log, marked unsigned.

import { connect, type Edge } from "./provenance.ts";
import { cmp, pyFloatJson, pyLen, pyStrip, sorted, sortedBy, type PyValue } from "./py.ts";
import * as query from "./query.ts";
import type { Json, Props } from "./query.ts";
import { RelateError, type Db } from "./relate.ts";
import type { Schema } from "./schema.ts";
import { pyRepr, type CompiledScope, type Direction, type Limits } from "./scope.ts";
import { ReceiptLog } from "./receipts.ts";

export const RRF_K = 60;
export const MIN_DEPTH = 20;
export const MAX_EXACT_WORDS = 40;
const KEYLIKE = /[\p{L}\p{N}_](?:[\p{L}\p{N}_./:-]*[\p{L}\p{N}_])?/gu;
const KEY_MARK = /[\p{Nd}./:_-]/u;
export const MAX_TEXT_CHARS = 1000;
export const MAX_ANSWER_CHARS = 4000;
export const MAX_CITES = 50;
export const IDLE_SECONDS = 15 * 60;
export const NO_HOPS = "No hops left for this question. Answer with what you have and say what is missing.";
export const MEANING_OFF =
  "Meaning search is off because the local model is not available; these are keyword matches only.";
export const TOOLS = ["begin", "find", "neighbors", "next_hop", "path", "answer", "why", "end"] as const;
export type Tool = (typeof TOOLS)[number];

export class EdgewiseError extends Error {
  override name = "EdgewiseError";
}

// Views and results (the shapes of the Python models' model_dump(mode="json")) -------------------------

export interface NodeView {
  id: string;
  label: string;
  title: string;
  props: Props;
}

export interface EdgeView {
  type: string;
  direction: Direction;
  node: NodeView;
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

interface ResultBase {
  session_id: string;
  budget: Budget;
  budget_exhausted: boolean;
  message: string | null;
}

export interface FindResult extends ResultBase {
  nodes: NodeView[];
}
export interface NeighborsResult extends ResultBase {
  node_id: string;
  edges: EdgeView[];
  more: number;
}
export interface NextHopResult extends ResultBase {
  node_id: string;
  edges: EdgeView[];
}
export interface PathResult extends ResultBase {
  path: PathView | null;
}
export interface AnswerResult extends ResultBase {
  answer_id: string;
  path: PathView;
}
export interface WhyResult {
  answer_id: string;
  text: string;
  cites: string[];
  path: PathView;
  message: string | null;
}
export interface SessionSummary {
  session_id: string;
  question: string;
  steps: number;
  items: number;
  chars: number;
  hops: number;
  receipts: number;
  seconds: number;
}

export interface Step {
  tool: string;
  nodes: string[];
  edges: Edge[];
  items: number;
  chars: number;
  hops: number;
  budget_exhausted: boolean;
  at: number;
}

export class Session {
  readonly id: string;
  readonly question: string;
  readonly limits: Limits;
  readonly started_at: number;
  last_active: number;
  hops_used = 0;
  items_used = 0;
  chars_used = 0;
  receipts = 0;
  readonly seen = new Set<string>();
  readonly steps: Step[] = [];

  constructor(id: string, question: string, limits: Limits, now: number) {
    this.id = id;
    this.question = question;
    this.limits = limits;
    this.started_at = now;
    this.last_active = now;
  }

  get hops_left(): number {
    return Math.max(0, this.limits.max_hops_per_session - this.hops_used);
  }
  get items_left(): number {
    return Math.max(0, this.limits.max_items_per_session - this.items_used);
  }
  get chars_left(): number {
    return Math.max(0, this.limits.max_chars_per_session - this.chars_used);
  }
  get budget(): Budget {
    return { hops_left: this.hops_left, items_left: this.items_left, chars_left: this.chars_left };
  }
}

export interface AnswerRecord {
  answer_id: string;
  session_id: string;
  agent: string;
  store_id: string;
  scope_id: string;
  text: string;
  cites: string[];
  nodes: string[];
  edges: Edge[];
  created_at: string;
}

// Ranking ----------------------------------------------------------------------------------------------

/** Ids by score, best first; ties by id so results are deterministic. */
export function ranked(scores: Map<string, number>): string[] {
  return sortedBy(scores.keys(), (i) => [-(scores.get(i) as number), i]);
}

/** Reciprocal rank fusion: each list adds 1 / (k + rank) for rank 1, 2, ... */
export function rrf(lists: readonly (readonly string[])[], k = RRF_K): [string, number][] {
  const fused = new Map<string, number>();
  for (const items of lists) {
    items.forEach((nodeId, i) => fused.set(nodeId, (fused.get(nodeId) ?? 0) + 1 / (k + i + 1)));
  }
  return ranked(fused).map((i) => [i, fused.get(i) as number]);
}

/** Python's round(x, n): round half to even on the exact binary value. */
export function pyRound(x: number, n: number): number {
  if (!Number.isFinite(x) || x === 0) return x;
  const buf = new DataView(new ArrayBuffer(8));
  buf.setFloat64(0, Math.abs(x));
  const hi = buf.getUint32(0);
  const lo = buf.getUint32(4);
  const biased = (hi >>> 20) & 0x7ff;
  let mant = (BigInt(hi & 0xfffff) << 32n) | BigInt(lo);
  let exp: number;
  if (biased === 0) exp = -1074;
  else {
    mant |= 1n << 52n;
    exp = biased - 1075;
  }
  if (exp >= 0) return x; // an integer already
  const num = mant * 10n ** BigInt(n);
  const den = 1n << BigInt(-exp);
  let q = num / den;
  const r2 = (num % den) * 2n;
  if (r2 > den || (r2 === den && q % 2n === 1n)) q += 1n;
  const value = Number(`${q}e-${n}`);
  return x < 0 ? -value : value;
}

// Budget cost: the length of a pydantic model_dump_json() --------------------------------------------

function propJson(value: Json, kind: string | undefined): string {
  if (typeof value === "number" && kind === "float") return pyFloatJson(value);
  return JSON.stringify(value);
}

export function nodeViewJson(v: NodeView, schema: Schema): string {
  const kinds = schema.label(v.label).properties;
  const props = Object.entries(v.props)
    .map(([k, val]) => `${JSON.stringify(k)}:${propJson(val, kinds[k])}`)
    .join(",");
  return `{"id":${JSON.stringify(v.id)},"label":${JSON.stringify(v.label)},"title":${JSON.stringify(v.title)},"props":{${props}}}`;
}

export function edgeViewJson(e: EdgeView, schema: Schema): string {
  const score = e.score === null ? "null" : pyFloatJson(e.score);
  return `{"type":${JSON.stringify(e.type)},"direction":${JSON.stringify(e.direction)},"node":${nodeViewJson(e.node, schema)},"score":${score}}`;
}

// The page's gate: the grant is the scope; every call leaves a receipt ---------------------------------

export interface Grant {
  agent: string;
  scope: CompiledScope;
  store_id: string;
}

function randomHex(bytes: number): string {
  const b = new Uint8Array(bytes);
  globalThis.crypto.getRandomValues(b);
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}

function checkText(text: unknown, empty: string): asserts text is string {
  if (typeof text !== "string" || !pyStrip(text)) throw new EdgewiseError(empty);
  if (pyLen(text) > MAX_TEXT_CHARS) {
    throw new EdgewiseError(`The text is too long; keep it under ${MAX_TEXT_CHARS} characters.`);
  }
}


function edgeOf(here: string, e: EdgeView): Edge {
  return e.direction === "out" ? [here, e.type, e.node.id] : [e.node.id, e.type, here];
}

function keepBest(best: Map<string, number>, rows: Iterable<Record<string, Json>>): void {
  for (const row of rows) {
    const nodeId = String(row.id);
    const score = Number(row.score);
    if (score > (best.get(nodeId) ?? Number.NEGATIVE_INFINITY)) best.set(nodeId, score);
  }
}

export interface WalkerOptions {
  clock?: () => number;
  log?: ReceiptLog;
  now?: () => string;
}

export class Walker {
  readonly db: Db;
  readonly schema: Schema;
  readonly grant: Grant;
  readonly scope: CompiledScope;
  readonly log: ReceiptLog;
  readonly answers = new Map<string, AnswerRecord>();
  private readonly clock: () => number;
  private readonly now: () => string;
  private readonly sessions = new Map<string, Session>();

  constructor(db: Db, schema: Schema, grant: Grant, options: WalkerOptions = {}) {
    this.db = db;
    this.schema = schema;
    this.grant = grant;
    this.scope = grant.scope;
    this.clock = options.clock ?? (() => performance.now() / 1000);
    this.now = options.now ?? (() => new Date().toISOString().replace(/\.\d{3}Z$/, "+00:00"));
    this.log = options.log ?? new ReceiptLog(`browser://${grant.agent}`, `edgewise://${grant.store_id}`);
  }

  // The gate -------------------------------------------------------------------------------------------

  private authorize(tool: Tool): void {
    // The page's grant covers exactly the walker's tools, like the Python grant's tool caveat.
    if (!TOOLS.includes(tool)) throw new EdgewiseError("this grant does not cover that call");
  }

  private receipt(tool: Tool, session: Session | null, step: Step | null, error: string | null): void {
    const body: Record<string, unknown> = { session_id: session ? session.id : null };
    if (step !== null) {
      Object.assign(body, {
        nodes: step.nodes,
        edges: step.edges.map((e) => [...e]),
        items: step.items,
        chars: step.chars,
        hops: step.hops,
      });
    }
    if (session !== null) {
      body.budget = session.budget;
      session.receipts += 1;
    }
    if (error !== null) body.error = error;
    const reason = error ? "REFUSED" : step && step.budget_exhausted ? "BUDGET_EXHAUSTED" : "OK";
    this.log.append(tool, body, reason);
  }

  private run<R>(tool: Tool, sid: string, work: (s: Session) => R): R {
    this.authorize(tool);
    let session: Session | null = null;
    let result: R;
    try {
      session = this.session(sid);
      result = work(session);
    } catch (e) {
      if (e instanceof EdgewiseError) this.receipt(tool, session, null, e.message);
      throw e;
    }
    this.receipt(tool, session, session.steps[session.steps.length - 1] ?? null, null);
    return result;
  }

  // Sessions -------------------------------------------------------------------------------------------

  begin(question: string): Session {
    this.authorize("begin");
    if (typeof question !== "string" || !pyStrip(question)) throw new EdgewiseError("Say what the question is when you begin.");
    if (pyLen(question) > MAX_TEXT_CHARS) {
      throw new EdgewiseError(`The question is too long; keep it under ${MAX_TEXT_CHARS} characters.`);
    }
    const now = this.clock();
    const session = new Session(randomHex(8), pyStrip(question), this.scope.limits, now);
    this.sessions.set(session.id, session);
    this.receipt("begin", session, null, null);
    return session;
  }

  session(sid: string): Session {
    const found = typeof sid === "string" ? this.sessions.get(sid) : undefined;
    if (found === undefined) throw new EdgewiseError("Unknown session. Call begin first.");
    const now = this.clock();
    if (now - found.last_active > IDLE_SECONDS) {
      this.sessions.delete(found.id);
      throw new EdgewiseError("This session timed out after 15 minutes idle. Call begin again.");
    }
    found.last_active = now;
    return found;
  }

  /** A session's state for display, without touching its idle timer (no Python counterpart). */
  peek(sid: string): Session | undefined {
    return this.sessions.get(sid);
  }

  end(sid: string): SessionSummary {
    this.authorize("end");
    const s = this.session(sid);
    this.sessions.delete(s.id);
    s.receipts += 1;
    const summary: SessionSummary = {
      session_id: s.id,
      question: s.question,
      steps: s.steps.length,
      items: s.items_used,
      chars: s.chars_used,
      hops: s.hops_used,
      receipts: s.receipts,
      seconds: Math.round((this.clock() - s.started_at) * 1000) / 1000,
    };
    const { question: _q, ...rest } = summary;
    this.log.append("end", { session_id: s.id, summary: rest }, "OK");
    return summary;
  }

  // Budget ---------------------------------------------------------------------------------------------

  private fit<V extends NodeView | EdgeView>(s: Session, views: V[], json: (v: V) => string): [V[], number] {
    const kept: V[] = [];
    for (const view of views) {
      const cost = pyLen(json(view));
      if (s.items_left < 1 || cost > s.chars_left) break;
      kept.push(view);
      s.items_used += 1;
      s.chars_used += cost;
    }
    return [kept, views.length - kept.length];
  }

  private fitNodes(s: Session, views: NodeView[]): [NodeView[], number] {
    return this.fit(s, views, (v) => nodeViewJson(v, this.schema));
  }

  private fitEdges(s: Session, views: EdgeView[]): [EdgeView[], number] {
    return this.fit(s, views, (v) => edgeViewJson(v, this.schema));
  }

  private record(
    s: Session,
    tool: string,
    nodes: readonly string[],
    edges: readonly Edge[],
    cost: [number, number, number],
    exhausted: boolean,
  ): void {
    const [items, chars, hops] = cost;
    for (const n of nodes) s.seen.add(n);
    s.steps.push({ tool, nodes: [...nodes], edges: [...edges], items, chars, hops, budget_exhausted: exhausted, at: this.clock() });
  }

  private static dropped(dropped: number): string | null {
    if (!dropped) return null;
    return (
      `Budget reached: ${dropped} more result${dropped !== 1 ? "s" : ""} not returned. ` +
      "Answer with what you have and say what is missing."
    );
  }

  // find -----------------------------------------------------------------------------------------------

  find(sid: string, text: string, labels: string[] | null = null, k = 5): FindResult {
    return this.run("find", sid, (s) => this._find(s, text, labels, k));
  }

  private _find(s: Session, text: string, labels: string[] | null, k: number): FindResult {
    checkText(text, "Give some text to search for.");
    this.checkK(k);
    const wanted = this.labels(labels);
    const depth = Math.max(MIN_DEPTH, 4 * k);
    const terms = query.keywordTerms(text);

    const keywordBest = new Map<string, number>();
    // No model in the page: the first label with a vector index turns meaning search off, as the
    // Python walker does when embed_query raises EmbedderUnavailable.
    let meaningOff = false;
    for (const label of wanted) {
      if (!meaningOff && this.scope.vectorSources(label).length > 0) meaningOff = true;
      if (terms.length) {
        for (const prop of this.scope.searchProps(label)) keepBest(keywordBest, this.keyword(label, prop, terms, depth));
      }
    }

    const fused = rrf([[], ranked(keywordBest)]).map(([id]) => id);
    const exact = this.exact(text, wanted);
    const top = [...exact, ...fused.filter((i) => !exact.includes(i))].slice(0, k);
    const views = this.views(top, true);
    const items0 = s.items_used;
    const chars0 = s.chars_used;
    const [kept, dropped] = this.fitNodes(
      s,
      top.map((i) => views.get(i) as NodeView),
    );
    this.record(s, "find", kept.map((v) => v.id), [], [s.items_used - items0, s.chars_used - chars0, 0], dropped > 0);
    const notes: string[] = meaningOff ? [MEANING_OFF] : [];
    if (dropped) notes.push(String(Walker.dropped(dropped)));
    return {
      session_id: s.id,
      budget: s.budget,
      budget_exhausted: dropped > 0,
      message: notes.join(" ") || null,
      nodes: kept,
    };
  }

  /** Ids of nodes, among ``labels``, whose key appears in ``text`` as a whole word. */
  private exact(text: string, labels: readonly string[]): string[] {
    const words: string[] = [];
    const keylike = (text.normalize("NFKC").match(KEYLIKE) ?? []).filter((w) => KEY_MARK.test(w));
    for (const word of keylike.slice(0, MAX_EXACT_WORDS)) {
      for (const variant of [word, word.toUpperCase(), word.toLowerCase()]) {
        if (!words.includes(variant)) words.push(variant);
      }
    }
    if (!words.length) return [];
    const lowered = text.toLowerCase();
    const found = new Map<string, number>();
    for (const label of labels) {
      const key = this.scope.schema.label(label).key;
      const rows = this.db.run(`MATCH (n:${label}) WHERE n.${key} IN $words RETURN n._id AS id, n.${key} AS key`, { words });
      for (const r of rows) {
        const at = lowered.indexOf(String(r.key).toLowerCase());
        found.set(String(r.id), at < 0 ? -1 : pyLen(lowered.slice(0, at)));
      }
    }
    return sortedBy(found.keys(), (i) => [found.get(i) as number, i]);
  }

  private keyword(label: string, prop: string, terms: string[], depth: number): Record<string, Json>[] {
    const cypher = query.fulltextSearch(this.scope, label, prop);
    try {
      return this.db.run(cypher, { q: query.keywordQuery(terms), k: depth });
    } catch (e) {
      if (!(e instanceof RelateError)) throw e;
      // A term Relate's query parser still rejects: keep the terms that parse on their own.
      const usable: string[] = [];
      for (const term of terms) {
        try {
          this.db.run(cypher, { q: query.keywordQuery([term]), k: 1 });
          usable.push(term);
        } catch (inner) {
          if (!(inner instanceof RelateError)) throw inner;
        }
      }
      if (!usable.length) return [];
      return this.db.run(cypher, { q: query.keywordQuery(usable), k: depth });
    }
  }

  // neighbors ------------------------------------------------------------------------------------------

  neighbors(sid: string, nodeId: string, types: string[] | null = null): NeighborsResult {
    return this.run("neighbors", sid, (s) => this._neighbors(s, nodeId, types));
  }

  private _neighbors(s: Session, nodeId: string, types: string[] | null): NeighborsResult {
    const here = this.seenLabel(s, nodeId);
    const wanted = this.types(types);
    if (s.hops_left < 1) {
      this.record(s, "neighbors", [], [], [0, 0, 0], true);
      return { session_id: s.id, budget: s.budget, budget_exhausted: true, message: NO_HOPS, node_id: nodeId, edges: [], more: 0 };
    }
    const edges = this.edges(here, nodeId, wanted);
    const cap = this.scope.limits.max_items_per_call;
    const more = Math.max(0, edges.length - cap);
    const shown = edges.slice(0, cap);
    const views = this.views(
      shown.map(([, , other]) => other),
      false,
    );
    s.hops_used += 1;
    const items0 = s.items_used;
    const chars0 = s.chars_used;
    const [kept, dropped] = this.fitEdges(
      s,
      shown.map(([t, d, o]) => ({ type: t, direction: d, node: views.get(o) as NodeView, score: null })),
    );
    this.record(
      s,
      "neighbors",
      kept.map((e) => e.node.id),
      kept.map((e) => edgeOf(nodeId, e)),
      [s.items_used - items0, s.chars_used - chars0, 1],
      dropped > 0,
    );
    const notes = more ? [`${more} more edge${more !== 1 ? "s" : ""} not shown; pass types to narrow the list.`] : [];
    if (dropped) notes.push(String(Walker.dropped(dropped)));
    return {
      session_id: s.id,
      budget: s.budget,
      budget_exhausted: dropped > 0,
      message: notes.join(" ") || null,
      node_id: nodeId,
      edges: kept,
      more,
    };
  }

  private edges(here: string, nodeId: string, wanted: Set<string>): [string, Direction, string][] {
    const outTypes = this.scope.types("out").filter((t) => wanted.has(t));
    const inTypes = this.scope.types("in").filter((t) => wanted.has(t));
    const rows = this.db.run(query.neighborEdges(this.scope, here), {
      id: nodeId,
      out_types: outTypes,
      in_types: inTypes,
      labels: sorted(this.scope.labels),
    });
    const found = new Map<string, [string, Direction, string]>();
    for (const row of rows) {
      const direction: Direction = row.out ? "out" : "in";
      const there = this.schema.labelOf(String(row.id));
      if (there === null || !(row.labels as string[]).includes(there)) continue;
      if (this.scope.edgeOk(String(row.type), direction, here, there)) {
        const e: [string, Direction, string] = [String(row.type), direction, String(row.id)];
        found.set(JSON.stringify(e), e);
      }
    }
    return sorted([...found.values()]) as [string, Direction, string][];
  }

  // next_hop -------------------------------------------------------------------------------------------

  nextHop(sid: string, nodeId: string, goal: string, k = 5): NextHopResult {
    return this.run("next_hop", sid, (s) => this._nextHop(s, nodeId, goal, k));
  }

  private _nextHop(s: Session, nodeId: string, goal: string, k: number): NextHopResult {
    const here = this.seenLabel(s, nodeId);
    checkText(goal, "Say what you are looking for in goal.");
    this.checkK(k);
    if (s.hops_left < 1) {
      this.record(s, "next_hop", [], [], [0, 0, 0], true);
      return { session_id: s.id, budget: s.budget, budget_exhausted: true, message: NO_HOPS, node_id: nodeId, edges: [] };
    }
    const edges = this.edges(here, nodeId, this.scope.allTypes);
    const scores = this.goalScores(goal, sorted(new Set(edges.map(([, , o]) => o))));
    const top = sortedBy(edges, (e) => [-(scores.get(e[2]) as number), e as PyValue[]]).slice(0, k);
    const views = this.views(
      top.map(([, , o]) => o),
      true,
    );
    s.hops_used += 1;
    const items0 = s.items_used;
    const chars0 = s.chars_used;
    const [kept, dropped] = this.fitEdges(
      s,
      top.map(([t, d, o]) => ({ type: t, direction: d, node: views.get(o) as NodeView, score: pyRound(scores.get(o) as number, 4) })),
    );
    this.record(
      s,
      "next_hop",
      kept.map((e) => e.node.id),
      kept.map((e) => edgeOf(nodeId, e)),
      [s.items_used - items0, s.chars_used - chars0, 1],
      dropped > 0,
    );
    return { session_id: s.id, budget: s.budget, budget_exhausted: dropped > 0, message: Walker.dropped(dropped), node_id: nodeId, edges: kept };
  }

  /** Without the model: the share of the goal's words found in each neighbor's visible title. */
  private goalScores(goal: string, ids: string[]): Map<string, number> {
    if (!ids.length) return new Map();
    const wanted = new Set(query.keywordTerms(goal));
    const titles = this.views(ids, false);
    const out = new Map<string, number>();
    for (const i of ids) {
      const words = new Set(query.keywordTerms((titles.get(i) as NodeView).title));
      let hits = 0;
      for (const w of wanted) if (words.has(w)) hits++;
      out.set(i, hits / Math.max(1, wanted.size));
    }
    return out;
  }

  // path -----------------------------------------------------------------------------------------------

  path(sid: string, fromId: string, toId: string, maxHops = 4): PathResult {
    return this.run("path", sid, (s) => this._path(s, fromId, toId, maxHops));
  }

  private _path(s: Session, fromId: string, toId: string, maxHops: number): PathResult {
    const a = this.seenLabel(s, fromId);
    const b = this.seenLabel(s, toId);
    if (fromId === toId) throw new EdgewiseError("from_id and to_id are the same node.");
    const limit = Math.max(1, this.scope.limits.max_hops_per_session);
    if (!Number.isInteger(maxHops) || maxHops < 1 || maxHops > limit) {
      throw new EdgewiseError(`max_hops must be a whole number from 1 to ${limit}.`);
    }
    const bound = Math.min(maxHops, s.hops_left);
    if (bound < 1) {
      this.record(s, "path", [], [], [0, 0, 0], true);
      return { session_id: s.id, budget: s.budget, budget_exhausted: true, message: NO_HOPS, path: null };
    }
    const rows = this.db.run(query.shortestPaths(this.scope, a, b, bound), {
      a: fromId,
      b: toId,
      out_types: this.scope.types("out"),
      in_types: this.scope.types("in"),
      labels: sorted(this.scope.labels),
    });
    const candidates: [number, string[], Edge[]][] = [];
    for (const row of rows) {
      const nodes = (row.nodes as Json[]).map(String);
      const edges = (row.edges as Json[][]).map((e) => [String(e[0]), String(e[1]), String(e[2])] as Edge);
      if (this.pathOk(nodes, edges)) candidates.push([edges.length, nodes, edges]);
    }
    if (!candidates.length) {
      this.record(s, "path", [], [], [0, 0, 0], false);
      const note = bound < maxHops ? " The hop budget limited the search." : "";
      return { session_id: s.id, budget: s.budget, budget_exhausted: false, message: `No allowed path within ${bound} hops.${note}`, path: null };
    }
    const best = candidates.reduce((m, c) => (cmp(c as unknown as PyValue, m as unknown as PyValue) < 0 ? c : m));
    const [, nodes, edges] = best;
    const views = this.views(nodes, false);
    const ordered = nodes.map((n) => views.get(n) as NodeView);
    const items = ordered.length;
    const chars = ordered.reduce((sum, v) => sum + pyLen(nodeViewJson(v, this.schema)), 0);
    if (items > s.items_left || chars > s.chars_left) {
      this.record(s, "path", [], [], [0, 0, 0], true);
      return {
        session_id: s.id,
        budget: s.budget,
        budget_exhausted: true,
        message:
          `Budget reached: the path has ${items} nodes, which do not fit in what is left. ` +
          "Answer with what you have and say what is missing.",
        path: null,
      };
    }
    s.hops_used += edges.length;
    s.items_used += items;
    s.chars_used += chars;
    this.record(s, "path", nodes, edges, [items, chars, edges.length], false);
    return { session_id: s.id, budget: s.budget, budget_exhausted: false, message: null, path: { nodes: ordered, edges } };
  }

  /** Check every step of a path against the scope again, independently of the query. */
  private pathOk(nodes: string[], edges: Edge[]): boolean {
    if (nodes.length !== edges.length + 1) return false;
    for (let i = 0; i < edges.length; i++) {
      const [start, rel, end] = edges[i] as Edge;
      const here = nodes[i] as string;
      const there = nodes[i + 1] as string;
      const pair = new Set([start, end]);
      if (pair.size !== new Set([here, there]).size || !pair.has(here) || !pair.has(there)) return false;
      const direction: Direction = start === here ? "out" : "in";
      const lh = this.schema.labelOf(here);
      const lt = this.schema.labelOf(there);
      if (lh === null || lt === null || !this.scope.edgeOk(rel, direction, lh, lt)) return false;
    }
    return true;
  }

  // answer and why -------------------------------------------------------------------------------------

  answer(sid: string, text: string, cites: string[]): AnswerResult {
    return this.run("answer", sid, (s) => this._answer(s, text, cites));
  }

  private _answer(s: Session, text: string, cites: string[]): AnswerResult {
    if (typeof text !== "string" || !pyStrip(text)) throw new EdgewiseError("Write the answer in text.");
    if (pyLen(text) > MAX_ANSWER_CHARS) {
      throw new EdgewiseError(`The answer is too long; keep it under ${MAX_ANSWER_CHARS} characters.`);
    }
    if (!Array.isArray(cites) || cites.length > MAX_CITES) {
      throw new EdgewiseError(`cites must be a list of at most ${MAX_CITES} node ids.`);
    }
    const ordered: string[] = [];
    for (const nodeId of cites) {
      if (typeof nodeId !== "string" || !s.seen.has(nodeId)) {
        throw new EdgewiseError(`You can only cite ids returned in this session; ${pyRepr(String(nodeId))} was not.`);
      }
      if (!ordered.includes(nodeId)) ordered.push(nodeId);
    }
    const walked = s.steps.flatMap((step) => step.edges);
    const [nodes, edges] = connect(ordered, walked);
    const record: AnswerRecord = {
      answer_id: randomHex(8),
      session_id: s.id,
      agent: this.grant.agent,
      store_id: this.grant.store_id,
      scope_id: this.scope.id,
      text: pyStrip(text),
      cites: ordered,
      nodes,
      edges,
      created_at: this.now(),
    };
    this.answers.set(record.answer_id, record);
    const views = this.views(nodes, false);
    this.record(s, "answer", nodes, edges, [0, 0, 0], false);
    return {
      session_id: s.id,
      budget: s.budget,
      budget_exhausted: false,
      message: ordered.length ? null : "No ids cited: this answer rests on nothing Edgewise returned.",
      answer_id: record.answer_id,
      path: { nodes: nodes.map((n) => views.get(n) as NodeView), edges },
    };
  }

  /** The path behind an earlier answer, checked again against the store and this grant's scope. */
  why(answerId: string): WhyResult {
    this.authorize("why");
    const record = this.answers.get(answerId);
    if (
      record === undefined ||
      record.agent !== this.grant.agent ||
      record.scope_id !== this.scope.id ||
      record.store_id !== this.grant.store_id
    ) {
      this.log.append("why", { session_id: null, error: "unknown answer" }, "REFUSED");
      throw new EdgewiseError(`Unknown answer id ${pyRepr(String(answerId))}.`);
    }
    const holding: Edge[] = [];
    for (const [a, rel, b] of record.edges) {
      const la = this.schema.labelOf(a);
      const lb = this.schema.labelOf(b);
      if (la === null || lb === null) continue;
      if (!(this.scope.edgeOk(rel, "out", la, lb) || this.scope.edgeOk(rel, "in", lb, la))) continue;
      const found = this.db.run(query.edgeExists(this.scope, rel, la, lb), { a, b });
      if (found.length && Number(found[0]?.n) > 0) holding.push([a, rel, b]);
    }
    const visible = record.nodes.filter((n) => {
      const lab = this.schema.labelOf(n);
      return lab !== null && this.scope.labels.has(lab);
    });
    const views = this.views(visible, false);
    const nodes = visible.filter((n) => views.has(n));
    const lost = record.edges.length - holding.length + record.nodes.length - nodes.length;
    const message = lost ? `${lost} part${lost !== 1 ? "s" : ""} of this path no longer hold.` : null;
    this.log.append("why", { session_id: record.session_id, nodes, edges: holding.map((e) => [...e]) }, "OK");
    return {
      answer_id: record.answer_id,
      text: record.text,
      cites: record.cites,
      path: { nodes: nodes.map((n) => views.get(n) as NodeView), edges: holding },
      message,
    };
  }

  // Helpers --------------------------------------------------------------------------------------------

  private checkK(k: number): void {
    const limit = this.scope.limits.max_items_per_call;
    if (!Number.isInteger(k) || k < 1 || k > limit) throw new EdgewiseError(`k must be a whole number from 1 to ${limit}.`);
  }

  private labels(labels: string[] | null): string[] {
    if (labels === null) return sorted(this.scope.labels);
    if (!Array.isArray(labels)) throw new EdgewiseError("labels must be a list of label names.");
    const out: string[] = [];
    for (const name of labels) {
      if (typeof name !== "string" || !this.scope.labels.has(name)) throw new EdgewiseError(`Unknown label ${pyRepr(String(name))}.`);
      if (!out.includes(name)) out.push(name);
    }
    if (!out.length) throw new EdgewiseError("labels is empty; leave it out to search every label.");
    return sorted(out);
  }

  private types(types: string[] | null): Set<string> {
    if (types === null) return this.scope.allTypes;
    if (!Array.isArray(types)) throw new EdgewiseError("types must be a list of relationship types.");
    const all = this.scope.allTypes;
    for (const name of types) {
      if (typeof name !== "string" || !all.has(name)) throw new EdgewiseError(`Unknown relationship type ${pyRepr(String(name))}.`);
    }
    return new Set(types);
  }

  private seenLabel(s: Session, nodeId: string): string {
    const label = typeof nodeId === "string" ? this.schema.labelOf(nodeId) : null;
    if (!s.seen.has(nodeId) || label === null || !this.scope.labels.has(label)) {
      throw new EdgewiseError(`Unknown node id ${pyRepr(String(nodeId))}. Use an id returned earlier in this session.`);
    }
    return label;
  }

  private views(ids: Iterable<string>, full: boolean): Map<string, NodeView> {
    const byLabel = new Map<string, string[]>();
    for (const nodeId of ids) {
      const label = this.schema.labelOf(nodeId);
      if (label === null || !this.scope.labels.has(label)) throw new Error(`walker produced an id outside the scope: ${nodeId}`);
      byLabel.set(label, [...(byLabel.get(label) ?? []), nodeId]);
    }
    const views = new Map<string, NodeView>();
    for (const [label, labelIds] of byLabel) {
      const names = full ? this.scope.visibleProps(label) : this.scope.titleProps(label);
      const rows = this.db.run(query.fetchProps(this.scope, label, names), { ids: labelIds });
      for (const row of rows) {
        const raw = row.props as Props;
        const nodeId = String(row.id);
        views.set(nodeId, {
          id: nodeId,
          label,
          title: query.titleLine(this.scope, label, raw, nodeId),
          props: full ? query.project(this.scope, label, raw) : {},
        });
      }
    }
    return views;
  }
}
