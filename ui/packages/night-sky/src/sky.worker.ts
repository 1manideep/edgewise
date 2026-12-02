// The package's worker: the force layout and the field of background stars, off the page's thread.
// offthread.ts starts it and sends it one job at a time. It runs the same code the page would, so
// the same input gives the same output here as there.

import { runLayoutJob } from "./layout.ts";
import type { Job } from "./offthread.ts";
import { buildField } from "./scene.ts";

interface WorkerScope {
  onmessage: ((e: MessageEvent<{ id: number } & Job>) => void) | null;
  postMessage(message: unknown, transfer?: Transferable[]): void;
}

const scope = self as unknown as WorkerScope;

scope.onmessage = (e) => {
  const { id, ...job } = e.data;
  try {
    if (job.type === "layout") {
      const result = runLayoutJob(job.job);
      scope.postMessage({ id, ok: true, result }, [result.xy.buffer]);
    } else {
      const result = buildField(job.seed, job.w, job.h);
      scope.postMessage({ id, ok: true, result }, [result.data.buffer]);
    }
  } catch (err) {
    scope.postMessage({ id, ok: false, error: err instanceof Error ? err.message : String(err) });
  }
};
