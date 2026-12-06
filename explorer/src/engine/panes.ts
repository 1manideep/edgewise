// Two panes over one Relate file: what a role's agent gets for a call, next to what the open link gets
// for the very same call. Each pane holds the result, the exact text its agent reads, and the node ids it
// shows, with the planted private items marked; for an item the role does not get, the owner's why-not
// with its path and the Cypher that returns that path; and the graph digest that shows the page holds
// the real store.
//
// Everything runs on the store the page loaded (relate.loadBundle) with the walker the parity test holds
// to the Python engine call for call (tests/relate.test.ts). A view's walker opens the first time the
// view is used: that writes its region into the store (in Node, about 1.4 s for the contributor, 0.3 s
// for the open link), so a page can open the role it shows first while the user reads.
//
// The open link is the grant an agent gets without Edgewise: every label, every link both ways, no
// region rule, the roles' own budget. Its id is "open"; it comes from the bundle's world block.

import { checkDigest, type DigestCheck } from "./digest.ts";
import type { Edge } from "./provenance.ts";
import { whoCanSee, whyNot, type Sighting, type WhyNot } from "./owner.ts";
import type { Props } from "./query.ts";
import { titleLine } from "./query.ts";
import type { ReceiptEntry } from "./receipts.ts";
import { everythingScope } from "./region.ts";
import { ensure } from "./regions.ts";
import { loadBundle, type Bundle, type Db, type LoadReport, type PlantedItem, type World } from "./relate.ts";
import { render } from "./render.ts";
import {
  isAnswer,
  isFind,
  isWalk,
  isWhy,
  type AnyResult,
  type FindResult,
  type PathResult,
  type PathView,
  type WalkResult,
} from "./results.ts";
import { META_LABEL, Schema } from "./schema.ts";
import { compileScope, type CompiledScope } from "./scope.ts";
import { EdgewiseError, Walker, type WalkerOptions } from "./walker.ts";

/** The open link's view id. */
export const OPEN = "open";
/** The agent every pane's grant names (the receipts' ``browser://explorer``). */
export const AGENT = "explorer";

export class PanesError extends Error {
  override name = "PanesError";
}

/** One call, with the arguments an MCP client sends, keyed as the page's other calls are (app Call).
 * A call left without ``k`` or ``max_hops`` gets the walker's default. */
export type PaneCall =
  | { op: "find"; text: string; goal?: string | null; labels?: string[] | null; k?: number | null }
  | { op: "walk"; node: string; goal?: string | null; types?: string[] | null; k?: number | null }
  | { op: "path"; from_id: string; to_id: string; max_hops?: number; types?: string[] | null };

/** What a view's header shows: who it is, what its grant reaches, and which planted items that holds. */
export interface ViewCard {
  /** A role id, or "open". */
  id: string;
  description: string;
  /** ``<id>@<12 hex>``, the region its grant opens. */
  region: string;
  /** How many nodes the region holds (the world block's count, which the walker checks at open). */
  members: number;
  /** What the agent is told it may see and spend (CompiledScope.summary). */
  summary: string;
  /** Planted items inside the region: the role is in their audience (every one for the open link). */
  planted: string[];
  /** Planted items outside it: the ones its agent must never get (none for the open link). */
  forbidden: string[];
}

/** One view's answer to one call. */
export interface Pane {
  /** A role id, or "open". */
  view: string;
  region: string;
  /** The question the call ran in; pass it back as ``session`` to go on from here. */
  session: string | null;
  /** The calls made, in order: any setup, then the call. */
  calls: PaneCall[];
  /** The last call's result, or null when a call was refused. */
  result: FindResult | WalkResult | PathResult | null;
  /** Exactly what the agent reads (render), or "" when refused. */
  text: string;
  /** The refusal, as the agent reads it, or null. */
  error: string | null;
  /** The node ids the result shows, each once, in the order the result shows them (idsIn). */
  ids: string[];
  /** The planted items among ``ids``. */
  planted: string[];
  /** The receipt the last call left in this view's log, or null if none was left. */
  receipt: ReceiptEntry | null;
}

/** A node the open link's pane shows and the role's does not. */
export interface Added {
  id: string;
  label: string;
  /** Its title line, as the owner's views show it (Graph.title). */
  title: string;
  /** A planted item. */
  planted: boolean;
  /** A planted item outside the role's grant: what Edgewise keeps from its agent. */
  private: boolean;
}

/** The same call made by a role's agent and by the open link's, each in a question of its own. */
export interface SideBySide {
  role: string;
  setup: PaneCall[];
  call: PaneCall;
  scoped: Pane;
  open: Pane;
  /** What the open pane shows beyond the role's, in its order. */
  adds: Added[];
  /** Private planted items the role's pane shows. Always empty: an entry here is a leak. */
  leaks: string[];
}

/** The format of `python -m edgewise.explorer_export contrasts` (bench/results/relate-browser-*). */
export const CONTRASTS_FORMAT = "edgewise-explorer-contrasts/1";

/** One pane of a recorded contrast: a Pane's ``ids``, ``text`` and ``error``, with the question's random
 * id written ``<session>`` (Panes.compare makes a new question each time). */
export interface ContrastPane {
  ids: string[];
  text: string;
  error: string | null;
}

/** One recorded contrast: a call the role's agent and the open link both make, where the open link's
 * result holds a planted item the role must never get. ``Panes.compare(role, call, setup)`` makes it
 * again; tests/relate.test.ts checks that it gives these panes, these adds and this why-not. */
export interface Contrast {
  /** 1-based, in the file's order. */
  n: number;
  /** The node the call starts from (a walk's node), or null for a search. */
  start: { id: string; label: string; key: string; title: string } | null;
  /** Calls made first on both sides, in the same question: a walk needs its node found first. */
  setup: PaneCall[];
  call: PaneCall;
  scoped: ContrastPane;
  open: ContrastPane;
  /** SideBySide.adds without the label. */
  adds: { id: string; title: string; planted: boolean; private: boolean }[];
  /** The planted item this contrast is about, as the world block lists it. */
  planted: PlantedItem;
  /** The owner's why-not for ``planted`` under the role (WhyNot's fields of the same names; the path as
   * plain arrays). */
  why_not: {
    text: string;
    path: { nodes: string[]; edges: string[][] } | null;
    path_text: string | null;
    cypher: string | null;
    membership: string;
  };
}

/** The whole contrasts file. */
export interface ContrastsFile {
  format: typeof CONTRASTS_FORMAT;
  /** The role every contrast is made as, and its region; the open link's region. */
  role: string;
  region: string;
  open_region: string;
  /** Equal to ``Panes.digest().computed`` on the store the contrasts were made from. */
  graph_digest: string;
  source: { repo: string; sha: string };
  contrasts: Contrast[];
}

/** Every node id a result shows, counting repeats: nodes, links, path nodes, edge ends, cites (the leak
 * check's leaks.ids_in). */
export function idsIn(result: AnyResult): string[] {
  const out: string[] = [];
  const path = (view: PathView | null): void => {
    if (view === null) return;
    for (const n of view.nodes) out.push(n.id);
    for (const [a, , b] of view.edges as Edge[]) out.push(a, b);
  };
  if (isWhy(result) || isAnswer(result)) {
    out.push(...result.cites);
    path(result.path);
  } else if (isWalk(result)) {
    out.push(result.node_id, ...result.edges.map((e) => e.node.id));
  } else if (isFind(result)) {
    out.push(...result.nodes.map((n) => n.id), ...result.neighbors.map((e) => e.node.id));
  } else {
    path(result.path);
  }
  return out;
}

function make(ew: Walker, call: PaneCall, session: string): FindResult | WalkResult | PathResult {
  switch (call.op) {
    case "find":
      return ew.find(call.text, { goal: call.goal ?? null, labels: call.labels ?? null, k: call.k ?? null, session });
    case "walk":
      return ew.walk(call.node, { goal: call.goal ?? null, types: call.types ?? null, k: call.k ?? null, session });
    case "path":
      return ew.path(call.from_id, call.to_id, {
        ...(call.max_hops === undefined ? {} : { max_hops: call.max_hops }),
        types: call.types ?? null,
        session,
      });
    default:
      throw new PanesError(`unknown call ${JSON.stringify((call as { op?: unknown }).op)}`);
  }
}

export class Panes {
  readonly db: Db;
  readonly bundle: Bundle;
  readonly world: World;
  readonly schema: Schema;
  /** What loading the bundle made, when Panes.open loaded it; null when the store was loaded before. */
  loaded: LoadReport | null = null;
  /** Every view's compiled scope: the roles in the bundle's order, then the open link. */
  readonly scopes: ReadonlyMap<string, CompiledScope>;
  private readonly planted: ReadonlyMap<string, PlantedItem>;
  private readonly everything: CompiledScope;
  private readonly walkers = new Map<string, Walker>();
  private readonly options: Omit<WalkerOptions, "log">;
  private digestCheck: DigestCheck | null = null;
  private allStored = false;

  /** Panes over a store that already holds ``bundle`` (as the page's Explorer leaves it). */
  constructor(db: Db, bundle: Bundle, options: Omit<WalkerOptions, "log"> = {}) {
    if (bundle.world === undefined) {
      throw new PanesError("This bundle has no world block: export it with `explorer_export bundle --world relate`.");
    }
    const held = db.run(`MATCH (m:${META_LABEL}) RETURN m.store_id AS id`);
    if (held.length !== 1 || held[0]?.id !== bundle.store.store_id) {
      throw new PanesError("The store does not hold this bundle: load it first, or use Panes.open.");
    }
    this.db = db;
    this.bundle = bundle;
    this.world = bundle.world;
    this.schema = new Schema(bundle.schema);
    this.options = options;
    this.everything = everythingScope(this.schema);
    this.planted = new Map(this.world.planted.map((p) => [p.id, p]));
    const scopes = new Map<string, CompiledScope>();
    for (const { scope } of bundle.scopes) {
      const compiled = compileScope(scope, this.schema);
      const role = this.world.roles[scope.id];
      if (role === undefined || role.region !== compiled.regionId) {
        throw new PanesError(`The world block does not describe the scope ${scope.id} the bundle holds.`);
      }
      scopes.set(scope.id, compiled);
    }
    if (Object.keys(this.world.roles).length !== scopes.size) {
      throw new PanesError("The world block names a role the bundle holds no scope for.");
    }
    if (this.world.open.scope.id !== OPEN || scopes.has(OPEN)) {
      throw new PanesError(`The open link must be the one scope named ${OPEN}.`);
    }
    scopes.set(OPEN, compileScope(this.world.open.scope, this.schema));
    this.scopes = scopes;
  }

  /** Load ``bundle`` into the empty store ``db``, then open panes over it. */
  static open(db: Db, bundle: Bundle, options: Omit<WalkerOptions, "log"> = {}): Panes {
    const report = loadBundle(db, bundle);
    const panes = new Panes(db, bundle, options);
    panes.loaded = report;
    return panes;
  }

  // The views -------------------------------------------------------------------------------------------

  /** The role ids, in the bundle's order (the open link is not among them). */
  roles(): string[] {
    return [...this.scopes.keys()].filter((id) => id !== OPEN);
  }

  scope(view: string): CompiledScope {
    const scope = this.scopes.get(view);
    if (scope === undefined) throw new PanesError(`There is no view ${JSON.stringify(view)}: use a role id or "${OPEN}".`);
    return scope;
  }

  /** Each role's card, in the bundle's order, then the open link's. */
  cards(): ViewCard[] {
    return [...this.scopes.keys()].map((id) => this.card(id));
  }

  card(view: string): ViewCard {
    const scope = this.scope(view);
    const all = this.world.planted.map((p) => p.id);
    const inside = view === OPEN ? all : (this.world.roles[view]?.planted ?? []);
    return {
      id: view,
      description: scope.description,
      region: scope.regionId,
      members: view === OPEN ? this.world.counts.nodes : (this.world.roles[view]?.members ?? 0),
      summary: scope.summary(),
      planted: [...inside],
      forbidden: all.filter((id) => !inside.includes(id)),
    };
  }

  /** The view's walker, opened (and its region written) the first time. */
  walker(view: string): Walker {
    let ew = this.walkers.get(view);
    if (ew === undefined) {
      const grant = { agent: AGENT, scope: this.scope(view), store_id: this.bundle.store.store_id };
      ew = new Walker(this.db, this.schema, grant, this.options);
      this.walkers.set(view, ew);
    }
    return ew;
  }

  /** Whether the view's walker is open yet. */
  isOpen(view: string): boolean {
    return this.walkers.has(view);
  }

  // The data is the real store ----------------------------------------------------------------------------

  /** The graph digest the export recorded, next to the one worked out here from the loaded bundle
   * (about 0.3 s once, then kept). */
  digest(): DigestCheck {
    this.digestCheck ??= checkDigest(this.bundle);
    return this.digestCheck;
  }

  // Planted and private ----------------------------------------------------------------------------------

  /** The planted item ``id`` names, or null for a real node. */
  plantedItem(id: string): PlantedItem | null {
    return this.planted.get(id) ?? null;
  }

  /** Whether ``id`` is a planted item outside ``view``'s grant: one its agent must never get. Never true
   * for the open link. */
  isPrivate(id: string, view: string): boolean {
    this.scope(view);
    const item = this.planted.get(id);
    return item !== undefined && view !== OPEN && !item.audience.includes(view);
  }

  /** A node's title line, as the owner's views show it (Graph.title), or the id for a node the store
   * does not hold. */
  title(id: string): string {
    const label = this.schema.labelOf(id);
    if (label === null) return id;
    const row = this.db.run(`MATCH (n:${label} {_id: $id}) RETURN n {.*} AS p`, { id })[0];
    if (row === undefined) return id;
    const props: Props = {};
    for (const [k, v] of Object.entries(row.p as Props)) if (!k.startsWith("_")) props[k] = v;
    return titleLine(this.everything, label, props, id);
  }

  // Calls -------------------------------------------------------------------------------------------------

  /** Make ``setup`` and then ``call`` as ``view``'s agent, in a new question (or in ``session``, to go
   * on with one). A refusal ends the pane there: ``error`` holds it and ``result`` is null. */
  ask(view: string, call: PaneCall, options: { setup?: PaneCall[]; session?: string | null } = {}): Pane {
    const ew = this.walker(view);
    const calls = [...(options.setup ?? []), call];
    const session = options.session ?? ew.start().id;
    const pane = (result: Pane["result"], text: string, error: string | null): Pane => {
      const ids = result === null ? [] : [...new Set(idsIn(result))];
      return {
        view,
        region: ew.scope.regionId,
        session,
        calls,
        result,
        text,
        error,
        ids,
        planted: ids.filter((id) => this.planted.has(id)),
        receipt: ew.log.entries[ew.log.entries.length - 1] ?? null,
      };
    };
    let result: FindResult | WalkResult | PathResult | null = null;
    for (const c of calls) {
      try {
        result = make(ew, c, session);
      } catch (e) {
        if (e instanceof EdgewiseError) return pane(null, "", e.message);
        throw e;
      }
    }
    return pane(result, result === null ? "" : render(result, this.schema), null);
  }

  /** The same call as ``role``'s agent and as the open link's, each in a new question, and what the open
   * one shows beyond the role's. */
  compare(role: string, call: PaneCall, setup: PaneCall[] = []): SideBySide {
    if (role === OPEN) throw new PanesError(`Compare a role with the open link, not the open link with itself.`);
    const scoped = this.ask(role, call, { setup });
    const open = this.ask(OPEN, call, { setup });
    const shown = new Set(scoped.ids);
    const adds = open.ids
      .filter((id) => !shown.has(id))
      .map((id) => ({
        id,
        label: this.schema.labelOf(id) ?? "",
        title: this.title(id),
        planted: this.planted.has(id),
        private: this.isPrivate(id, role),
      }));
    return { role, setup, call, scoped, open, adds, leaks: scoped.ids.filter((id) => this.isPrivate(id, role)) };
  }

  // The owner's questions ----------------------------------------------------------------------------------

  /** Why ``view``'s region does or does not hold ``nodeId``: the sentence, its kind, the path it shows,
   * the Cypher that returns that path, and the Cypher that shows the region does not hold the node. */
  whyNot(nodeId: string, view: string): WhyNot {
    const scope = this.scope(view);
    ensure(this.db, this.schema, scope);
    return whyNot(this.db, this.schema, scope, nodeId);
  }

  /** Every view's region that holds ``nodeId``, by region id, each with the path from one of its start
   * nodes and the Cypher for it. The first call writes every region the store does not hold yet (in
   * Node, about 3 s for the relate world), so all five are listed. */
  whoCanSee(nodeId: string): Sighting[] {
    if (!this.allStored) {
      for (const scope of this.scopes.values()) ensure(this.db, this.schema, scope);
      this.allStored = true;
    }
    const byRegion = new Map([...this.scopes.values()].map((s) => [s.regionId, s]));
    return whoCanSee(this.db, this.schema, nodeId, byRegion);
  }
}
