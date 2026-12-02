import { useEffect, useSyncExternalStore } from "react";

// A small history router: five screens do not need a routing library.

export type Screen = "graph" | "agents" | "walks" | "receipts" | "bench" | "missing";

export interface Route {
  screen: Screen;
  /** The session id on /walks/<id>. */
  param: string | null;
  query: URLSearchParams;
}

const listeners = new Set<() => void>();
let snapshot = window.location.pathname + window.location.search;

function emit(): void {
  snapshot = window.location.pathname + window.location.search;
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
  const current = window.location.pathname + window.location.search;
  if (to === current) return;
  if (opts.replace) window.history.replaceState(null, "", to);
  else window.history.pushState(null, "", to);
  emit();
}

/** Build a /graph URL that keeps only the parameters that are set. */
export function graphHref(params: { view?: string | null; node?: string | null; walk?: string | null; speed?: number | null }): string {
  const q = new URLSearchParams();
  if (params.view) q.set("view", params.view);
  if (params.walk) q.set("walk", params.walk);
  if (params.walk && params.speed && params.speed !== 1) q.set("speed", String(params.speed));
  if (params.node) q.set("node", params.node);
  const s = q.toString();
  return s ? `/graph?${s}` : "/graph";
}

/** Intercept clicks on same-origin links so they route without a page load. */
export function useLinkInterception(): void {
  useEffect(() => {
    function onClick(e: MouseEvent): void {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = (e.target as Element | null)?.closest?.("a");
      if (!a || a.target || a.hasAttribute("download")) return;
      const href = a.getAttribute("href");
      if (!href || !href.startsWith("/") || href.startsWith("/api/")) return;
      e.preventDefault();
      navigate(href);
    }
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, []);
}
