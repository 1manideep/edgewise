// Python semantics the port needs exactly: string order by code point, tuple order, str(), the length
// of a pydantic JSON dump, and json.dumps(sort_keys=True) as Ratchet hashes it.

/** Length in code points, as Python's len() counts a str. */
export function pyLen(s: string): number {
  let n = 0;
  for (const _ of s) n++;
  return n;
}

/** The first ``n`` code points, as Python's s[:n]. */
export function pySlice(s: string, n: number): string {
  if (n <= 0) return "";
  let out = "";
  let i = 0;
  for (const ch of s) {
    if (i++ >= n) break;
    out += ch;
  }
  return out;
}

/** Compare two strings by code point, as Python does (JS's < compares UTF-16 units). */
export function cmpStr(a: string, b: string): number {
  if (a === b) return 0;
  const ia = a[Symbol.iterator]();
  const ib = b[Symbol.iterator]();
  for (;;) {
    const x = ia.next();
    const y = ib.next();
    if (x.done) return y.done ? 0 : -1;
    if (y.done) return 1;
    const cx = x.value.codePointAt(0) as number;
    const cy = y.value.codePointAt(0) as number;
    if (cx !== cy) return cx < cy ? -1 : 1;
  }
}

// Python's whitespace (str.isspace) for str.split(), strip() and rstrip(). Unlike JS's \s and trim()
// it has the information separators U+001C to U+001F and U+0085, and not U+FEFF.
const PY_SPACE_CLASS = "[\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]";
const PY_SPACE = new RegExp(`${PY_SPACE_CLASS}+`, "u");
const PY_LEADING_SPACE = new RegExp(`^${PY_SPACE_CLASS}+`, "u");
const PY_TRAILING_SPACE = new RegExp(`${PY_SPACE_CLASS}+$`, "u");

/** str.split() with no separator: runs of whitespace split, empty words dropped. */
export function pySplit(s: string): string[] {
  return s.split(PY_SPACE).filter((w) => w.length > 0);
}

export function pyRstrip(s: string): string {
  return s.replace(PY_TRAILING_SPACE, "");
}

export function pyStrip(s: string): string {
  return pyRstrip(s.replace(PY_LEADING_SPACE, ""));
}

export type PyValue = string | number | boolean | null | PyValue[];

/** Python's comparison of str, int/float and (nested) tuples or lists. */
export function cmp(a: PyValue, b: PyValue): number {
  if (typeof a === "string" && typeof b === "string") return cmpStr(a, b);
  if (typeof a === "number" && typeof b === "number") return a < b ? -1 : a > b ? 1 : 0;
  if (typeof a === "boolean" && typeof b === "boolean") return Number(a) - Number(b);
  if (Array.isArray(a) && Array.isArray(b)) {
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i++) {
      const c = cmp(a[i] as PyValue, b[i] as PyValue);
      if (c !== 0) return c;
    }
    return a.length - b.length;
  }
  throw new TypeError(`cannot compare ${typeof a} with ${typeof b}`);
}

export function sorted<T extends PyValue>(items: Iterable<T>): T[] {
  return [...items].sort(cmp);
}

export function sortedBy<T>(items: Iterable<T>, key: (item: T) => PyValue): T[] {
  return [...items]
    .map((item) => ({ item, k: key(item) }))
    .sort((x, y) => cmp(x.k, y.k))
    .map((x) => x.item);
}

/** A float as pydantic writes it in JSON: 1.0 stays 1.0, 1e16 is 1e+16. */
export function pyFloatJson(x: number): string {
  if (!Number.isFinite(x)) throw new TypeError("not a finite float");
  if (Number.isInteger(x) && Math.abs(x) < 1e16) return x.toFixed(1);
  if (Math.abs(x) >= 1e16) {
    const [mant, exp] = x.toExponential().split("e");
    const e = Number(exp);
    return `${mant}e${e < 0 ? "-" : "+"}${String(Math.abs(e)).padStart(2, "0")}`;
  }
  return String(x);
}

/** str(value) for the JSON values a node property can hold, given its schema type. */
export function pyStr(value: unknown, kind?: string): string {
  if (typeof value === "boolean") return value ? "True" : "False";
  if (typeof value === "number") {
    if (kind === "float") return pyFloatRepr(value);
    return String(value);
  }
  if (value === null || value === undefined) return "None";
  return String(value);
}

/** repr() of a Python float: scientific below 1e-4 and from 1e16 up. */
export function pyFloatRepr(x: number): string {
  if (Number.isNaN(x)) return "nan";
  if (!Number.isFinite(x)) return x > 0 ? "inf" : "-inf";
  if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
  const [mant, expText] = x.toExponential().split("e");
  const exp = Number(expText);
  if (exp < -4 || exp >= 16) {
    const m = mant as string;
    return `${m}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  const s = String(x);
  return s.includes(".") || s.includes("e") ? s : `${s}.0`;
}

/** json.dumps(obj, sort_keys=True, separators=(",", ":")): Ratchet's canonical JSON (ASCII only). */
export function canonicalJson(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : pyFloatRepr(value);
  if (typeof value === "string") return asciiJsonString(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) => cmpStr(a, b));
    return `{${entries.map(([k, v]) => `${asciiJsonString(k)}:${canonicalJson(v)}`).join(",")}}`;
  }
  throw new TypeError(`cannot serialize ${typeof value}`);
}

const SHORT: Record<string, string> = {
  '"': '\\"',
  "\\": "\\\\",
  "\n": "\\n",
  "\r": "\\r",
  "\t": "\\t",
  "\b": "\\b",
  "\f": "\\f",
};

function asciiJsonString(s: string): string {
  let out = '"';
  for (let i = 0; i < s.length; i++) {
    const ch = s[i] as string;
    const code = s.charCodeAt(i);
    const short = SHORT[ch];
    if (short) out += short;
    else if (code < 0x20 || code > 0x7e) out += `\\u${code.toString(16).padStart(4, "0")}`;
    else out += ch;
  }
  return `${out}"`;
}
