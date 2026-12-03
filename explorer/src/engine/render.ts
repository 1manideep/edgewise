// Results as text, one line per node: what an agent reads (protocol v2). A port of
// src/edgewise/render.py, kept line for line: the walker charges a question's character budget with the
// length of exactly the node lines drawn here, and the parity test compares the text byte for byte.
//
//     result    = header { NL line } [ NL note ] [ NL left ]
//     node-line = ID [ " | " TITLE ] { " | " FIELD ": " VALUE }
//     link-line = "  " ( "-" TYPE "->" | "<-" TYPE "-" ) " " node-line
//
// Characters that would not show (visible.ts) are dropped from titles, values and answer text, and
// escaped in ids.

import { pyLen, pyRstrip, pySlice, pySplit, pyStr } from "./py.ts";
import {
  isAnswer,
  isFind,
  isWalk,
  isWhy,
  type AnswerResult,
  type AnyResult,
  type EdgeView,
  type FindResult,
  type NodeView,
  type PathResult,
  type PathView,
  type ResultBase,
  type WalkResult,
  type WhyResult,
} from "./results.ts";
import type { Schema } from "./schema.ts";
import type { Direction } from "./scope.ts";
import { escapeId, visible } from "./visible.ts";

export const TITLE_CHARS = 100;
// Below these, a result ends with what is left of the budget, so an agent can plan its last calls.
export const LOW_HOPS = 1;
export const LOW_NODES = 5;
export const LOW_CHARS = 2000;

export function clean(text: string): string {
  return pySplit(visible(text)).join(" ").replaceAll("|", "\\|");
}

/** A field value as Python's str() writes it, given its schema type when the schema is known. */
function value(v: unknown, kind: string | undefined): string {
  if (typeof v === "boolean") return v ? "true" : "false";
  return clean(pyStr(v, kind));
}

/** "1 hop", "2 hops": every count an agent reads goes through here. */
export function count(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** A node on one line. A full line adds the fields and keeps the title whole; a title-only line cuts
 * the title at 100 characters. */
export function nodeLine(view: NodeView, full: boolean, schema?: Schema): string {
  let title = pySplit(visible(view.title)).join(" ");
  if (!full && pyLen(title) > TITLE_CHARS) title = `${pyRstrip(pySlice(title, TITLE_CHARS - 3))}...`;
  const parts = [escapeId(view.id)];
  if (title) parts.push(title.replaceAll("|", "\\|"));
  if (full) {
    const kinds = schema?.labels.get(view.label)?.properties ?? {};
    for (const [name, v] of Object.entries(view.fields)) parts.push(`${name}: ${value(v, kinds[name])}`);
  }
  return parts.join(" | ");
}

/** "-TYPE->" for a link that leaves the node above, "<-TYPE-" for one that points into it. */
export function arrow(type: string, direction: Direction): string {
  return direction === "out" ? `-${type}->` : `<-${type}-`;
}

export function linkLine(edge: EdgeView, full: boolean, schema?: Schema): string {
  return `  ${arrow(edge.type, edge.direction)} ${nodeLine(edge.node, full, schema)}`;
}

/** A chain of title-only lines, first node first; each arrow reads from the line above it. */
export function pathLines(path: PathView): string[] {
  const out = [nodeLine(path.nodes[0] as NodeView, false)];
  path.edges.forEach(([start, type], i) => {
    const direction: Direction = start === (path.nodes[i] as NodeView).id ? "out" : "in";
    out.push(`  ${arrow(type, direction)} ${nodeLine(path.nodes[i + 1] as NodeView, false)}`);
  });
  return out;
}

/** The line that opens a walk: the node and how many allowed links it has. */
export function walkHead(result: WalkResult): string {
  const node = escapeId(result.node_id);
  if (!result.links) return `${node}, no links.`;
  return `${node}, ${count(result.links, "link")}${result.goal ? ", best first" : ""}:`;
}

/** The node lines of a result: exactly what the walker charged for, in order. */
export function lines(result: FindResult | WalkResult | PathResult, schema?: Schema): string[] {
  if (isFind(result)) {
    const out: string[] = [];
    result.nodes.forEach((node, i) => {
      out.push(nodeLine(node, true, schema));
      if (i === 0) for (const e of result.neighbors) out.push(linkLine(e, true, schema));
    });
    return out;
  }
  if (isWalk(result)) return result.edges.map((e) => linkLine(e, result.goal, schema));
  return result.path !== null ? pathLines(result.path) : [];
}

function header(result: ResultBase): string {
  const head = `session ${result.session_id}`;
  const o = result.opening;
  if (o === null) return head;
  const links = o.links.length ? `links ${o.links.map(([type, way]) => `${type} ${way}`).join(", ")}` : "no links";
  return (
    `${head}. Budget: ${count(o.hops, "hop")}, ${count(o.nodes, "node")}, ${count(o.chars, "character")}. ` +
    `Region: ${count(o.region, "node")}; ${o.labels.join(", ")}; ${links}.`
  );
}

function left(result: ResultBase): string[] {
  const b = result.budget;
  if (b.hops_left > LOW_HOPS && b.items_left > LOW_NODES && b.chars_left >= LOW_CHARS) return [];
  return [`Left: ${count(b.hops_left, "hop")}, ${count(b.items_left, "node")}, ${count(b.chars_left, "character")}.`];
}

function rests(cites: string[]): string {
  return cites.length ? cites.map(escapeId).join(", ") : "nothing Edgewise returned";
}

function answerText(result: AnswerResult): string {
  const t = result.total;
  return (
    `session ${result.session_id} ended: ${count(result.calls, "call")}, ${count(t.nodes, "node")}, ` +
    `${count(t.hops, "hop")}. Answer ${result.answer_id} rests on ${rests(result.cites)}.`
  );
}

function whyLines(result: WhyResult): string[] {
  const head = `answer ${result.answer_id}, from session ${result.session_id}, rests on ${rests(result.cites)}.`;
  const out = [head];
  out.push(pySplit(visible(result.text)).join(" "));
  for (const n of result.path.nodes) out.push(nodeLine(n, false));
  for (const [a, type, b] of result.path.edges) out.push(`${escapeId(a)} -${type}-> ${escapeId(b)}`);
  if (result.message) out.push(result.message);
  return out;
}

/** The text an agent reads for a result. */
export function render(result: AnyResult, schema?: Schema): string {
  if (isWhy(result)) return whyLines(result).join("\n");
  if (isAnswer(result)) return answerText(result);
  const out = [header(result)];
  if (isWalk(result) && result.links !== null) out.push(walkHead(result));
  out.push(...lines(result, schema));
  if (result.message) out.push(result.message);
  out.push(...left(result));
  return out.join("\n");
}
