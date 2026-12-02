// The package's one Web Worker, and how the page talks to it. The worker (sky.worker.ts) runs the two
// slow, pure parts of opening a sky: the force layout and the field of background stars. Both are
// seeded, so what comes back is what the same code would give on the page, number for number.

import type { LayoutJob, LayoutResult } from "./layout.ts";

export type Job = { type: "layout"; job: LayoutJob } | { type: "field"; seed: number; w: number; h: number };
export interface Field {
  data: Float32Array;
  count: number;
}
export type Answer<J extends Job> = J extends { type: "layout" } ? LayoutResult : Field;

type Reply = { id: number } & ({ ok: true; result: unknown } | { ok: false; error: string });

let worker: Worker | null | undefined;
let nextId = 1;
const waiting = new Map<number, { resolve: (r: unknown) => void; reject: (e: Error) => void }>();

/** The worker, made on first use; null where workers cannot run (a server, a test) or did not start. */
function skyWorker(): Worker | null {
  if (worker !== undefined) return worker;
  worker = null;
  if (typeof Worker === "undefined") return null;
  let w: Worker;
  try {
    // The literal form lets bundlers (Vite, webpack, Rollup) find and bundle the worker.
    w = new Worker(new URL("./sky.worker.js", import.meta.url), { type: "module", name: "night-sky" });
  } catch {
    return null;
  }
  w.onmessage = (e: MessageEvent<Reply>) => {
    const r = e.data;
    const p = waiting.get(r.id);
    waiting.delete(r.id);
    if (r.ok) p?.resolve(r.result);
    else p?.reject(new Error(r.error));
  };
  // A worker that fails to load (a blocked script, an old browser) is given up on: every job waiting
  // on it, and every later one, is done on the page instead.
  w.onerror = (e) => {
    e.preventDefault();
    worker = null;
    w.terminate();
    for (const p of waiting.values()) p.reject(new Error("night-sky: the worker did not start"));
    waiting.clear();
  };
  worker = w;
  return w;
}

/** Run a job in the worker. Rejects where there is no worker, so the caller can do it on the page. */
export function offThread<J extends Job>(job: J): Promise<Answer<J>> {
  const w = skyWorker();
  if (!w) return Promise.reject(new Error("night-sky: no worker here"));
  const id = nextId++;
  return new Promise((resolve, reject) => {
    waiting.set(id, { resolve: resolve as (r: unknown) => void, reject });
    w.postMessage({ id, ...job });
  });
}
