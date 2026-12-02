// What the page asks of the engine, in one place. The worker wraps an Explorer; the tests drive one
// directly under Node. Every scope gets its own grant, walker and receipt log, as each agent does in
// the Python engine.

import type { Edge } from "../engine/provenance.ts";
import { sorted } from "../engine/py.ts";
import { ReceiptLog, type ReceiptEntry } from "../engine/receipts.ts";
import { Graph, type NodeDetail, type ViewEdge, type ViewNode } from "../engine/region.ts";
import { loadBundle, type Bundle, type Db, type DemoQuestion, type LoadReport, type StoreMeta } from "../engine/relate.ts";
import { Schema } from "../engine/schema.ts";
import { compileScope, type Allowed, type CompiledScope, type Limits } from "../engine/scope.ts";
import { EdgewiseError, MEANING_OFF, Walker, type Budget } from "../engine/walker.ts";

export const AGENT = "explorer";

export interface LabelLine {
  label: string;
  visible: boolean;
  nodes: number;
  shown: string[];
  hidden: string[];
}

export interface RelationshipLine {
  type: string;
  from: string[];
  to: string[];
  allowed: Allowed | null;
  edges: number;
  visible: number;
}

export interface ScopeCard {
  id: string;
  description: string;
  summary: string;
  limits: Limits;
  toml: string;
  labels: LabelLine[];
  relationships: RelationshipLine[];
  nodes: { total: number; visible: number };
  edges: { total: number; visible: number };
}

export interface Info {
  store: StoreMeta;
  scopes: ScopeCard[];
  questions: Pick<DemoQuestion, "id" | "kind" | "question">[];
  load: LoadReport;
  meaningOff: string;
}

export interface Region {
  scope: string;
  nodes: ViewNode[];
  edges: ViewEdge[];
}

export type Call =
  | { op: "begin"; question: string }
  | { op: "find"; text: string; labels?: string[] | null; k?: number }
  | { op: "neighbors"; node_id: string; types?: string[] | null }
  | { op: "next_hop"; node_id: string; goal: string; k?: number }
  | { op: "path"; from_id: string; to_id: string; max_hops?: number }
  | { op: "answer"; text: string; cites: string[] }
  | { op: "why"; answer_id: string }
  | { op: "end" };

export interface Receipt {
  index: number;
  tool: string;
  reason: string;
  prev_hash: string;
  entry_hash: string;
  body: Record<string, unknown>;
}

export interface Outcome {
  call: Call;
  result: unknown;
  error: string | null;
  receipt: Receipt | null;
  budget: Budget | null;
  limits: Limits;
  seen: string[];
  walked: Edge[];
  session: string | null;
}

export interface Receipts {
  entries: Receipt[];
  /** Index of the first entry that does not hold, or null when the whole chain holds. */
  breaksAt: number | null;
}

function receiptOf(entry: ReceiptEntry, index: number): Receipt {
  return {
    index,
    tool: entry.tool_name,
    reason: entry.reason_code,
    prev_hash: entry.prev_hash,
    entry_hash: entry.entry_hash,
    body: ReceiptLog.body(entry),
  };
}

interface Agent {
  scope: CompiledScope;
  walker: Walker;
  session: string | null;
}

export class Explorer {
  readonly bundle: Bundle;
  readonly schema: Schema;
  readonly graph: Graph;
  readonly load: LoadReport;
  private readonly agents = new Map<string, Agent>();
  private readonly db: Db;

  constructor(db: Db, bundle: Bundle) {
    this.db = db;
    this.bundle = bundle;
    this.schema = new Schema(bundle.schema);
    this.load = loadBundle(db, bundle);
    this.graph = new Graph(db, this.schema);
    for (const { scope: json } of bundle.scopes) this.reset(json.id, compileScope(json, this.schema));
  }

  private reset(id: string, scope: CompiledScope): void {
    const grant = { agent: AGENT, scope, store_id: this.bundle.store.store_id };
    this.agents.set(id, { scope, walker: new Walker(this.db, this.schema, grant), session: null });
  }

  private agent(scopeId: string): Agent {
    const agent = this.agents.get(scopeId);
    if (agent === undefined) throw new Error(`no scope ${scopeId}`);
    return agent;
  }

  info(): Info {
    return {
      store: this.bundle.store,
      scopes: this.bundle.scopes.map(({ scope }) => this.card(scope.id)),
      questions: this.bundle.questions.map(({ id, kind, question }) => ({ id, kind, question })),
      load: this.load,
      meaningOff: MEANING_OFF,
    };
  }

  card(scopeId: string): ScopeCard {
    const { scope } = this.agent(scopeId);
    const view = this.graph.view(scope);
    const toml = this.bundle.scopes.find((s) => s.scope.id === scopeId)?.toml ?? "";
    const labels: LabelLine[] = sorted([...this.schema.labels.keys()]).map((label) => {
      const props = Object.keys(this.schema.label(label).properties);
      const shown = new Set(scope.visibleProps(label));
      return {
        label,
        visible: scope.labels.has(label),
        nodes: view.nodes.filter((n) => n.label === label).length,
        shown: props.filter((p) => shown.has(p)),
        hidden: props.filter((p) => !shown.has(p)),
      };
    });
    const relationships: RelationshipLine[] = sorted([...this.schema.relationships.keys()]).map((type) => {
      const spec = this.schema.relationships.get(type) as { from: string[]; to: string[] };
      const out = scope.hasEdge(type, "out");
      const back = scope.hasEdge(type, "in");
      const mine = view.edges.filter((e) => e.type === type);
      return {
        type,
        from: spec.from,
        to: spec.to,
        allowed: out && back ? "both" : out ? "out" : back ? "in" : null,
        edges: mine.length,
        visible: mine.filter((e) => e.in_scope).length,
      };
    });
    return {
      id: scope.id,
      description: scope.description,
      summary: scope.summary(),
      limits: scope.limits,
      toml,
      labels,
      relationships,
      nodes: { total: view.nodes.length, visible: view.nodes.filter((n) => n.in_scope).length },
      edges: { total: view.edges.length, visible: view.edges.filter((e) => e.in_scope).length },
    };
  }

  region(scopeId: string): Region {
    const { scope } = this.agent(scopeId);
    return { scope: scopeId, ...this.graph.view(scope) };
  }

  node(scopeId: string, nodeId: string): NodeDetail | null {
    return this.graph.node(nodeId, this.agent(scopeId).scope);
  }

  /** The calls a demo question's written walk makes, with the per-call limit of this scope. */
  plan(scopeId: string, questionId: string): { question: DemoQuestion; calls: Call[] } {
    const question = this.bundle.questions.find((q) => q.id === questionId);
    if (question === undefined) throw new Error(`no question ${questionId}`);
    const k = Math.min(5, this.agent(scopeId).scope.limits.max_items_per_call);
    const calls: Call[] = [{ op: "begin", question: question.question }];
    for (const step of question.walk) {
      if (step.find !== undefined) calls.push({ op: "find", text: step.find, k });
      else if (step.neighbors !== undefined) calls.push({ op: "neighbors", node_id: step.neighbors, types: step.types ?? null });
    }
    return { question, calls };
  }

  /** Run one call as this scope's agent. Refusals come back as an error string, as the agent sees them. */
  call(scopeId: string, call: Call): Outcome {
    const agent = this.agent(scopeId);
    const ew = agent.walker;
    const before = ew.log.entries.length;
    let result: unknown = null;
    let error: string | null = null;
    try {
      const sid = agent.session ?? "";
      switch (call.op) {
        case "begin": {
          const s = ew.begin(call.question);
          agent.session = s.id;
          result = { session_id: s.id, question: s.question, budget: s.budget };
          break;
        }
        case "find":
          result = ew.find(sid, call.text, call.labels ?? null, call.k ?? 5);
          break;
        case "neighbors":
          result = ew.neighbors(sid, call.node_id, call.types ?? null);
          break;
        case "next_hop":
          result = ew.nextHop(sid, call.node_id, call.goal, call.k ?? 5);
          break;
        case "path":
          result = ew.path(sid, call.from_id, call.to_id, call.max_hops ?? 4);
          break;
        case "answer":
          result = ew.answer(sid, call.text, call.cites);
          break;
        case "why":
          result = ew.why(call.answer_id);
          break;
        case "end":
          result = ew.end(sid);
          agent.session = null;
          break;
      }
    } catch (e) {
      if (!(e instanceof EdgewiseError)) throw e;
      error = e.message;
    }
    const entry = ew.log.entries.length > before ? ew.log.entries[ew.log.entries.length - 1] : undefined;
    const session = agent.session ? this.sessionState(agent) : null;
    return {
      call,
      result,
      error,
      receipt: entry ? receiptOf(entry, ew.log.entries.length - 1) : null,
      budget: session?.budget ?? null,
      limits: agent.scope.limits,
      seen: session?.seen ?? [],
      walked: session?.walked ?? [],
      session: agent.session,
    };
  }

  private sessionState(agent: Agent): { budget: Budget; seen: string[]; walked: Edge[] } | null {
    const s = agent.walker.peek(agent.session ?? "");
    if (s === undefined) return null;
    return { budget: s.budget, seen: sorted(s.seen), walked: s.steps.flatMap((st) => st.edges) };
  }

  receipts(scopeId: string): Receipts {
    const log = this.agent(scopeId).walker.log;
    return { entries: log.entries.map(receiptOf), breaksAt: log.verify() };
  }

  /** Edit one receipt in a copy of the log and replay the chain: where does it break? */
  tamper(scopeId: string, index: number): number | null {
    const log = this.agent(scopeId).walker.log;
    const copy = new ReceiptLog(log.agentUri, log.resource);
    copy.entries.push(...log.entries.map((e) => ({ ...e })));
    const target = copy.entries[index];
    if (target === undefined) throw new Error(`no receipt ${index}`);
    target.reason_code = target.reason_code === "OK" ? "REFUSED" : "OK";
    return copy.verify();
  }

  /** Start this scope's agent over: a new grant, no sessions, an empty receipt log. */
  restart(scopeId: string): void {
    this.reset(scopeId, this.agent(scopeId).scope);
  }
}
