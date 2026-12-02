// The engine runs here, off the page's main thread: Relate's WebAssembly build, the demo store loaded
// into it, and one walker per scope. The page talks to it through src/client.ts.

/// <reference lib="webworker" />

import init, { RelateDb } from "@relate/relate-wasm";
import wasmUrl from "@relate/relate-wasm/relate_bg.wasm?url";
import { Explorer, type Call, type Info } from "./app/explorer.ts";
import { RelateWasm, type Bundle } from "./engine/relate.ts";

export interface Timings {
  /** Fetch, compile and instantiate relate_bg.wasm (streaming). */
  wasm: number;
  /** Fetch and parse the demo bundle (alongside the wasm). */
  bundle: number;
  /** Load the bundle into Relate: indexes, nodes, edges, then the region index. */
  load: number;
}

let explorer: Explorer | null = null;

function ready(): Explorer {
  if (explorer === null) throw new Error("The engine is not open yet.");
  return explorer;
}

const methods = {
  async open(bundleUrl: string): Promise<{ info: Info; timings: Timings }> {
    const t0 = performance.now();
    const since = <T>(work: Promise<T>): Promise<[T, number]> => work.then((v) => [v, performance.now() - t0]);
    // The two downloads run side by side; each time runs from the start to when that one was ready.
    const [[bundle, bundleMs], [, wasmMs]] = await Promise.all([
      since(
        fetch(bundleUrl).then((r) => {
          if (!r.ok) throw new Error(`The demo store did not load (${r.status}).`);
          return r.json() as Promise<Bundle>;
        }),
      ),
      since(init({ module_or_path: wasmUrl })),
    ]);
    const t1 = performance.now();
    explorer = new Explorer(new RelateWasm(new RelateDb()), bundle);
    const loadMs = performance.now() - t1;
    return { info: explorer.info(), timings: { wasm: wasmMs, bundle: bundleMs, load: loadMs } };
  },
  card: (scope: string) => ready().card(scope),
  region: (scope: string) => ready().region(scope),
  node: (scope: string, id: string) => ready().node(scope, id),
  plan: (scope: string, question: string) => ready().plan(scope, question),
  call: (scope: string, call: Call) => ready().call(scope, call),
  receipts: (scope: string) => ready().receipts(scope),
  tamper: (scope: string, index: number) => ready().tamper(scope, index),
  restart: (scope: string) => ready().restart(scope),
};

export type Methods = typeof methods;
export type Method = keyof Methods;

export interface Request {
  id: number;
  method: Method;
  args: unknown[];
}

export type Response = { id: number; ok: true; result: unknown } | { id: number; ok: false; error: string };

const scope = self as unknown as DedicatedWorkerGlobalScope;

scope.onmessage = async (event: MessageEvent<Request>) => {
  const { id, method, args } = event.data;
  try {
    const fn = methods[method] as (...a: unknown[]) => unknown;
    const result = await fn(...args);
    scope.postMessage({ id, ok: true, result } satisfies Response);
  } catch (e) {
    scope.postMessage({ id, ok: false, error: e instanceof Error ? e.message : String(e) } satisfies Response);
  }
};
