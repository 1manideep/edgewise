import { useEffect, useSyncExternalStore } from "react";
import { stripBase, withBase } from "./base.ts"; // with its extension: the tests load this file directly

// A small history router: five screens do not need a routing library. Paths here are app paths
// (/graph, /walks/abc); on a link's pages the link's prefix is added and removed in lib/base.

export type Screen = "graph" | "agents" | "walks" | "receipts" | "bench" | "missing";

export interface Route {
  screen: Screen;
  /** The session id on /walks/<id>. */
  param: string | null;
  query: URLSearchParams;
}

const listeners = new Set<() => void>();
let snapshot = stripBase(window.location.pathname) + window.location.search;

function emit(): void {
  snapshot = stripBase(window.location.pathname) + window.location.search;
  for (const fn of listeners) fn();
}

window.addEventListener("popstate", emit);

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function parse(url: string): Route {
  const u = new URL(url, window.location.origin);
  const parts = u.pathname.split("/").filter(Boolean);
  const head = parts[0] ?? "graph";
  const known: Screen[] = ["graph", "agents", "walks", "receipts", "bench"];
  const screen = (known as string[]).includes(head) ? (head as Screen) : "missing";
  const param = parts[1] ? decodeURIComponent(parts.slice(1).join("/")) : null;
  return { screen, param, query: u.searchParams };
}

export function useRoute(): Route {
  const url = useSyncExternalStore(subscribe, () => snapshot);
  return parse(url);
}

export function navigate(to: string, opts: { replace?: boolean } = {}): void {
  const full = withBase(to);
  const current = window.location.pathname + window.location.search;
  if (full === current) return;
  if (opts.replace) window.history.replaceState(null, "", full);
  else window.history.pushState(null, "", full);
  emit();
}

export const SPEEDS = [1, 2, 4] as const;

/**
 * Build a /graph URL that keeps only the parameters that are set. With `replay`, the walk is written as
 * `replay=<id>` instead of `walk=<id>`: the address of a take that plays by itself.
 */
export function graphHref(params: {
  view?: string | null;
  node?: string | null;
  walk?: string | null;
  speed?: number | null;
  replay?: boolean;
}): string {
  const q = new URLSearchParams();
  if (params.view) q.set("view", params.view);
  if (params.walk) q.set(params.replay ? "replay" : "walk", params.walk);
  if (params.walk && params.speed && params.speed !== 1) q.set("speed", String(params.speed));
  if (params.node) q.set("node", params.node);
  const s = q.toString();
  return s ? `/graph?${s}` : "/graph";
}

/**
 * The walk a /graph URL asks for. `?walk=<id>` shows a walk; `?replay=<id>` replays it with nothing to
 * click, for a recorded take. `speed` is 1, 2 or 4; anything else is 1. A replay wins over a walk.
 */
export function walkParams(query: URLSearchParams): { walkId: string | null; replay: boolean; speed: number } {
  const replayId = query.get("replay");
  const walkId = replayId || query.get("walk") || null;
  const asked = Number(query.get("speed") ?? 1);
  const speed = (SPEEDS as readonly number[]).includes(asked) ? asked : 1;
  return { walkId, replay: Boolean(replayId), speed };
}

/** Intercept clicks on same-origin links so they route without a page load. */
export function useLinkInterception(): void {
  useEffect(() => {
    function onClick(e: MouseEvent): void {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = (e.target as Element | null)?.closest?.("a");
      if (!a || a.target || a.hasAttribute("download")) return;
      const href = a.getAttribute("href");
      if (!href || !href.startsWith("/") || stripBase(href).startsWith("/api/")) return;
      e.preventDefault();
      navigate(href);
    }
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, []);
}
