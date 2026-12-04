// Plain formatting for times and numbers. Times show in the reader's own time zone.

const rtf = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["week", 7 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
  ["second", 1],
];

export function toDate(t: string | number | Date): Date {
  if (t instanceof Date) return t;
  if (typeof t === "number") return new Date(t * 1000); // unix seconds
  return new Date(t);
}

/** "3 minutes ago", "in 364 days", "now". */
export function relTime(t: string | number | Date, now: number = Date.now()): string {
  const d = toDate(t);
  if (Number.isNaN(d.getTime())) return "unknown time";
  const secs = (d.getTime() - now) / 1000;
  const abs = Math.abs(secs);
  if (abs < 10) return "just now";
  for (const [unit, size] of UNITS) {
    if (abs >= size || unit === "second") {
      return rtf.format(Math.round(secs / size), unit);
    }
  }
  return rtf.format(Math.round(secs), "second");
}

const sameDay = (a: Date, b: Date) =>
  a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

/** "21:38:29" today, "Dec 1, 21:38" on another day. */
export function shortTime(t: string | number | Date): string {
  const d = toDate(t);
  if (Number.isNaN(d.getTime())) return "unknown";
  if (sameDay(d, new Date())) {
    return d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  return `${d.toLocaleDateString("en-US", { month: "short", day: "numeric" })}, ${d.toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
  })}`;
}

/** Full date and time for tooltips and <time> titles. */
export function fullTime(t: string | number | Date): string {
  const d = toDate(t);
  if (Number.isNaN(d.getTime())) return "unknown";
  return d.toLocaleString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    timeZoneName: "short",
  });
}

export function isoAttr(t: string | number | Date): string {
  const d = toDate(t);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString();
}

export function num(n: number | null | undefined, digits = 0): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "none";
  const rounded = digits ? n : Math.round(n * 10) / 10;
  return rounded.toLocaleString("en-US", { maximumFractionDigits: digits || 1 });
}

/** Duration between two ISO times in plain words. */
export function duration(from: string, to: string): string {
  const ms = toDate(to).getTime() - toDate(from).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "unknown";
  if (ms < 1000) return `${Math.max(1, Math.round(ms))} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${Math.round(s - m * 60)} s`;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}

/** "Ticket:QRY-3" becomes "QRY-3"; the label is shown separately. */
export function keyOf(id: string): string {
  const i = id.indexOf(":");
  return i >= 0 ? id.slice(i + 1) : id;
}

export function labelOf(id: string): string {
  const i = id.indexOf(":");
  return i >= 0 ? id.slice(0, i) : "";
}

/** Long property values: keep them readable in the panel. */
export function propText(v: unknown): string {
  if (v === null || v === undefined) return "none";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return JSON.stringify(v);
}

// World v1's schema names its made-up workspace "pawl-like workspace". That name is inside the schema's
// digest, which the committed store, the explorer bundle and every v1 bench record carry, so it stays
// there and only the name on screen changes. Your own store built from that schema keeps its name.
const V1_SCHEMA_NAME = "pawl-like workspace";
const V1_SHOWN_NAME = "world v1: one team's made-up tracker";

/** The store's name as the header and the drawer show it. */
export function storeName(store: { id: string; name: string }): string {
  return store.id.startsWith("demo-seed-") && store.name === V1_SCHEMA_NAME ? V1_SHOWN_NAME : store.name;
}
