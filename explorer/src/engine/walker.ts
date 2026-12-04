// The walker in the page: a port of src/edgewise/walker.py (protocol v2) over Relate's WebAssembly build.
//
// Same five tools (find, walk, path, answer, why), same checks, same messages, same budgets, the same
// text an agent reads (render.ts) and the same receipts. A question starts with its first call and ends
// with answer; there is no begin or end. The grant's region is enforced twice, by checks that share no
// code: every template that reads the store joins the region's SEES links (query.ts), and every id a
// query returns is checked again here against the member set loaded at open. Search runs on the region
// index (region-index.ts), filled through both, so no score counts a node outside the region. Two
// things differ from Python, both because a public page holds nothing secret and runs no model:
//   * no embedding model: find and walk take the walker's own no-model path (keyword and exact-key
//     search; title words for a goal), exactly as the Python walker does when the model is missing;
//   * no Ratchet token: the grant is the scope itself, and receipts go to an in-page log chained with
//     SHA-256 the way Ratchet chains its log, marked unsigned.

import { connect, type Edge } from "./provenance.ts";
import { pyLen, pyStrip, sorted, sortedBy, type PyValue } from "./py.ts";
import * as query from "./query.ts";
import type { Props } from "./query.ts";
import { ReceiptLog } from "./receipts.ts";
import { RegionIndex } from "./region-index.ts";
import { ensure, openRegion, RegionError, type Region } from "./regions.ts";
import { RelateError, type Db, type Row } from "./relate.ts";
import { count, linkLine, nodeLine, pathLines } from "./render.ts";
import { expander, shortest } from "./shortest.ts";
import type {
  AnswerResult,
  Budget,
  EdgeView,
  FindResult,
  NodeView,
  Opening,
  PathResult,
  PathView,
  ResultBase,
  Spent,
  WalkResult,
  Way,
  WhyResult,
} from "./results.ts";
import type { Schema } from "./schema.ts";
import { pyRepr, type CompiledScope, type Direction, type Limits } from "./scope.ts";

export type * from "./results.ts";

export const RRF_K = 60;
export const MIN_DEPTH = 20;
export const MAX_EXACT_WORDS = 40;
// A word that may be a key: letters and digits joined by - . / : or _, with a digit or a joiner in it.
const KEYLIKE = /[\p{L}\p{N}_](?:[\p{L}\p{N}_./:-]*[\p{L}\p{N}_])?/gu;
const KEY_MARK = /[\p{Nd}./:_-]/u;
export const MAX_TEXT_CHARS = 1000;
export const MAX_ANSWER_CHARS = 4000;
export const MAX_CITES = 50;
export const FIND_K = 5;
export const WALK_K = 5;
/** Links of the top node that find adds when it has a goal. */
export const FIND_LINKS = 3;
export const IDLE_SECONDS = 15 * 60;
/** Open questions per walker; past this, a new question first forgets idle ones. */
export const MAX_OPEN_QUESTIONS = 256;
export const NO_HOPS = "No hops left for this question. Answer with what you have and say what is missing.";
export const NO_HOPS_FOR_LINKS = "No hops left, so the top node's links are not shown.";
export const NOTHING_MATCHED = "Nothing matched.";
export const MEANING_OFF =
  "Meaning search is off because the local model is not available; these are keyword matches only.";
export const TOOLS = ["find", "walk", "path", "answer", "why"] as const;
export type Tool = (typeof TOOLS)[number];

export class EdgewiseError extends Error {
  override name = "EdgewiseError";
}

/** One call that returned a result: what it showed, and what it charged. */
export interface Step {
  tool: string;
  nodes: string[];
  edges: Edge[];
  items: number;
  chars: number;
  hops: number;
  budget_exhausted: boolean;
  at: number;
  answer_id: string | null;
}

/** One question: its budget, the ids it has returned, and its calls. */
export class Session {
  readonly id: string;
  /** Kept for the caller that started it; never logged. */
  readonly question: string | null;
  readonly client: string;
  readonly limits: Limits;
  readonly started_at: number;
  last_active: number;
  hops_used = 0;
  items_used = 0;
  chars_used = 0;
  /** A result has stated the budget and the region. */
  announced = false;
  ended = false;
  readonly seen = new Set<string>();
  readonly steps: Step[] = [];

  constructor(id: string, question: string | null, client: string, limits: Limits, now: number) {
    this.id = id;
    this.question = question;
    this.client = client;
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

// The page's gate: the grant is the scope; every call leaves a receipt ---------------------------------

export interface Grant {
  agent: string;
  scope: CompiledScope;
  store_id: string;
}

/** Which question a call belongs to: a session id, or none to join the client's open question. */
export interface Asked {
  session?: string | null;
  client?: string;
}
export interface FindOptions extends Asked {
  goal?: string | null;
  labels?: string[] | null;
  k?: number | null;
}
export interface WalkOptions extends Asked {
  goal?: string | null;
  types?: string[] | null;
  k?: number | null;
}
export interface PathOptions extends Asked {
  max_hops?: number;
  types?: string[] | null;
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

function keepBest(best: Map<string, number>, rows: Iterable<Row>): void {
  for (const row of rows) {
    const nodeId = String(row.id);
    const score = Number(row.score);
    if (score > (best.get(nodeId) ?? Number.NEGATIVE_INFINITY)) best.set(nodeId, score);
  }
}

/** The returned id a cite names: the id as written, or the one returned id whose key (the part after
 * the first colon) the cite is. Anything else gets the one refusal, so it says nothing about whether a
 * node is missing, hidden or just not returned yet. */
export function citedId(s: Pick<Session, "seen">, cited: unknown): string {
  if (typeof cited === "string") {
    if (s.seen.has(cited)) return cited;
    // Python's id.partition(":")[2]: the key, or "" for an id without a colon.
    const keyOf = (i: string): string => (i.includes(":") ? i.slice(i.indexOf(":") + 1) : "");
    const keyed = sorted([...s.seen].filter((i) => keyOf(i) === cited));
    if (keyed.length === 1) return keyed[0] as string;
    if (keyed.length) {
      throw new EdgewiseError(
        `${pyRepr(cited)} is the key of ${keyed.length} ids returned in this session (${keyed.join(", ")}); cite one of them in full.`,
      );
    }
  }
  throw new EdgewiseError(`You can only cite ids returned in this session; ${pyRepr(String(cited))} was not.`);
}

// Link types a goal names ------------------------------------------------------------------------------

/** Words that join a link type's name but say nothing about it: ASSIGNED_TO, IN_PROJECT, DECIDED_BY. */
const JOINERS = new Set(["by", "in", "of", "to"]);
/** Nouns of a type's verb that the suffix rule cannot reach: "the decision on QRY-7" is DECIDED_IN. */
const NOUNS = new Map([
  ["decision", "decid"],
  ["citation", "cit"],
]);
const WORD = /[A-Za-z]+/g;
/** Quoted text is a name (a ticket's title), not words about links. */
const QUOTED = /"[^"]*"|\u201c[^\u201d]*\u201d/g;

/** A word cut to the stem link type names are matched on: blocks, blocked, blocker and blocking are
 * all block. ASCII letters, lower case; a plural s goes, then one of ing, ed, er, ee or e, each only
 * when three letters stay. */
export function stem(word: string): string {
  let w = word.toLowerCase();
  if (w.length > 3 && w.endsWith("s") && !w.endsWith("ss")) w = w.slice(0, -1);
  const noun = NOUNS.get(w);
  if (noun !== undefined) return noun;
  for (const suffix of ["ing", "ed", "er", "ee", "e"]) {
    if (w.endsWith(suffix) && w.length - suffix.length >= 3) return w.slice(0, -suffix.length);
  }
  return w;
}

/** The ``types``, in the order given, that ``goal`` names: a word of the goal outside quotes has the
 * stem of a word of the type's name. "Which tickets is QRY-49 blocked by?" names BLOCKS. */
export function namedTypes(goal: string, types: Iterable<string>): string[] {
  const words = new Set((goal.replace(QUOTED, " ").match(WORD) ?? []).map(stem));
  return [...types].filter((t) =>
    t
      .toLowerCase()
      .split("_")
      .some((w) => w !== "" && !JOINERS.has(w) && words.has(stem(w))),
  );
}

/** The line find adds when it attached fewer of the top node's links than the node has: how many more,
 * and how many of those are of a type the goal names. ``edges`` are the node's allowed links in the
 * region, so a hidden link never counts. It asks for a walk only when one could show more of what the
 * goal names. */
export function cutNote(
  nodeId: string,
  edges: [string, Direction, string][],
  shown: readonly Pick<EdgeView, "type">[],
  named: readonly string[],
): string {
  let note = `${nodeId} has ${count(edges.length - shown.length, "more link")}`;
  if (named.length) {
    const left = edges.filter(([t]) => named.includes(t)).length - shown.filter((e) => named.includes(e.type)).length;
    if (!left) return `${note}, none of type ${named.join(" or ")}.`;
    note += `, ${left} of type ${named.join(" or ")}`;
  }
  return `${note}; walk it to see them.`;
}

function isWhole(k: unknown): k is number {
  return typeof k === "number" && Number.isInteger(k);
}

function budgetReached(dropped: number): string {
  return `Budget reached: ${count(dropped, "more result")} not returned. Answer with what you have and say what is missing.`;
}

export interface WalkerOptions {
  clock?: () => number;
  log?: ReceiptLog;
  now?: () => string;
}

type Mark = [number, number, number];

export class Walker {
  readonly db: Db;
  readonly schema: Schema;
  readonly grant: Grant;
  readonly scope: CompiledScope;
  readonly log: ReceiptLog;
  readonly region: Region;
  readonly members: ReadonlySet<string>;
  /** What the first result of every question states: the budget and what the region holds. */
  readonly opening: Opening;
  readonly answers = new Map<string, AnswerRecord>();
  private readonly clock: () => number;
  private readonly now: () => string;
  private readonly sessions = new Map<string, Session>();
  /** client -> the id of its open question */
  private readonly open = new Map<string, string>();
  private guardDrops = 0;
  /** What find searches: the region's members alone, never the store (region-index.ts). */
  private readonly index: RegionIndex;

  constructor(db: Db, schema: Schema, grant: Grant, options: WalkerOptions = {}) {
    this.db = db;
    this.schema = schema;
    this.grant = grant;
    this.scope = grant.scope;
    try {
      ensure(db, schema, this.scope);
      [this.region, this.members] = openRegion(db, this.scope);
    } catch (e) {
      if (e instanceof RegionError) throw new EdgewiseError(e.message);
      throw e;
    }
    this.clock = options.clock ?? (() => performance.now() / 1000);
    this.now = options.now ?? (() => new Date().toISOString().replace(/\.\d{3}Z$/, "+00:00"));
    this.log = options.log ?? new ReceiptLog(`browser://${grant.agent}`, `edgewise://${grant.store_id}`);
    this.opening = this.makeOpening();
    this.index = new RegionIndex(
      () => db.fresh(),
      this.scope,
      (label) => this.admit(this.q(query.regionRows(this.scope, label), {})),
      schema.store.analyzer,
    );
  }

  /** The open questions. */
  get openSessions(): Session[] {
    return [...this.sessions.values()];
  }

  private makeOpening(): Opening {
    const lim = this.scope.limits;
    const links: [string, Way][] = [];
    for (const rel of this.schema.relationships.keys()) {
      const out = this.scope.hasEdge(rel, "out");
      const into = this.scope.hasEdge(rel, "in");
      if (out && into) links.push([rel, "both"]);
      else if (out || into) links.push([rel, out ? "out" : "in"]);
    }
    return {
      hops: lim.max_hops_per_session,
      nodes: lim.max_items_per_session,
      chars: lim.max_chars_per_session,
      region: this.members.size,
      labels: [...this.schema.labels.keys()].filter((l) => this.scope.labels.has(l)),
      links,
    };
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
      if (step.answer_id !== null) body.answer_id = step.answer_id;
    }
    if (session !== null) body.budget = session.budget;
    if (error !== null) body.error = error;
    this.alarm(body);
    const reason = error ? "REFUSED" : step && step.budget_exhausted ? "BUDGET_EXHAUSTED" : "OK";
    this.log.append(tool, body, reason);
  }

  /** Add the second check's drops in this call, if any, to the receipt body, and reset them. */
  private alarm(body: Record<string, unknown>): void {
    if (this.guardDrops) {
      body.alarm = "REGION_GUARD";
      body.dropped = this.guardDrops;
    }
    this.guardDrops = 0;
  }

  /** Authorize, find the question, do the work, and leave a receipt, in that order. The first result
   * of a question states its budget and region; answer ends the question. */
  private run<R extends ResultBase>(tool: Tool, asked: Asked, work: (s: Session) => R): R {
    this.authorize(tool);
    this.guardDrops = 0;
    let s: Session | null = null;
    let result: R;
    try {
      s = this.resolve(asked.session ?? null, asked.client ?? "");
      result = work(s);
    } catch (e) {
      if (e instanceof EdgewiseError) this.receipt(tool, s, null, e.message);
      throw e;
    }
    if (!s.announced && !s.ended) {
      result.opening = this.opening;
      s.announced = true;
    }
    this.receipt(tool, s, s.steps[s.steps.length - 1] ?? null, null);
    if (s.ended) this.drop(s);
    return result;
  }

  // Questions ------------------------------------------------------------------------------------------

  /** Start a question and make it ``client``'s open one. Optional: a call that names no session starts
   * one by itself. The question text is kept with the session and never logged. */
  start(question: string | null = null, client = ""): Session {
    let q: string | null = null;
    if (question !== null) {
      if (typeof question !== "string") throw new EdgewiseError("The question must be text.");
      if (pyLen(question) > MAX_TEXT_CHARS) {
        throw new EdgewiseError(`The question is too long; keep it under ${MAX_TEXT_CHARS} characters.`);
      }
      q = pyStrip(question) || null;
    }
    return this.fresh(q, client);
  }

  /** The question a call belongs to: the one it names, or else its client's open one, or else a new
   * one. A named question that is unknown, ended or idle past the timeout is refused. */
  private resolve(session: string | null, client: string): Session {
    const now = this.clock();
    if (session === null) {
      const current = this.sessions.get(this.open.get(client) ?? "");
      if (current === undefined || now - current.last_active > IDLE_SECONDS) {
        if (current !== undefined) this.drop(current);
        return this.fresh(null, client);
      }
      current.last_active = now;
      return current;
    }
    const found = typeof session === "string" ? this.sessions.get(session) : undefined;
    if (found === undefined) {
      throw new EdgewiseError(`Unknown session ${pyRepr(String(session))}. Leave session out to start a new question.`);
    }
    if (now - found.last_active > IDLE_SECONDS) {
      this.drop(found);
      throw new EdgewiseError("This question timed out after 15 minutes idle. Leave session out to start a new one.");
    }
    found.last_active = now;
    return found;
  }

  private fresh(question: string | null, client: string): Session {
    if (this.sessions.size >= MAX_OPEN_QUESTIONS) this.makeRoom();
    let sid = randomHex(4);
    while (this.sessions.has(sid)) sid = randomHex(4);
    const s = new Session(sid, question, client, this.scope.limits, this.clock());
    this.sessions.set(sid, s);
    this.open.set(client, sid);
    return s;
  }

  private makeRoom(): void {
    const now = this.clock();
    for (const s of [...this.sessions.values()]) if (now - s.last_active > IDLE_SECONDS) this.drop(s);
    if (this.sessions.size >= MAX_OPEN_QUESTIONS) {
      const oldest = [...this.sessions.values()].reduce((a, b) => (b.last_active < a.last_active ? b : a));
      this.drop(oldest);
    }
  }

  private drop(s: Session): void {
    this.sessions.delete(s.id);
    if (this.open.get(s.client) === s.id) this.open.delete(s.client);
  }

  /** A question's state for display, without touching its idle timer (no Python counterpart). */
  peek(sid: string): Session | undefined {
    return this.sessions.get(sid);
  }

  // Budget ---------------------------------------------------------------------------------------------

  /** Charge items and characters for as many views as fit, each at the length of the line the agent
   * reads for it; return them and how many did not fit. */
  private fit<V>(s: Session, views: V[], line: (v: V) => string): [V[], number] {
    const kept: V[] = [];
    for (const view of views) {
      const cost = pyLen(line(view));
      if (s.items_left < 1 || cost > s.chars_left) break;
      kept.push(view);
      s.items_used += 1;
      s.chars_used += cost;
    }
    return [kept, views.length - kept.length];
  }

  private static mark(s: Session): Mark {
    return [s.items_used, s.chars_used, s.hops_used];
  }

  /** Note what a call returned and what it charged since ``mark``; return the charge. */
  private record(
    s: Session,
    tool: string,
    nodes: readonly string[],
    edges: readonly Edge[],
    mark: Mark,
    exhausted: boolean,
    answerId: string | null = null,
  ): Spent {
    const spent: Spent = { nodes: s.items_used - mark[0], chars: s.chars_used - mark[1], hops: s.hops_used - mark[2] };
    for (const n of nodes) s.seen.add(n);
    s.steps.push({
      tool,
      nodes: [...nodes],
      edges: edges.map((e) => [...e] as Edge),
      items: spent.nodes,
      chars: spent.chars,
      hops: spent.hops,
      budget_exhausted: exhausted,
      at: this.clock(),
      answer_id: answerId,
    });
    return spent;
  }

  // find -----------------------------------------------------------------------------------------------

  /** Entry points for a question: keyword search over the region (no model in the page), a node whose
   * key the text names exactly first. With a goal, the top node's best links for it come too. */
  find(text: string, options: FindOptions = {}): FindResult {
    const { goal = null, labels = null, k = null } = options;
    return this.run("find", options, (s) => this._find(s, text, goal, labels, k));
  }

  private _find(s: Session, text: string, goal: string | null, labels: string[] | null, k: number | null): FindResult {
    checkText(text, "Give some text to search for.");
    if (goal !== null) checkText(goal, "Say what you are looking for in goal.");
    const wanted = this.labels(labels);
    const [top, meaningOff] = this.search(text, wanted, this.k(k, FIND_K));
    const views = this.views(top, true);
    const mark = Walker.mark(s);
    let [kept, dropped] = this.fit(
      s,
      top.map((i) => views.get(i) as NodeView),
      (v) => nodeLine(v, true, this.schema),
    );
    const notes = meaningOff ? [MEANING_OFF] : [];
    if (!top.length) notes.push(NOTHING_MATCHED);
    let links: EdgeView[] = [];
    let noHop = false;
    const room = Math.min(FIND_LINKS, this.scope.limits.max_items_per_call - top.length);
    if (goal !== null && kept.length && !dropped && room > 0) {
      if (s.hops_left < 1) {
        noHop = true;
        notes.push(NO_HOPS_FOR_LINKS);
      } else {
        const first = kept[0] as NodeView;
        const edges = this.edges(first.label, first.id, this.scope.allTypes);
        const named = this.namedTypes(goal, first.label);
        const best = this.rankedLinks(edges, goal, room, named);
        s.hops_used += 1;
        [links, dropped] = this.fit(s, best, (e) => linkLine(e, true, this.schema));
        if (edges.length > best.length) notes.push(cutNote(first.id, edges, best, named));
      }
    }
    if (dropped) notes.push(budgetReached(dropped));
    const exhausted = dropped > 0 || noHop;
    const spent = this.record(
      s,
      "find",
      [...kept.map((v) => v.id), ...links.map((e) => e.node.id)],
      links.map((e) => edgeOf((kept[0] as NodeView).id, e)),
      mark,
      exhausted,
    );
    return {
      session_id: s.id,
      budget: s.budget,
      spent,
      budget_exhausted: exhausted,
      message: notes.join(" ") || null,
      opening: null,
      nodes: kept,
      neighbors: links,
    };
  }

  /** The top ``n`` ids for ``text`` among the ``wanted`` labels, and whether meaning search was off for
   * want of the local model (always, in the page, when a wanted label has a vector to rank by). */
  private search(text: string, wanted: readonly string[], n: number): [string[], boolean] {
    const depth = Math.max(MIN_DEPTH, 4 * n);
    const terms = query.keywordTerms(text);
    const keywordBest = new Map<string, number>();
    let meaningOff = false;
    for (const label of wanted) {
      // No model: the first vector source turns meaning search off, as embed_query raising does.
      if (!meaningOff && this.scope.vectorSources(label).length > 0) meaningOff = true;
      if (terms.length) {
        for (const prop of this.scope.searchProps(label)) keepBest(keywordBest, this.admit(this.keyword(label, prop, terms, depth)));
      }
    }
    const fused = rrf([[], ranked(keywordBest)]).map(([id]) => id);
    const exact = this.exact(text, wanted);
    return [[...exact, ...fused.filter((i) => !exact.includes(i))].slice(0, n), meaningOff];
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
      for (const r of this.admit(this.q(query.exactKeys(this.scope, label), { words }))) {
        const at = lowered.indexOf(String(r.key).toLowerCase());
        found.set(String(r.id), at < 0 ? -1 : pyLen(lowered.slice(0, at)));
      }
    }
    return sortedBy(found.keys(), (i) => [found.get(i) as number, i]);
  }

  private keyword(label: string, prop: string, terms: string[], depth: number): Row[] {
    const cypher = query.fulltextSearch(this.scope, label, prop);
    const search = (words: string[], k: number): Row[] => this.index.run([label], cypher, { q: query.keywordQuery(words), k });
    try {
      return search(terms, depth);
    } catch (e) {
      if (!(e instanceof RelateError)) throw e;
      // A term Relate's query parser still rejects: keep the terms that parse on their own.
      const usable: string[] = [];
      for (const term of terms) {
        try {
          search([term], 1);
          usable.push(term);
        } catch (inner) {
          if (!(inner instanceof RelateError)) throw inner;
        }
      }
      if (!usable.length) return [];
      return search(usable, depth);
    }
  }

  // walk -----------------------------------------------------------------------------------------------

  /** One hop from a node this question has returned. Without a goal: the node's allowed links, titles
   * only, up to k (the per-call limit unless given), and how many more there are. With a goal: the k
   * best neighbors for it (5 unless given), with every visible property. */
  walk(node: string, options: WalkOptions = {}): WalkResult {
    const { goal = null, types = null, k = null } = options;
    return this.run("walk", options, (s) => this._walk(s, node, goal, types, k));
  }

  private _walk(s: Session, nodeId: string, goal: string | null, types: string[] | null, k: number | null): WalkResult {
    const here = this.seenLabel(s, nodeId);
    if (goal !== null) checkText(goal, "Say what you are looking for in goal.");
    const wanted = this.types(types);
    const ranking = goal !== null;
    const n = this.k(k, ranking ? WALK_K : this.scope.limits.max_items_per_call);
    const mark = Walker.mark(s);
    const base = { session_id: s.id, opening: null, node_id: nodeId, goal: ranking };
    if (s.hops_left < 1) {
      const spent = this.record(s, "walk", [], [], mark, true);
      return { ...base, budget: s.budget, spent, budget_exhausted: true, message: NO_HOPS, links: null, edges: [], more: 0 };
    }
    let total: number;
    let candidates: EdgeView[];
    if (goal === null) {
      const edges = this.edges(here, nodeId, wanted);
      const views = this.views(
        edges.slice(0, n).map(([, , other]) => other),
        false,
      );
      total = edges.length;
      candidates = edges.slice(0, n).map(([t, d, o]) => ({ type: t, direction: d, node: views.get(o) as NodeView, score: null }));
    } else {
      [total, candidates] = this.bestLinks(here, nodeId, goal, wanted, n);
    }
    s.hops_used += 1;
    const [kept, dropped] = this.fit(s, candidates, (e) => linkLine(e, ranking, this.schema));
    const spent = this.record(
      s,
      "walk",
      kept.map((e) => e.node.id),
      kept.map((e) => edgeOf(nodeId, e)),
      mark,
      dropped > 0,
    );
    const more = total - candidates.length;
    const notes: string[] = [];
    if (more && ranking) notes.push(`and ${count(more, "more link")}, ranked lower.`);
    else if (more) notes.push(`and ${count(more, "more link")}; pass types or goal to narrow.`);
    if (dropped) notes.push(budgetReached(dropped));
    return {
      ...base,
      budget: s.budget,
      spent,
      budget_exhausted: dropped > 0,
      message: notes.join(" ") || null,
      links: total,
      edges: kept,
      more,
    };
  }

  private edges(here: string, nodeId: string, wanted: ReadonlySet<string>): [string, Direction, string][] {
    const rows = this.q(query.neighborEdges(this.scope, here), {
      id: nodeId,
      out_types: this.scope.types("out").filter((t) => wanted.has(t)),
      in_types: this.scope.types("in").filter((t) => wanted.has(t)),
      labels: sorted(this.scope.labels),
    });
    const found = new Map<string, [string, Direction, string]>();
    for (const row of this.admit(rows)) {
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

  /** How many allowed links ``nodeId`` has, and the ``n`` best for ``goal``, as full views. */
  private bestLinks(here: string, nodeId: string, goal: string, wanted: ReadonlySet<string>, n: number): [number, EdgeView[]] {
    const edges = this.edges(here, nodeId, wanted);
    return [edges.length, this.rankedLinks(edges, goal, n)];
  }

  /** The ``n`` best of ``edges`` for ``goal``, as full views: links of a ``named`` type first, then by
   * the goal score of the node at the other end. */
  private rankedLinks(edges: [string, Direction, string][], goal: string, n: number, named: readonly string[] = []): EdgeView[] {
    const scores = this.goalScores(goal, sorted(new Set(edges.map(([, , o]) => o))));
    const top = sortedBy(edges, (e) => [!named.includes(e[0]), -(scores.get(e[2]) as number), e as PyValue[]]).slice(0, n);
    const views = this.views(
      top.map(([, , o]) => o),
      true,
    );
    return top.map(([t, d, o]) => ({ type: t, direction: d, node: views.get(o) as NodeView, score: pyRound(scores.get(o) as number, 4) }));
  }

  /** The link types ``goal`` names (namedTypes) that a ``here`` node may follow under this grant, in
   * schema order. A hidden type is never named, so it is never ranked or counted. */
  private namedTypes(goal: string, here: string): string[] {
    const followed = (rel: string): boolean =>
      (["out", "in"] as const).some((d) => [...this.scope.labels].some((there) => this.scope.edgeOk(rel, d, here, there)));
    return namedTypes(goal, this.schema.relationships.keys()).filter(followed);
  }

  /** Without the model: the share of the goal's words found in each neighbor's id and title. */
  private goalScores(goal: string, ids: string[]): Map<string, number> {
    const out = new Map<string, number>();
    if (!ids.length) return out;
    const wanted = new Set(query.keywordTerms(goal));
    const shown = this.shown(ids);
    for (const i of ids) {
      const words = new Set(query.keywordTerms(shown.get(i) as string));
      let hits = 0;
      for (const w of wanted) if (words.has(w)) hits++;
      out.set(i, hits / Math.max(1, wanted.size));
    }
    return out;
  }

  /** What a title-only line shows of each node, its id and title, as plain words to score. */
  private shown(ids: string[]): Map<string, string> {
    const views = this.views(ids, false);
    return new Map(ids.map((i) => [i, pyStrip(`${i} ${(views.get(i) as NodeView).title}`)]));
  }

  // path -----------------------------------------------------------------------------------------------

  /** The shortest allowed path between two nodes this question has returned, at most ``max_hops`` long
   * and never longer than the hops left; ``types`` narrows it to some relationship types. Costs its
   * length in hops, and its lines. Of several shortest paths, the one whose node ids, then links, sort
   * first. */
  path(fromId: string, toId: string, options: PathOptions = {}): PathResult {
    const maxHops = options.max_hops ?? 4;
    return this.run("path", options, (s) => this._path(s, fromId, toId, maxHops, options.types ?? null));
  }

  private _path(s: Session, fromId: string, toId: string, maxHops: number, types: string[] | null): PathResult {
    this.seenLabel(s, fromId);
    this.seenLabel(s, toId);
    if (fromId === toId) throw new EdgewiseError("from_id and to_id are the same node.");
    const limit = Math.max(1, this.scope.limits.max_hops_per_session);
    if (!isWhole(maxHops) || maxHops < 1 || maxHops > limit) {
      throw new EdgewiseError(`max_hops must be a whole number from 1 to ${limit}.`);
    }
    const wanted = this.types(types);
    const mark = Walker.mark(s);
    const bound = Math.min(maxHops, s.hops_left);
    const none = (exhausted: boolean, message: string): PathResult => {
      const spent = this.record(s, "path", [], [], mark, exhausted);
      return { session_id: s.id, budget: s.budget, spent, budget_exhausted: exhausted, message, opening: null, path: null };
    };
    if (bound < 1) return none(true, NO_HOPS);
    const expand = expander(
      (cypher, params) => this.q(cypher, params),
      (id) => this.schema.labelOf(id),
      this.scope.types("out").filter((t) => wanted.has(t)),
      this.scope.types("in").filter((t) => wanted.has(t)),
      this.scope.labels,
      (frontier, leave, arrive, labels, opts) =>
        query.pathLevel(this.scope, frontier, leave, arrive, labels ?? [], opts),
    );
    const route = shortest(expand, [fromId], toId, bound);
    if (route === null || !this.pathOk(route.nodes, route.edges)) {
      const note = bound < maxHops ? " The hop budget limited the search." : "";
      return none(false, `No allowed path within ${count(bound, "hop")}.${note}`);
    }
    const { nodes, edges } = route;
    const views = this.views(nodes, false);
    const found: PathView = { nodes: nodes.map((n) => views.get(n) as NodeView), edges };
    const drawn = pathLines(found);
    const items = drawn.length;
    const chars = drawn.reduce((sum, line) => sum + pyLen(line), 0);
    if (items > s.items_left || chars > s.chars_left) {
      return none(
        true,
        `Budget reached: the path has ${items} nodes, which do not fit in what is left. ` +
          "Answer with what you have and say what is missing.",
      );
    }
    s.hops_used += edges.length;
    s.items_used += items;
    s.chars_used += chars;
    const spent = this.record(s, "path", nodes, edges, mark, false);
    return { session_id: s.id, budget: s.budget, spent, budget_exhausted: false, message: null, opening: null, path: found };
  }

  /** Check every step of a path against the scope and the region again, independently of the query. */
  private pathOk(nodes: string[], edges: Edge[]): boolean {
    if (nodes.length !== edges.length + 1) return false;
    if (!nodes.every((n) => this.member(n))) return false;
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

  /** Record the agent's answer and the ids it rests on, and end the question. Every cited id must have
   * come back in this question, as written (Ticket:QRY-49) or as its bare key (QRY-49) when exactly one
   * returned id has that key; the answer records the full ids. It keeps the walked links that join the
   * cited nodes. */
  answer(text: string, cites: string[], options: Asked = {}): AnswerResult {
    return this.run("answer", options, (s) => this._answer(s, text, cites));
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
    for (const cited of cites) {
      const nodeId = citedId(s, cited);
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
    const spent = this.record(s, "answer", nodes, edges, Walker.mark(s), false, record.answer_id);
    s.ended = true;
    return {
      session_id: s.id,
      budget: s.budget,
      spent,
      budget_exhausted: false,
      message: null,
      opening: null,
      answer_id: record.answer_id,
      cites: ordered,
      path: { nodes: nodes.map((n) => views.get(n) as NodeView), edges },
      calls: s.steps.length,
      total: { nodes: s.items_used, chars: s.chars_used, hops: s.hops_used },
    };
  }

  /** The path behind an earlier answer, checked again against the store and this grant's scope and
   * region. It needs no open question: an answer outlives the question that gave it. */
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
      // The agent may have walked it either way; either allowed direction keeps it.
      if (la === null || lb === null) continue;
      if (!(this.scope.edgeOk(rel, "out", la, lb) || this.scope.edgeOk(rel, "in", lb, la))) continue;
      if (!(this.member(a) && this.member(b))) continue;
      const found = this.q(query.edgeExists(this.scope, rel, la, lb), { a, b });
      if (found.length && Number(found[0]?.n) > 0) holding.push([a, rel, b]);
    }
    const visible = record.nodes.filter((n) => {
      const lab = this.schema.labelOf(n);
      return lab !== null && this.scope.labels.has(lab) && this.member(n);
    });
    const views = this.views(visible, false);
    const nodes = visible.filter((n) => views.has(n));
    const lost = record.edges.length - holding.length + record.nodes.length - nodes.length;
    const message = lost ? `${count(lost, "part")} of this path no longer hold${lost === 1 ? "s" : ""}.` : null;
    const body: Record<string, unknown> = { session_id: record.session_id, nodes, edges: holding.map((e) => [...e]) };
    this.alarm(body);
    this.log.append("why", body, "OK");
    return {
      answer_id: record.answer_id,
      session_id: record.session_id,
      text: record.text,
      cites: record.cites,
      path: { nodes: nodes.map((n) => views.get(n) as NodeView), edges: holding },
      message,
    };
  }

  // The region -----------------------------------------------------------------------------------------

  /** Run a template from query.ts on the store, with the grant's region as $rid. */
  private q(cypher: string, params: Record<string, unknown>): Row[] {
    return this.db.run(cypher, { ...params, rid: this.region.id });
  }

  /** The second check: is ``nodeId`` one of the region's members, as loaded at open? */
  private member(nodeId: string): boolean {
    if (this.members.has(nodeId)) return true;
    this.guardDrops += 1;
    return false;
  }

  /** The rows whose id passes the second check, in order. */
  private admit(rows: Row[]): Row[] {
    return rows.filter((row) => this.member(String(row.id)));
  }

  // Helpers --------------------------------------------------------------------------------------------

  /** ``k`` as given, or the default; a default never goes past the scope's per-call limit. */
  private k(k: number | null, fallback: number): number {
    const limit = this.scope.limits.max_items_per_call;
    if (k === null || k === undefined) return Math.min(fallback, limit);
    if (!isWhole(k) || k < 1 || k > limit) throw new EdgewiseError(`k must be a whole number from 1 to ${limit}.`);
    return k;
  }

  private labels(labels: string[] | null): string[] {
    if (labels === null || labels === undefined) return sorted(this.scope.labels);
    if (!Array.isArray(labels)) throw new EdgewiseError("labels must be a list of label names.");
    const out: string[] = [];
    for (const name of labels) {
      if (typeof name !== "string" || !this.scope.labels.has(name)) throw new EdgewiseError(`Unknown label ${pyRepr(String(name))}.`);
      if (!out.includes(name)) out.push(name);
    }
    if (!out.length) throw new EdgewiseError("labels is empty; leave it out to search every label.");
    return sorted(out);
  }

  private types(types: string[] | null): ReadonlySet<string> {
    if (types === null || types === undefined) return this.scope.allTypes;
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
      for (const row of this.admit(this.q(query.fetchProps(this.scope, label, names), { ids: labelIds }))) {
        const raw = row.props as Props;
        const nodeId = String(row.id);
        views.set(nodeId, {
          id: nodeId,
          label,
          title: query.nodeTitle(this.scope, label, raw),
          fields: full ? query.nodeFields(this.scope, label, raw) : {},
        });
      }
    }
    return views;
  }
}
