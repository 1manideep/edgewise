// The explorer page: pick a scope and a question, walk the demo store as that scope's agent, and see
// what it can see, what it was refused, what it cost, and the receipts it left.

import "@fontsource/inter/latin-400.css";
import "@fontsource/instrument-serif/latin-400-italic.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "./styles.css";

import type { Call, Info, Outcome, Receipts, Region, ScopeCard } from "./app/explorer.ts";
import { honestAnswer } from "./app/answer.ts";
import { budgetMeters } from "./app/meters.ts";
import { playback, visibleSky, walkSteps } from "./app/skyview.ts";
import { RELATE_WASM } from "./app/version.ts";
import { connect } from "./client.ts";
import type { Edge } from "./engine/provenance.ts";
import type { NodeDetail } from "./engine/region.ts";
import type { DemoQuestion } from "./engine/relate.ts";
import type {
  AnswerResult,
  EdgeView,
  FindResult,
  NodeView,
  Opening,
  PathResult,
  PathView,
  WalkResult,
  WhyResult,
} from "./engine/walker.ts";
import { fmt, h, keyOf, labelOf, plural, replace } from "./ui/dom.ts";
import { STAR_KINDS, starCss } from "../../ui/src/components/sky.ts";
import { canDrawNightSky, mountSky, type MountSky, type SceneWalk, type Sky, type SkyScene } from "./ui/sky.ts";

/** The question a first visit opens on: a walk of several hops, so the sky draws a real constellation. */
const FIRST_QUESTION = "q09";
/** The scope a first visit opens on, where the world has it: it shows the boundary best. */
const FIRST_SCOPE = "no-people";
/** The worlds the page can open, picked by URL only (`?world=relate`). Without one it opens the demo. The
 * other worlds carry no written questions: their agents walk by hand. */
const WORLDS = new Map([
  ["demo", "demo.bundle.json"],
  ["relate", "relate.bundle.json"],
  ["v2", "v2.bundle.json"],
]);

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
  /** The walk as the sky draws it. A new one replays; the same one keeps drawing. */
  skyWalk: SceneWalk | null;
  /** Stars to pulse once: what a call done by hand just showed. */
  flash: { ids: string[]; seq: number } | null;
  /** A walk being played back: its calls are done, and the page shows them one by one with the sky. */
  playing: { done: number; total: number } | null;
}

/** A call the engine has answered, with the receipts as they stood after it. */
interface Done {
  outcome: Outcome;
  receipts: Receipts;
}

let state: State;
let sky: Sky | null = null;
/** Which sky fills the slot: the night sky, or the ledger where it cannot draw. */
let skyKind: "night" | "ledger" | null = null;
let walkSeq = 0;
let flashSeq = 0;
/** Bumped by Start over and by a new scope or question, so a playback still running stops showing calls. */
let epoch = 0;

// Start --------------------------------------------------------------------------------------------------

async function start(): Promise<void> {
  const status = $("status");
  try {
    const params = new URLSearchParams(location.search);
    const world = WORLDS.get(params.get("world") ?? "") ?? (WORLDS.get("demo") as string);
    const bundleUrl = new URL(world, document.baseURI).href;
    const t0 = performance.now();
    const { info, timings } = await engine.open(bundleUrl);
    const ready = performance.now() - t0;
    const scope =
      info.scopes.find((s) => s.id === params.get("scope"))?.id ??
      info.scopes.find((s) => s.id === FIRST_SCOPE)?.id ??
      (info.scopes[0]?.id as string);
    // An empty id when the world has no written questions: the page then walks by hand only.
    const question =
      info.questions.find((q) => q.id === params.get("q"))?.id ??
      info.questions.find((q) => q.id === FIRST_QUESTION)?.id ??
      info.questions[0]?.id ??
      "";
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
      skyWalk: null,
      flash: null,
      playing: null,
    };
    replace(
      status,
      h("span", { class: "dot is-good", "aria-hidden": "true" }),
      `Relate ${RELATE_WASM} in this tab: ${fmt.format(info.load.nodes)} nodes, ${fmt.format(info.load.edges)} edges, ready in ${fmt.format(Math.round(ready))} ms `,
      h(
        "span",
        { class: "faint" },
        `(engine ${fmt.format(Math.round(timings.wasm))}, store ${fmt.format(Math.round(timings.bundle))}, load ${fmt.format(Math.round(timings.load))})`,
      ),
    );
    document.body.dataset.ready = "true";
    (window as unknown as { explorerTimings: unknown }).explorerTimings = { ...timings, ready };
    setupControls();
    await prepare();
    void loadSky();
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
    state.info.scopes.map((s) => h("option", { value: s.id, selected: s.id === state.scope, title: s.description }, s.id)),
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
    showQuestion();
    void prepare();
  });
  // A world without written questions has nothing to pick here.
  if (!state.info.questions.length) ($("controls").querySelector(".field") as HTMLElement).style.display = "none";
  showQuestion();

  $("walk").addEventListener("click", () => {
    // On a phone the sky sits above the controls: bring it into view so the walk is seen as it is drawn.
    if (!wide.matches && skyKind === "night") $("sky").scrollIntoView({ block: "start", behavior: reducedMotion.matches ? "auto" : "smooth" });
    void walk();
  });
  $("step").addEventListener("click", () => void step());
  $("restart").addEventListener("click", () => void prepare());
  $<HTMLFormElement>("find-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $<HTMLInputElement>("find-text");
    const text = input.value;
    if (!text.trim()) return;
    void run([{ op: "find", text }]);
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

/** The picked question in full, over its select, which a long question would cut short. */
function showQuestion(): void {
  const q = state.info.questions.find((x) => x.id === state.question);
  replace($("question-text"), h("span", { class: "mono qid" }, state.question), " ", q?.question ?? "");
}

/** A fresh agent for the chosen scope, with the chosen question's walk queued. */
async function prepare(): Promise<void> {
  if (state.busy) return;
  epoch += 1;
  const url = new URL(location.href);
  url.searchParams.set("scope", state.scope);
  if (state.question) url.searchParams.set("q", state.question);
  else url.searchParams.delete("q");
  history.replaceState(null, "", url);
  await engine.restart(state.scope);
  const [card, region, plan] = await Promise.all([
    engine.card(state.scope),
    engine.region(state.scope),
    state.question ? engine.plan(state.scope, state.question) : null,
  ]);
  Object.assign(state, {
    card,
    region,
    outcomes: [],
    queue: plan?.calls ?? [],
    plan: plan?.question ?? null,
    answered: false,
    selected: null,
    previous: null,
    cites: [],
    why: null,
    tampered: null,
    receipts: { entries: [], breaksAt: null },
    skyWalk: null,
    flash: null,
    playing: null,
  });
  $<HTMLTextAreaElement>("answer-text").value = "";
  render();
}

// Walking ------------------------------------------------------------------------------------------------
//
// Walk runs every call first, then plays them back: each call shows in the log as the sky draws it, at
// the pace in app/skyview.ts. Step, and anything done by hand, shows at once and makes the new stars pulse.

const later = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, Math.max(0, ms)));

async function walk(): Promise<void> {
  if (state.busy) return;
  state.busy = true;
  const mine = epoch;
  render();
  try {
    const done: Done[] = [];
    while (state.queue.length) done.push(await compute(state.queue.shift() as Call));
    if (state.plan && !state.answered) {
      // The written walk is done. Answer with what the agent was shown: the question's answer when the
      // walk reached everything it needs, and a plain "not in full" when the scope kept some of it out.
      const answer = honestAnswer(state.plan, seenIn([...state.outcomes, ...done.map((d) => d.outcome)]));
      const recorded = await compute({ op: "answer", text: answer.text, cites: answer.cites });
      done.push(recorded);
      state.answered = true;
      if (!recorded.outcome.error) {
        done.push(await compute({ op: "why", answer_id: (recorded.outcome.result as AnswerResult).answer_id }));
      }
    }
    await play(done, mine);
  } finally {
    state.busy = false;
    state.playing = null;
    render();
  }
}

/** Shows finished calls one by one, each when the sky draws it. */
async function play(done: Done[], mine: number): Promise<void> {
  if (!done.length) return;
  const steps = walkSteps([...state.outcomes, ...done.map((d) => d.outcome)]);
  const shown = steps.slice(0, state.outcomes.length);
  const pb = playback(shown, steps.slice(state.outcomes.length));
  const why = done.find((d) => d.outcome.call.op === "why" && !d.outcome.error)?.outcome.result as WhyResult | undefined;
  const still = reducedMotion.matches;
  state.skyWalk = {
    id: `walk-${++walkSeq}`,
    steps: pb.steps,
    times: still ? null : pb.times,
    path: (why ?? state.why)?.path.edges ?? [],
  };
  state.playing = { done: 0, total: done.length };
  render();
  const t0 = performance.now();
  for (const [k, d] of done.entries()) {
    if (!still) await later(t0 + (pb.reveal[k] as number) - performance.now());
    if (mine !== epoch) return;
    commit(d);
    state.playing = { done: k + 1, total: done.length };
    render();
    showLatest();
  }
}

async function step(): Promise<void> {
  if (state.busy) return;
  const next = state.queue.shift();
  if (next) {
    await run([next]);
    return;
  }
  if (state.plan && !state.answered) {
    const answer = honestAnswer(state.plan, seenIn(state.outcomes));
    await run([{ op: "answer", text: answer.text, cites: answer.cites }]);
    await afterAnswer();
  }
}

async function afterAnswer(): Promise<void> {
  state.answered = true;
  const last = state.outcomes[state.outcomes.length - 1];
  if (last && last.call.op === "answer" && !last.error) {
    await run([{ op: "why", answer_id: (last.result as AnswerResult).answer_id }]);
  }
  render();
}

/** Calls made one at a time: each shows at once, and the sky lights what it showed. */
async function run(calls: Call[]): Promise<void> {
  if (state.busy) return;
  state.busy = true;
  const mine = epoch;
  try {
    for (const call of calls) {
      const d = await compute(call);
      if (mine !== epoch) return;
      const before = new Set(seenIn(state.outcomes));
      commit(d);
      const why = d.outcome.call.op === "why" && !d.outcome.error ? (d.outcome.result as WhyResult) : null;
      const lit = why ? why.path.nodes.map((n) => n.id) : d.outcome.seen.filter((id) => !before.has(id));
      state.skyWalk = {
        id: `walk-${++walkSeq}`,
        steps: walkSteps(state.outcomes),
        times: null,
        path: state.why?.path.edges ?? [],
      };
      if (lit.length) state.flash = { ids: lit, seq: ++flashSeq };
      render();
      showLatest();
    }
  } finally {
    state.busy = false;
    render();
  }
}

async function compute(call: Call): Promise<Done> {
  const outcome = await engine.call(state.scope, call);
  return { outcome, receipts: await engine.receipts(state.scope) };
}

function commit(d: Done): void {
  state.outcomes.push(d.outcome);
  if (d.outcome.call.op === "why" && !d.outcome.error) state.why = d.outcome.result as WhyResult;
  state.receipts = d.receipts;
  state.tampered = null;
}

/** Keeps the newest call in view. Where the walk has its own scroll, that scrolls; the page itself never jumps. */
function showLatest(): void {
  const panel = $("walk-section");
  if (panel.scrollHeight <= panel.clientHeight + 1) return;
  const answered = Boolean(state.why) && state.outcomes[state.outcomes.length - 1]?.call.op === "why";
  const target = answered ? $("answer-title") : $("log").lastElementChild;
  if (!(target instanceof HTMLElement)) return;
  const top = target.getBoundingClientRect().top - panel.getBoundingClientRect().top + panel.scrollTop;
  const pinned = $("budget-block").offsetHeight;
  if (answered) {
    // The walk ends on its answer: bring it up under the budget.
    panel.scrollTo({ top: Math.max(0, top - pinned - 8), behavior: reducedMotion.matches ? "auto" : "smooth" });
    return;
  }
  const bottom = top + target.offsetHeight;
  const view = panel.scrollTop + panel.clientHeight;
  if (bottom > view - 12 || top < panel.scrollTop + pinned) {
    panel.scrollTo({ top: Math.max(0, Math.min(top - pinned - 8, bottom - panel.clientHeight + 24)), behavior: reducedMotion.matches ? "auto" : "smooth" });
  }
}

/** Everything the session had been shown by the last of these calls. */
function seenIn(outcomes: readonly Outcome[]): string[] {
  for (let i = outcomes.length - 1; i >= 0; i--) {
    const o = outcomes[i] as Outcome;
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

/** A question is open: it has started and has not been answered. Any call starts one; only an open one
 * can be answered. */
function questionOpen(): boolean {
  const last = state.outcomes[state.outcomes.length - 1];
  return Boolean(last?.session) && !last?.ended;
}

// Rendering ----------------------------------------------------------------------------------------------

function render(): void {
  renderControls();
  renderRegion();
  renderLegend();
  renderNode();
  renderBudget();
  renderLog();
  renderAnswer();
  renderReceipts();
  // Last: the sky keeps its stars clear of the panels, so it measures them once they are drawn.
  renderSky();
}

function renderControls(): void {
  const done = !state.queue.length && (!state.plan || state.answered);
  $<HTMLButtonElement>("walk").disabled = state.busy || done;
  $<HTMLButtonElement>("step").disabled = state.busy || done;
  $<HTMLButtonElement>("restart").disabled = state.busy;
  $<HTMLSelectElement>("scope").disabled = state.busy;
  $<HTMLSelectElement>("question").disabled = state.busy;
  // Find works at any time: with no question open, it starts one. Only an open question can be answered.
  const open = questionOpen();
  for (const id of ["find-text", "find-go"]) ($(id) as HTMLInputElement | HTMLButtonElement).disabled = state.busy;
  for (const id of ["answer-text", "answer-go"]) {
    ($(id) as HTMLInputElement | HTMLButtonElement).disabled = state.busy || !open;
  }
  const total = state.plan ? state.plan.walk.length : 0;
  const left = state.queue.length;
  const p = state.playing;
  $("progress").textContent = p
    ? `Walking: ${p.done} of ${plural(p.total, "call")} shown.`
    : state.plan
    ? done
      ? `Walk done. Keep going by hand: pick a ${skyKind === "ledger" ? "mark" : "star"}, or find something.`
      : left === total
        ? `${plural(total + 2, "call")} queued: the written walk, then answer and why.`
        : `${plural(left + (state.answered ? 0 : 2), "call")} left.`
    : state.info.questions.length
      ? ""
      : `Walk by hand: pick a ${skyKind === "ledger" ? "mark" : "star"}, or find something.`;
}

function renderRegion(): void {
  const c = state.card;
  const out = c.labels.filter((l) => !l.visible);
  replace(
    $("region-head"),
    h("p", { class: "lede" }, c.description),
    h(
      "p",
      { class: "counts mono" },
      h("b", {}, fmt.format(c.nodes.visible)),
      ` of ${fmt.format(c.nodes.total)} nodes, `,
      h("b", {}, fmt.format(c.edges.visible)),
      ` of ${fmt.format(c.edges.total)} edges inside the grant`,
    ),
    out.length
      ? h(
          "p",
          { class: "outside" },
          h("span", { class: "mono label" }, "Outside the grant"),
          out.map((l) =>
            h(
              "button",
              {
                type: "button",
                class: "quiet",
                title: `Pick a ${l.label} node and ask for it anyway`,
                onclick: () => {
                  const first = state.region.nodes.find((n) => n.label === l.label);
                  if (first) void select(first.id);
                },
              },
              `${l.label} ${fmt.format(state.region.nodes.filter((n) => n.label === l.label).length)}`,
            ),
          ),
          h("span", { class: "faint" }, "Try one: the engine refuses, with a receipt."),
        )
      : null,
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

  $("grant-summary").textContent = c.summary;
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
    seen: new Set(seenIn(state.outcomes)),
    walked: lastWalked(),
    path: why ? { nodes: why.path.nodes.map((n) => n.id), edges: why.path.edges } : null,
    selected: state.selected,
    walk: state.skyWalk,
    flash: state.flash,
    insets: insets(),
  };
}

function renderSky(): void {
  sky?.update(scene());
}

/**
 * Fills the sky slot once the engine is ready, so the first walk never waits for it: the night sky, loaded
 * as its own file, or the ledger where the browser cannot draw it or the file does not load.
 */
async function loadSky(): Promise<void> {
  let mount: MountSky = mountSky;
  let kind: "night" | "ledger" = "ledger";
  if (canDrawNightSky()) {
    try {
      mount = await (await import("./ui/night.tsx")).nightSky(scene());
      kind = "night";
    } catch {
      // The ledger draws the same store and walk without WebGL.
    }
  }
  skyKind = kind;
  document.body.dataset.sky = kind;
  // The legend for this sky first: the sky's first frame is measured against it.
  render();
  sky = mount($("sky"), scene(), { select: (id) => void select(id) });
  // When the sky was drawn, after the page was ready: scripts/measure.mjs reports it.
  const timings = (window as unknown as { explorerTimings?: Record<string, number> }).explorerTimings;
  if (timings) timings.sky = performance.now();
  new ResizeObserver(() => renderSky()).observe($("stage"));
  for (const id of ["region", "legend", "console"]) new ResizeObserver(() => renderSky()).observe($(id));
}

const wide = window.matchMedia("(min-width: 1080px)");

/** On a wide screen the sky fills the board and the page's panels sit over it; the sky keeps its stars clear of them. */
function insets(): { top: number; right: number; bottom: number; left: number } {
  if (!wide.matches || skyKind !== "night") return { top: 0, right: 0, bottom: 0, left: 0 };
  const stage = $("stage").getBoundingClientRect();
  const legend = $("legend").getBoundingClientRect();
  const round = (v: number) => Math.max(0, Math.round(v));
  return {
    top: round($("region").getBoundingClientRect().bottom - stage.top + 8),
    right: round(stage.right - $("console").getBoundingClientRect().left),
    // The legend and the hint above it; a picked node's card may cover a few stars without moving the sky.
    // A legend with no box yet (still empty) counts as the strip it will take, and the strip never takes
    // more than a fifth of the sky.
    bottom: round(Math.min(stage.height * 0.2, legend.height ? stage.bottom - legend.top + 40 : 80)),
    left: 24,
  };
}

async function select(nodeId: string | null): Promise<void> {
  if (state.selected !== nodeId) {
    state.previous = state.selected ?? state.previous;
    state.selected = nodeId;
  }
  render();
  if (nodeId && !wide.matches) $("node").scrollIntoView({ block: "nearest", behavior: reducedMotion.matches ? "auto" : "smooth" });
}

/** Each label's chart symbol, as the sky draws it when zoomed in, so colour is never the only signal. */
const SYMBOLS: Record<string, string> = {
  hexagon: '<path d="M8 2.2 13 5.1v5.8L8 13.8 3 10.9V5.1Z"/>',
  circle: '<circle cx="8" cy="8" r="5.4"/>',
  diamond: '<path d="M8 2.2 13.8 8 8 13.8 2.2 8Z"/>',
  square: '<rect x="3" y="3" width="10" height="10" rx=".6"/>',
  triangle: '<path d="M8 2.4 13.8 12.8H2.2Z"/>',
  ring: '<circle cx="8" cy="8" r="5.6"/><circle cx="8" cy="8" r="3.4"/>',
};

function symbol(label: string): HTMLElement {
  const shape = SYMBOLS[STAR_KINDS[label]?.symbol ?? "circle"] ?? SYMBOLS.circle;
  const el = h("span", { class: "sym", "aria-hidden": "true" });
  el.innerHTML = `<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="${starCss(label, 0.85)}" stroke-width="1.1">${shape}<circle cx="8" cy="8" r="1.7" fill="${starCss(label)}" stroke="none"/></svg>`;
  return el;
}

/** What the sky's marks mean: each label's star with its count in the grant, then the walk's two kinds of line. */
function renderLegend(): void {
  const host = $("legend");
  if (skyKind !== "night") {
    replace(
      host,
      skyKind
        ? [
            h("span", {}, h("i", { class: "mark is-in" }), "in scope"),
            h("span", {}, h("i", { class: "mark is-out" }), "outside the scope"),
            h("span", {}, h("i", { class: "mark is-in is-seen" }), "shown to the agent"),
            h("span", {}, h("i", { class: "mark is-in is-path" }), "on the why path"),
          ]
        : null,
    );
    return;
  }
  const visible = visibleSky(state.region.nodes, state.region.edges).nodes;
  const counts = new Map<string, number>();
  for (const n of visible) counts.set(n.label, (counts.get(n.label) ?? 0) + 1);
  const labels = Object.keys(STAR_KINDS).filter((l) => counts.has(l));
  replace(
    host,
    labels.map((l) => h("span", { class: "kind" }, symbol(l), l, h("span", { class: "mono count" }, fmt.format(counts.get(l) ?? 0)))),
    h("span", { class: "line walked" }, h("i", { "aria-hidden": "true" }), "walked"),
    h("span", { class: "line path" }, h("i", { "aria-hidden": "true" }), "answer path"),
  );
}

let nodeToken = 0;

function renderNode(): void {
  const host = $("node");
  const id = state.selected;
  host.classList.toggle("is-open", Boolean(id));
  if (!id) {
    replace(
      host,
      h("p", { class: "hint faint" }, `Pick a ${skyKind === "ledger" ? "mark" : "star"}, or a node in the calls, to see it as this agent does.`),
    );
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
  // A walk or a path starts a question when none is open; a cite needs an open question to answer.
  const free = !state.busy;
  const open = questionOpen() && free;
  const goal = state.plan?.question ?? "";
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
      h(
        "button",
        { type: "button", class: "close", "aria-label": "Close", title: "Close", onclick: () => void select(null) },
        h("span", { "aria-hidden": "true" }, "\u00d7"),
      ),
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
      h("button", { type: "button", disabled: !free, title: "Every link this agent may follow, titles only", onclick: () => void run([{ op: "walk", node: id }]) }, "Walk"),
      h(
        "button",
        {
          type: "button",
          disabled: !free || !goal,
          title: "The links ranked for the question, with their fields",
          onclick: () => void run([{ op: "walk", node: id, goal }]),
        },
        "Walk toward the question",
      ),
      prev && prev !== id
        ? h(
            "button",
            { type: "button", disabled: !free, onclick: () => void run([{ op: "path", from_id: prev, to_id: id, max_hops: 4 }]) },
            `Path from ${keyOf(prev)}`,
          )
        : null,
      h(
        "button",
        {
          type: "button",
          disabled: !open && !cited,
          "aria-pressed": cited ? "true" : "false",
          onclick: () => {
            state.cites = cited ? state.cites.filter((c) => c !== id) : [...state.cites, id];
            if (state.cites.length) $<HTMLDetailsElement>("compose").open = true;
            render();
          },
        },
        cited ? "Cited" : "Cite",
      ),
    ),
    open || state.busy ? null : h("p", { class: "faint small" }, "Walk or find to start a question; cite once one is open."),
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

/** How many calls the log showed last time, so only a call that just arrived fades in. */
let logShown = 0;

function renderLog(): void {
  const log = $("log");
  const from = logShown;
  logShown = state.outcomes.length;
  if (!state.outcomes.length) {
    replace(log, h("li", { class: "faint empty" }, "No calls yet. Press Walk to run the question's written walk, or Step to go one call at a time."));
    return;
  }
  replace(
    log,
    state.outcomes.map((o, i) => {
      const li = callView(o, i);
      if (i >= from) li.classList.add("is-new");
      return li;
    }),
  );
}

function reasonTag(o: Outcome): HTMLElement {
  const reason = o.receipt?.reason ?? (o.error ? "REFUSED" : "OK");
  const word = reason === "OK" ? "ok" : reason === "REFUSED" ? "refused" : "budget reached";
  const cls = reason === "OK" ? "is-good" : reason === "REFUSED" ? "is-bad" : "is-warn";
  return h("span", { class: `tag ${cls}` }, h("span", { class: "dot", "aria-hidden": "true" }), word);
}

function callArgs(c: Call): string {
  switch (c.op) {
    case "find":
      return `"${c.text}"${c.labels ? ` in ${c.labels.join(", ")}` : ""}${c.goal ? " toward the question" : ""}${c.k != null ? `, k ${c.k}` : ""}`;
    case "walk":
      return `${c.node}${c.types ? ` by ${c.types.join(", ")}` : ""}${c.goal ? " toward the question" : ""}`;
    case "path":
      return `${c.from_id} to ${c.to_id}, ${c.max_hops ?? 4} hops at most`;
    case "answer":
      return c.cites.length ? `citing ${c.cites.join(", ")}` : "citing nothing";
    case "why":
      return "the answer's path";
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
    h("details", { class: "reads" }, h("summary", {}, "What the agent reads"), h("pre", { class: "mono" }, o.text)),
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

/** The first result of a question states its whole budget and its region. */
function opening(op: Opening | null): HTMLElement | null {
  if (!op) return null;
  return h(
    "p",
    { class: "faint" },
    `A new question: ${fmt.format(op.region)} nodes in its region; ${plural(op.hops, "hop")}, ${plural(op.nodes, "node")}, ${fmt.format(op.chars)} characters to spend.`,
  );
}

function resultView(o: Outcome): HTMLElement | null {
  const r = o.result;
  switch (o.call.op) {
    case "find": {
      const f = r as FindResult;
      return h(
        "div",
        {},
        opening(o.opening),
        f.nodes.length ? h("ul", { class: "found" }, f.nodes.map((n: NodeView) => h("li", {}, nodeLink(n)))) : h("p", { class: "faint" }, "Nothing found in scope."),
        f.neighbors.length ? h("ul", { class: "edges" }, f.neighbors.map(edgeLine)) : null,
        note(f.message),
      );
    }
    case "walk": {
      const w = r as WalkResult;
      return h(
        "div",
        {},
        opening(o.opening),
        w.edges.length ? h("ul", { class: "edges" }, w.edges.map(edgeLine)) : h("p", { class: "faint" }, "No links this agent may follow."),
        w.more ? h("p", { class: "faint" }, `${w.more} more not returned.`) : null,
        note(w.message),
      );
    }
    case "path": {
      const p = r as PathResult;
      return h("div", {}, opening(o.opening), p.path ? chain(p.path) : h("p", { class: "faint" }, "No path inside the scope."), note(p.message));
    }
    case "answer": {
      const a = r as AnswerResult;
      return h(
        "div",
        {},
        opening(o.opening),
        h(
          "p",
          { class: "faint" },
          `Recorded as answer ${a.answer_id.slice(0, 8)}. The question took ${plural(a.calls, "call")}: ${plural(a.total.nodes, "node")}, ${fmt.format(a.total.chars)} characters, ${plural(a.total.hops, "hop")}. Its text is under Answer.`,
        ),
        note(a.message),
      );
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
