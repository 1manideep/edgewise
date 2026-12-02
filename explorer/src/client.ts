// The page's side of the worker: each engine method as an async call with its own types.

import type { Method, Methods, Request, Response } from "./worker.ts";

type Remote = {
  [M in Method]: (...args: Parameters<Methods[M]>) => Promise<Awaited<ReturnType<Methods[M]>>>;
};

export function connect(worker: Worker): Remote {
  let next = 0;
  const waiting = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void }>();
  worker.addEventListener("message", (event: MessageEvent<Response>) => {
    const reply = event.data;
    const w = waiting.get(reply.id);
    if (!w) return;
    waiting.delete(reply.id);
    if (reply.ok) w.resolve(reply.result);
    else w.reject(new Error(reply.error));
  });
  worker.addEventListener("error", (event) => {
    for (const w of waiting.values()) w.reject(new Error(event.message || "The engine stopped."));
    waiting.clear();
  });
  return new Proxy({} as Remote, {
    get(_, method: string) {
      return (...args: unknown[]) =>
        new Promise((resolve, reject) => {
          const id = next++;
          waiting.set(id, { resolve, reject });
          worker.postMessage({ id, method: method as Method, args } satisfies Request);
        });
    },
  });
}
