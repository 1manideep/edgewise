// The explorer page: pick a scope and a question, walk the demo store as that scope's agent, and see
// what it can see, what it was refused, what it cost, and the receipts it left.

import "@fontsource/inter/latin-400.css";
import "@fontsource/instrument-serif/latin-400-italic.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "./styles.css";

import type { Call, Info, Outcome, Receipts, Region, ScopeCard } from "./app/explorer.ts";
import { honestAnswer } from "./app/answer.ts";
import { budgetMeters } from "./app/meters.ts";
import { RELATE_WASM } from "./app/version.ts";
import { connect } from "./client.ts";
import type { Edge } from "./engine/provenance.ts";
import type { NodeDetail } from "./engine/region.ts";
import type { DemoQuestion } from "./engine/relate.ts";
import type {
  AnswerResult,
  EdgeView,
  FindResult,
  NeighborsResult,
  NextHopResult,
  NodeView,
  PathResult,
  PathView,
  SessionSummary,
  WhyResult,
} from "./engine/walker.ts";
import { fmt, h, keyOf, labelOf, plural, replace } from "./ui/dom.ts";
import { mountSky, type Sky, type SkyScene } from "./ui/sky.ts";

const STEP_MS = 420;

const engine = connect(new Worker(new URL("./worker.ts", import.meta.url), { type: "module" }));
const $ = <T extends HTMLElement>(id: string): T => document.getElementById(id) as T;
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

interface State {
  info: Info;
  scope: string;
  question: string;
  card: ScopeCard;
  region: Region;
  outcomes: Outcome[];
  queue: Call[];
  plan: DemoQuestion | null;
  answered: boolean;
  selected: string | null;
  previous: string | null;
  cites: string[];
  why: WhyResult | null;
  receipts: Receipts;
  tampered: { index: number; breaksAt: number | null } | null;
  busy: boolean;
}

let state: State;
let sky: Sky | null = null;

// Start --------------------------------------------------------------------------------------------------

async function start(): Promise<void> {
  const status = $("status");
  try {
    const bundleUrl = new URL("demo.bundle.json", document.baseURI).href;
    const t0 = performance.now();
    const { info, timings } = await engine.open(bundleUrl);
    const ready = performance.now() - t0;
    const params = new URLSearchParams(location.search);
    const scope = info.scopes.find((s) => s.id === params.get("scope"))?.id ?? "no-people";
    const question = info.questions.find((q) => q.id === params.get("q"))?.id ?? (info.questions[0]?.id as string);
    state = {
      info,
      scope,
      question,
      card: await engine.card(scope),
      region: await engine.region(scope),
      outcomes: [],
      queue: [],
      plan: null,
      answered: false,
      selected: null,
      previous: null,
      cites: [],
      why: null,
      receipts: { entries: [], breaksAt: null },
      tampered: null,
      busy: false,
    };
    replace(
      status,
      h("span", { class: "dot is-good", "aria-hidden": "true" }),
      `Relate ${RELATE_WASM} running in this tab. ${fmt.format(info.load.nodes)} nodes and ${fmt.format(info.load.edges)} edges ready in ${fmt.format(Math.round(ready))} ms `,
      h(
        "span",
        { class: "faint" },
        `(engine ${fmt.format(Math.round(timings.wasm))} ms, store ${fmt.format(Math.round(timings.bundle))} ms, load ${fmt.format(Math.round(timings.load))} ms)`,
      ),
    );
    document.body.dataset.ready = "true";
    (window as unknown as { explorerTimings: unknown }).explorerTimings = { ...timings, ready };
    setupControls();
    await prepare();
  } catch (e) {
    replace(status, h("span", { class: "dot is-bad", "aria-hidden": "true" }), `The engine did not start: ${(e as Error).message}`);
    document.body.dataset.ready = "error";
  }
}

// Controls -----------------------------------------------------------------------------------------------

function setupControls(): void {
  const scopeSelect = $<HTMLSelectElement>("scope");
  replace(
    scopeSelect,
    state.info.scopes.map((s) => h("option", { value: s.id, selected: s.id === state.scope }, `${s.id}: ${s.description}`)),
  );
  scopeSelect.addEventListener("change", () => {
    state.scope = scopeSelect.value;
    void prepare();
  });

  const questionSelect = $<HTMLSelectElement>("question");
  replace(
    questionSelect,
    state.info.questions.map((q) => h("option", { value: q.id, selected: q.id === state.question }, `${q.id}  ${q.question}`)),
  );
  questionSelect.addEventListener("change", () => {
    state.question = questionSelect.value;
    void prepare();
  });

  $("walk").addEventListener("click", () => void walk());
  $("step").addEventListener("click", () => void step());
  $("restart").addEventListener("click", () => void prepare());
  $<HTMLFormElement>("find-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $<HTMLInputElement>("find-text");
    const text = input.value;
    if (!text.trim()) return;
    void run([{ op: "find", text, k: Math.min(5, state.card.limits.max_items_per_call) }]);
  });
  $<HTMLFormElement>("answer-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const box = $<HTMLTextAreaElement>("answer-text");
    void run([{ op: "answer", text: box.value, cites: [...state.cites] }]).then(async () => {
      const last = state.outcomes[state.outcomes.length - 1];
      // A recorded answer shows under Answer with its path; the composer starts empty again.
      if (last?.call.op === "answer" && !last.error) {
        box.value = "";
        state.cites = [];
      }
      await afterAnswer();
    });
  });
}

/** A fresh agent for the chosen scope, with the chosen question's walk queued. */
async function prepare(): Promise<void> {
  if (state.busy) return;
  const url = new URL(location.href);
  url.searchParams.set("scope", state.scope);
  url.searchParams.set("q", state.question);
  history.replaceState(null, "", url);
  await engine.restart(state.scope);
  const [card, region, plan] = await Promise.all([
    engine.card(state.scope),
    engine.region(state.scope),
    engine.plan(state.scope, state.question),
  ]);
  Object.assign(state, {
    card,
    region,
    outcomes: [],
    queue: plan.calls,
    plan: plan.question,
    answered: false,
    selected: null,
    previous: null,
    cites: [],
    why: null,
    tampered: null,
    receipts: { entries: [], breaksAt: null },
  });
  $<HTMLTextAreaElement>("answer-text").value = "";
  render();
}

// Walking ------------------------------------------------------------------------------------------------

const pause = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, reducedMotion.matches ? 0 : ms));

async function walk(): Promise<void> {
  if (state.busy) return;
  state.busy = true;
  render();
  try {
    while (state.queue.length || (state.plan && !state.answered)) {
      await stepOnce();
      await pause(STEP_MS);
    }
  } finally {
    state.busy = false;
    render();
  }
}

async function step(): Promise<void> {
  if (state.busy) return;
  state.busy = true;
  try {
    await stepOnce();
  } finally {
    state.busy = false;
    render();
  }
}

async function stepOnce(): Promise<void> {
  const next = state.queue.shift();
  if (next) {
    await runOne(next);
    return;
  }
  if (state.plan && !state.answered) {
    // The written walk is done. Answer with what the agent was shown: the question's answer when the
    // walk reached everything it needs, and a plain "not in full" when the scope kept some of it out.
    const answer = honestAnswer(state.plan, lastSeen());
    await runOne({ op: "answer", text: answer.text, cites: answer.cites });
    await afterAnswer();
  }
}

async function afterAnswer(): Promise<void> {
  state.answered = true;
  const last = state.outcomes[state.outcomes.length - 1];
  if (last && last.call.op === "answer" && !last.error) {
    await runOne({ op: "why", answer_id: (last.result as AnswerResult).answer_id });
  }
  render();
}

async function run(calls: Call[]): Promise<void> {
  if (state.busy) return;
  state.busy = true;
  try {
    for (const call of calls) await runOne(call);
  } finally {
    state.busy = false;
    render();
  }
}

async function runOne(call: Call): Promise<void> {
  const outcome = await engine.call(state.scope, call);
  state.outcomes.push(outcome);
  if (call.op === "why" && !outcome.error) state.why = outcome.result as WhyResult;
  state.receipts = await engine.receipts(state.scope);
  state.tampered = null;
  render();
  const log = $("log");
  log.lastElementChild?.scrollIntoView({ block: "nearest", behavior: reducedMotion.matches ? "auto" : "smooth" });
}

function lastSeen(): string[] {
  for (let i = state.outcomes.length - 1; i >= 0; i--) {
    const o = state.outcomes[i] as Outcome;
    if (o.session) return o.seen;
  }
  return [];
}

function lastWalked(): Edge[] {
  for (let i = state.outcomes.length - 1; i >= 0; i--) {
    const o = state.outcomes[i] as Outcome;
    if (o.session) return o.walked;
  }
  return [];
}

function sessionOpen(): boolean {
  const last = state.outcomes[state.outcomes.length - 1];
  return Boolean(last?.session);
}

// Rendering ----------------------------------------------------------------------------------------------

function render(): void {
  renderControls();
  renderRegion();
  renderSky();
  renderNode();
  renderBudget();
  renderLog();
  renderAnswer();
  renderReceipts();
}

function renderControls(): void {
  const done = !state.queue.length && (!state.plan || state.answered);
  $<HTMLButtonElement>("walk").disabled = state.busy || done;
  $<HTMLButtonElement>("step").disabled = state.busy || done;
  $<HTMLButtonElement>("restart").disabled = state.busy;
  const open = sessionOpen();
  for (const id of ["find-text", "find-go", "answer-text", "answer-go"]) {
    ($(id) as HTMLInputElement | HTMLButtonElement).disabled = state.busy || !open;
  }
  const total = state.plan ? state.plan.walk.length + 1 : 0;
  const left = state.queue.length;
  $("progress").textContent = state.plan
    ? done
      ? "Walk done. Keep walking by hand: pick a node, or find something."
      : left === total
        ? `${plural(total + 2, "call")} queued: begin, the written walk, then answer and why.`
        : `${plural(left + (state.answered ? 0 : 2), "call")} left.`
    : "";
}

function renderRegion(): void {
  const c = state.card;
  replace(
    $("region-head"),
    h("p", { class: "lede" }, c.summary),
    h(
      "p",
      { class: "counts mono" },
      h("span", {}, `${fmt.format(c.nodes.visible)} of ${fmt.format(c.nodes.total)} nodes`),
      h("span", {}, `${fmt.format(c.edges.visible)} of ${fmt.format(c.edges.total)} edges`),
    ),
  );

  replace(
    $("labels"),
    c.labels.map((l) =>
      h(
        "li",
        { class: l.visible ? "is-in" : "is-out" },
        h("span", { class: "mono name" }, l.label),
        l.visible
          ? h(
              "span",
              { class: "detail" },
              l.hidden.length
                ? ["Hidden fields: ", h("span", { class: "mono" }, l.hidden.join(", "))]
                : "Every field visible",
            )
          : h("span", { class: "detail" }, "Outside the scope: not found, not followed, not shown"),
      ),
    ),
  );

  replace(
    $("relationships"),
    c.relationships.map((r) =>
      h(
        "li",
        { class: r.allowed ? "is-in" : "is-out" },
        h("span", { class: "mono name" }, r.type),
        h("span", { class: "detail mono" }, `${r.from.join("|")} ${arrow(r.allowed)} ${r.to.join("|")}`),
        h("span", { class: "detail" }, r.allowed ? `${r.visible} of ${r.edges} edges` : "not followed"),
      ),
    ),
  );

  const lim = c.limits;
  replace(
    $("limits"),
    h("li", {}, h("span", { class: "mono name" }, "hops"), `${lim.max_hops_per_session} per question`),
    h("li", {}, h("span", { class: "mono name" }, "items"), `${lim.max_items_per_session} per question, ${lim.max_items_per_call} per call`),
    h("li", {}, h("span", { class: "mono name" }, "characters"), `${fmt.format(lim.max_chars_per_session)} per question`),
  );
  $("scope-file-name").textContent = `scopes/${c.id}.toml`;
  $("scope-file").textContent = c.toml;
}

function arrow(allowed: string | null): string {
  if (allowed === "both") return "<->";
  if (allowed === "out") return "->";
  if (allowed === "in") return "<-";
  return "x";
}

function scene(): SkyScene {
  const why = state.why;
  return {
    nodes: state.region.nodes,
    edges: state.region.edges,
    seen: new Set(lastSeen()),
    walked: lastWalked(),
    path: why ? { nodes: why.path.nodes.map((n) => n.id), edges: why.path.edges } : null,
    selected: state.selected,
  };
}

function renderSky(): void {
  if (sky) sky.update(scene());
  else sky = mountSky($("sky"), scene(), { select: (id) => void select(id) });
}

async function select(nodeId: string): Promise<void> {
  if (state.selected !== nodeId) {
    state.previous = state.selected;
    state.selected = nodeId;
  }
  render();
  $("node").scrollIntoView({ block: "nearest", behavior: reducedMotion.matches ? "auto" : "smooth" });
}

let nodeToken = 0;

function renderNode(): void {
  const host = $("node");
  const id = state.selected;
  if (!id) {
    replace(host, h("p", { class: "faint" }, "Pick a mark above, or a node in the walk, to see it as this agent does."));
    return;
  }
  const token = ++nodeToken;
  void engine.node(state.scope, id).then((detail) => {
    if (token === nodeToken) drawNode(host, id, detail);
  });
}

function drawNode(host: HTMLElement, id: string, d: NodeDetail | null): void {
  if (!d) {
    replace(host, h("p", {}, `No node ${id}.`));
    return;
  }
  const open = sessionOpen() && !state.busy;
  const goal = state.plan?.question ?? "";
  const k = Math.min(5, state.card.limits.max_items_per_call);
  const prev = state.previous;
  const cited = state.cites.includes(id);
  const visibleEdges = d.edges.filter((e) => e.in_scope);
  const hiddenEdges = d.edges.length - visibleEdges.length;
  replace(
    host,
    h(
      "div",
      { class: "node-head" },
      h("span", { class: "mono id" }, id),
      h("span", { class: `tag ${d.in_scope ? "is-in" : "is-out"}` }, d.in_scope ? "in scope" : "outside the scope"),
    ),
    d.in_scope
      ? [
          h(
            "dl",
            { class: "props" },
            Object.entries(d.props).map(([k2, v]) => [h("dt", { class: "mono" }, k2), h("dd", {}, String(v))]),
          ),
          d.hidden_props.length
            ? h("p", { class: "hidden-note" }, "Hidden from this agent: ", h("span", { class: "mono" }, d.hidden_props.join(", ")))
            : null,
          h(
            "p",
            { class: "faint" },
            `${plural(visibleEdges.length, "edge")} this agent may follow`,
            hiddenEdges ? `, ${hiddenEdges} it may not.` : ".",
          ),
        ]
      : h(
          "p",
          { class: "hidden-note" },
          `This agent cannot see ${labelOf(id)} nodes. Ask for it anyway and the engine refuses, with a receipt.`,
        ),
    h(
      "div",
      { class: "actions" },
      h("button", { type: "button", disabled: !open, onclick: () => void run([{ op: "neighbors", node_id: id }]) }, "Neighbors"),
      h(
        "button",
        { type: "button", disabled: !open || !goal, onclick: () => void run([{ op: "next_hop", node_id: id, goal, k }]) },
        "Next hop",
      ),
      prev && prev !== id
        ? h(
            "button",
            { type: "button", disabled: !open, onclick: () => void run([{ op: "path", from_id: prev, to_id: id, max_hops: 4 }]) },
            `Path from ${keyOf(prev)}`,
          )
        : null,
      h(
        "button",
        {
          type: "button",
          disabled: !open,
          "aria-pressed": cited ? "true" : "false",
          onclick: () => {
            state.cites = cited ? state.cites.filter((c) => c !== id) : [...state.cites, id];
            render();
          },
        },
        cited ? "Cited" : "Cite",
      ),
    ),
    open ? null : h("p", { class: "faint small" }, "Start a walk to act on this node."),
  );
}

function renderBudget(): void {
  const last = [...state.outcomes].reverse().find((o) => o.budget);
  replace(
    $("budget"),
    budgetMeters(state.card.limits, last?.budget ?? null).map((m) =>
      h(
        "div",
        { class: `meter${m.full ? " is-full" : ""}` },
        h("span", { class: "mono name" }, m.name),
        h(
          "span",
          {
            class: "bar",
            role: "meter",
            "aria-valuemin": 0,
            "aria-valuemax": m.total,
            "aria-valuenow": m.used,
            "aria-valuetext": `${fmt.format(m.used)} of ${fmt.format(m.total)} ${m.name} used`,
            "aria-label": `${m.name} used`,
          },
          h("span", { class: "fill", style: `width:${(100 * m.share).toFixed(2)}%` }),
        ),
        h(
          "span",
          { class: "mono value" },
          h("span", { class: "used" }, fmt.format(m.used)),
          ` of ${fmt.format(m.total)}`,
          m.full ? h("span", { class: "spent" }, " spent") : null,
        ),
      ),
    ),
  );
}

function renderLog(): void {
  const log = $("log");
  if (!state.outcomes.length) {
    replace(log, h("li", { class: "faint empty" }, "No calls yet. Press Walk to run the question's written walk, or Step to go one call at a time."));
    return;
  }
  replace(log, state.outcomes.map((o, i) => callView(o, i)));
}

function reasonTag(o: Outcome): HTMLElement {
  const reason = o.receipt?.reason ?? (o.error ? "REFUSED" : "OK");
  const word = reason === "OK" ? "ok" : reason === "REFUSED" ? "refused" : "budget reached";
  const cls = reason === "OK" ? "is-good" : reason === "REFUSED" ? "is-bad" : "is-warn";
  return h("span", { class: `tag ${cls}` }, h("span", { class: "dot", "aria-hidden": "true" }), word);
}

function callArgs(c: Call): string {
  switch (c.op) {
    case "begin":
      return c.question;
    case "find":
      return `"${c.text}"${c.labels ? ` in ${c.labels.join(", ")}` : ""}, k ${c.k ?? 5}`;
    case "neighbors":
      return `${c.node_id}${c.types ? ` by ${c.types.join(", ")}` : ""}`;
    case "next_hop":
      return `${c.node_id} toward the question`;
    case "path":
      return `${c.from_id} to ${c.to_id}, ${c.max_hops ?? 4} hops at most`;
    case "answer":
      return c.cites.length ? `citing ${c.cites.join(", ")}` : "citing nothing";
    case "why":
      return "the answer's path";
    case "end":
      return "";
  }
}

function callView(o: Outcome, i: number): HTMLElement {
  return h(
    "li",
    { class: `call${o.error ? " is-refused" : ""}` },
    h(
      "div",
      { class: "call-head" },
      h("span", { class: "mono idx" }, String(i + 1).padStart(2, "0")),
      h("span", { class: "mono tool" }, o.call.op),
      reasonTag(o),
      h("span", { class: "args" }, callArgs(o.call)),
    ),
    o.error ? h("p", { class: "refusal" }, o.error) : resultView(o),
  );
}

function nodeLink(n: { id: string; title: string }): HTMLElement {
  return h(
    "button",
    { type: "button", class: `node-link${state.selected === n.id ? " is-selected" : ""}`, onclick: () => void select(n.id) },
    h("span", { class: "mono key" }, n.id),
    h("span", { class: "title" }, n.title.startsWith(keyOf(n.id)) ? n.title.slice(keyOf(n.id).length).trim() : n.title),
  );
}

function edgeLine(e: EdgeView): HTMLElement {
  return h(
    "li",
    {},
    h("span", { class: "mono rel" }, e.direction === "out" ? `${e.type} ->` : `<- ${e.type}`),
    nodeLink(e.node),
    e.score !== null ? h("span", { class: "mono faint score" }, e.score.toFixed(4)) : null,
  );
}

function note(message: string | null): HTMLElement | null {
  return message ? h("p", { class: "note" }, message) : null;
}

function resultView(o: Outcome): HTMLElement | null {
  const r = o.result;
  switch (o.call.op) {
    case "begin": {
      const lim = o.limits;
      return h("p", { class: "faint" }, `Budget: ${lim.max_hops_per_session} hops, ${lim.max_items_per_session} items, ${fmt.format(lim.max_chars_per_session)} characters.`);
    }
    case "find": {
      const f = r as FindResult;
      return h("div", {}, f.nodes.length ? h("ul", { class: "found" }, f.nodes.map((n: NodeView) => h("li", {}, nodeLink(n)))) : h("p", { class: "faint" }, "Nothing found in scope."), note(f.message));
    }
    case "neighbors": {
      const n = r as NeighborsResult;
      return h(
        "div",
        {},
        n.edges.length ? h("ul", { class: "edges" }, n.edges.map(edgeLine)) : h("p", { class: "faint" }, "No edges this agent may follow."),
        n.more ? h("p", { class: "faint" }, `${n.more} more not returned.`) : null,
        note(n.message),
      );
    }
    case "next_hop": {
      const n = r as NextHopResult;
      return h("div", {}, n.edges.length ? h("ul", { class: "edges" }, n.edges.map(edgeLine)) : h("p", { class: "faint" }, "No next hop in scope."), note(n.message));
    }
    case "path": {
      const p = r as PathResult;
      return h("div", {}, p.path ? chain(p.path) : h("p", { class: "faint" }, "No path inside the scope."), note(p.message));
    }
    case "answer": {
      const a = r as AnswerResult;
      return h("div", {}, h("p", { class: "faint" }, `Recorded as answer ${a.answer_id.slice(0, 8)}. Its text is under Answer.`), note(a.message));
    }
    case "why": {
      const w = r as WhyResult;
      return h(
        "div",
        {},
        h(
          "p",
          { class: "faint" },
          `A path of ${plural(w.path.nodes.length, "node")}${w.path.edges.length ? ` and ${plural(w.path.edges.length, "edge")}` : ""}, drawn under Answer.`,
        ),
        note(w.message),
      );
    }
    case "end": {
      const s = r as SessionSummary;
      return h("p", { class: "faint" }, `${plural(s.steps, "step")}, ${plural(s.items, "item")}, ${fmt.format(s.chars)} characters, ${plural(s.hops, "hop")}.`);
    }
  }
}

/** A why path or a found path as a chain: node, edge, node. */
function chain(path: PathView): HTMLElement {
  if (!path.nodes.length) return h("p", { class: "faint" }, "No nodes.");
  const used = new Set<number>();
  return h(
    "ol",
    { class: "chain", "aria-label": "Path, in order" },
    path.nodes.map((n, i) => {
      let join: HTMLElement | null = null;
      if (i > 0) {
        const prev = path.nodes[i - 1] as NodeView;
        const idx = path.edges.findIndex(([a, , b], j) => !used.has(j) && ((a === prev.id && b === n.id) || (a === n.id && b === prev.id)));
        if (idx >= 0) {
          used.add(idx);
          const [a, t] = path.edges[idx] as Edge;
          join = h("span", { class: "mono join" }, a === prev.id ? `${t} ->` : `<- ${t}`);
        } else {
          join = h("span", { class: "join gap", title: "Not joined by a walked edge: found by search" }, "found by search");
        }
      }
      return h("li", {}, join, nodeLink(n));
    }),
  );
}

function renderAnswer(): void {
  const why = state.why;
  replace(
    $("why"),
    why
      ? [
          h("blockquote", {}, why.text),
          h("p", { class: "faint" }, "It rests on these nodes, joined over the edges this session walked:"),
          chain(why.path),
        ]
      : h("p", { class: "faint" }, "The agent's answer and the path it rests on show here when the walk ends."),
  );
  replace(
    $("cites"),
    state.cites.length
      ? state.cites.map((id) =>
          h(
            "li",
            {},
            h("span", { class: "mono" }, id),
            h(
              "button",
              {
                type: "button",
                class: "quiet",
                "aria-label": `Stop citing ${id}`,
                disabled: state.busy,
                onclick: () => {
                  state.cites = state.cites.filter((c) => c !== id);
                  render();
                },
              },
              "remove",
            ),
          ),
        )
      : h("li", { class: "faint" }, "Nothing cited yet. Pick a node and press Cite."),
  );
}

function renderReceipts(): void {
  const { entries, breaksAt } = state.receipts;
  const t = state.tampered;
  replace(
    $("chain-status"),
    entries.length
      ? breaksAt === null
        ? [h("span", { class: "tag is-good" }, h("span", { class: "dot", "aria-hidden": "true" }), "chain holds"), ` ${plural(entries.length, "entry", "entries")}, each hashed with the one before.`]
        : [h("span", { class: "tag is-bad" }, "chain broken"), ` at entry ${breaksAt + 1}.`]
      : h("span", { class: "faint" }, "Every call, refused or not, leaves a receipt here."),
    entries.length
      ? h(
          "span",
          { class: "tamper" },
          h(
            "button",
            {
              type: "button",
              class: "quiet",
              onclick: async () => {
                const index = Math.floor(entries.length / 2);
                state.tampered = { index, breaksAt: await engine.tamper(state.scope, index) };
                renderReceipts();
              },
            },
            "Edit one in a copy",
          ),
          t ? ` Changed entry ${t.index + 1} in a copy: the chain ${t.breaksAt === null ? "still holds (unexpected)" : `breaks at entry ${t.breaksAt + 1}`}.` : null,
        )
      : null,
  );
  replace(
    $("receipts"),
    entries.map((e) =>
      h(
        "li",
        { class: e.index === t?.index ? "is-tampered" : "" },
        h(
          "details",
          {},
          h(
            "summary",
            {},
            h("span", { class: "mono idx" }, String(e.index + 1).padStart(2, "0")),
            h("span", { class: "mono tool" }, e.tool),
            h("span", { class: "mono reason" }, e.reason),
            h("span", { class: "mono hash", title: `entry ${e.entry_hash}\nprev ${e.prev_hash}` }, `${e.entry_hash.slice(0, 10)} <- ${e.prev_hash.slice(0, 10)}`),
          ),
          h("pre", { class: "mono" }, JSON.stringify(e.body, null, 2)),
        ),
      ),
    ),
  );
}

void start();
