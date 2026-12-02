import { useEffect, useRef, useSyncExternalStore } from "react";
import { ApiError, api, type Receipt } from "./api";
import { withBase } from "./base";

// One connection to /api/events for the whole app. It keeps every receipt in line order, fills gaps
// from /api/receipts?after=<line>, and tells subscribers about new receipts as agents work.

export type LiveStatus = "connecting" | "live" | "reconnecting" | "offline";

interface Snapshot {
  status: LiveStatus;
  receipts: Receipt[];
  loaded: boolean;
  error: ApiError | null;
}

type ReceiptListener = (fresh: Receipt[]) => void;

class LiveHub {
  private snap: Snapshot = { status: "connecting", receipts: [], loaded: false, error: null };
  private listeners = new Set<() => void>();
  private receiptListeners = new Set<ReceiptListener>();
  private source: EventSource | null = null;
  private filling: Promise<void> | null = null;
  private started = false;
  private failures = 0;

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  getSnapshot = (): Snapshot => this.snap;

  onReceipts(fn: ReceiptListener): () => void {
    this.receiptListeners.add(fn);
    return () => this.receiptListeners.delete(fn);
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    void this.fill();
    this.connect();
  }

  /** Load receipts again from scratch (the Retry button on an error). */
  retry(): void {
    this.set({ error: null });
    void this.fill();
    if (!this.source || this.source.readyState === EventSource.CLOSED) this.connect();
  }

  private set(patch: Partial<Snapshot>): void {
    this.snap = { ...this.snap, ...patch };
    for (const fn of this.listeners) fn();
  }

  private lastLine(): number {
    const r = this.snap.receipts;
    return r.length ? (r[r.length - 1]?.line ?? 0) : 0;
  }

  private append(rows: Receipt[], announce: boolean): void {
    const last = this.lastLine();
    const fresh = rows.filter((r) => r.line > last).sort((a, b) => a.line - b.line);
    if (!fresh.length) return;
    this.set({ receipts: [...this.snap.receipts, ...fresh], loaded: true, error: null });
    if (announce) for (const fn of this.receiptListeners) fn(fresh);
  }

  /** Fetch every receipt after the last one held. */
  private fill(announce = false): Promise<void> {
    if (this.filling) return this.filling;
    this.filling = api
      .receipts(this.lastLine())
      .then((res) => {
        this.append(res.receipts, announce);
        if (!this.snap.loaded) this.set({ loaded: true, error: null });
      })
      .catch((err: unknown) => {
        const error = err instanceof ApiError ? err : new ApiError("Could not load receipts.", 0);
        this.set({ error });
      })
      .finally(() => {
        this.filling = null;
      });
    return this.filling;
  }

  private connect(): void {
    this.source?.close();
    const source = new EventSource(withBase("/api/events"));
    this.source = source;
    source.addEventListener("hello", () => {
      this.failures = 0;
      this.set({ status: "live" });
      // Anything written between our first fetch and this connection.
      void this.fill(this.snap.loaded);
    });
    source.addEventListener("receipt", (ev) => {
      let r: Receipt;
      try {
        r = JSON.parse((ev as MessageEvent<string>).data) as Receipt;
      } catch {
        return;
      }
      if (r.line <= this.lastLine()) return;
      if (r.line > this.lastLine() + 1) {
        void this.fill(true);
        return;
      }
      this.append([r], true);
    });
    source.onerror = () => {
      this.failures += 1;
      if (source.readyState === EventSource.CLOSED) {
        this.set({ status: "offline" });
        // The browser gave up; try again a little later.
        window.setTimeout(() => this.connect(), Math.min(30000, 2000 * this.failures));
      } else {
        this.set({ status: this.failures > 2 ? "offline" : "reconnecting" });
      }
    };
  }
}

export const live = new LiveHub();

export function useLive(): Snapshot {
  return useSyncExternalStore(live.subscribe, live.getSnapshot);
}

/** Call `fn` with each batch of new receipts while the component is mounted. */
export function useReceipts(fn: ReceiptListener): void {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => live.onReceipts((rows) => ref.current(rows)), []);
}
