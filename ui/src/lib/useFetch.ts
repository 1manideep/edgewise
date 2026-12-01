import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

export type FetchState<T> =
  | { status: "loading"; data: T | null; error: null }
  | { status: "ready"; data: T; error: null }
  | { status: "error"; data: T | null; error: ApiError };

/**
 * Load something from the API. `reload()` fetches again and keeps the old data on screen while it
 * loads, so live refreshes do not flash a loading state. `key` changes start a fresh load.
 */
export function useFetch<T>(
  load: (signal: AbortSignal) => Promise<T>,
  key: string,
): FetchState<T> & { reload: () => void } {
  const [state, setState] = useState<FetchState<T>>({ status: "loading", data: null, error: null });
  const [tick, setTick] = useState(0);
  const loadRef = useRef(load);
  loadRef.current = load;
  const lastKey = useRef(key);

  useEffect(() => {
    const controller = new AbortController();
    const fresh = lastKey.current !== key;
    lastKey.current = key;
    setState((s) =>
      fresh || s.status === "error" ? { status: "loading", data: fresh ? null : s.data, error: null } : s,
    );
    loadRef
      .current(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setState({ status: "ready", data, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        const error = err instanceof ApiError ? err : new ApiError("Something went wrong loading this.", 0);
        setState((s) => ({ status: "error", data: s.data, error }));
      });
    return () => controller.abort();
  }, [key, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}
