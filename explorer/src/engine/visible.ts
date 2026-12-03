// Only what a person would see reaches an agent. A port of src/edgewise/visible.py, table for table: a
// Python test checks that INVISIBLE_RANGES here and there are the same, and the parity test that both
// sides clean and escape the same strings to the same bytes.
//
// The table holds every control code that is not white space, every format character (Cf: zero-width,
// bidi controls, the tag block) and every other default-ignorable code point, as of Unicode 15.1. It is
// written out rather than read from \p{Cf}, so Node's Unicode version cannot make the two sides differ.

export const INVISIBLE_RANGES: readonly (readonly [number, number])[] = [
  [0x0000, 0x0008],
  [0x000e, 0x001b],
  [0x007f, 0x0084],
  [0x0086, 0x009f],
  [0x00ad, 0x00ad],
  [0x034f, 0x034f],
  [0x0600, 0x0605],
  [0x061c, 0x061c],
  [0x06dd, 0x06dd],
  [0x070f, 0x070f],
  [0x0890, 0x0891],
  [0x08e2, 0x08e2],
  [0x115f, 0x1160],
  [0x17b4, 0x17b5],
  [0x180b, 0x180f],
  [0x200b, 0x200f],
  [0x202a, 0x202e],
  [0x2060, 0x206f],
  [0x3164, 0x3164],
  [0xd800, 0xdfff],
  [0xfe00, 0xfe0f],
  [0xfeff, 0xfeff],
  [0xffa0, 0xffa0],
  [0xfff0, 0xfffb],
  [0x110bd, 0x110bd],
  [0x110cd, 0x110cd],
  [0x13430, 0x1343f],
  [0x1bca0, 0x1bca3],
  [0x1d173, 0x1d17a],
  [0xe0000, 0xe0fff],
];

const hex = (cp: number): string => `\\u{${cp.toString(16)}}`;
const INVISIBLE_CLASS = `[${INVISIBLE_RANGES.map(([a, b]) => `${hex(a)}-${hex(b)}`).join("")}]`;
const INVISIBLE = new RegExp(INVISIBLE_CLASS, "gu");

// In an id, also every white space character but the visible spaces (Zs): line and paragraph breaks,
// tabs and the white-space control codes. And "|", which separates the fields of a line.
export const ID_BREAKS = "\t\n\v\f\r\x1c\x1d\x1e\x1f\x85\u2028\u2029|";
const ID_BREAKS_CLASS = `[${[...ID_BREAKS].map((c) => hex(c.codePointAt(0) as number)).join("")}]`;
const ID_UNSAFE = new RegExp(`${ID_BREAKS_CLASS}|${INVISIBLE_CLASS}`, "gu");

/** The text without the characters that would not show. */
export function visible(text: string): string {
  return text.replace(INVISIBLE, "");
}

/** An id as it is, unless it holds a character an id cannot: "|" becomes "\|" and the rest "\uXXXX". */
export function escapeId(key: string): string {
  return key.replace(ID_UNSAFE, (ch) => {
    if (ch === "|") return "\\|";
    const cp = ch.codePointAt(0) as number;
    return cp <= 0xffff ? `\\u${cp.toString(16).padStart(4, "0")}` : `\\U${cp.toString(16).padStart(8, "0")}`;
  });
}
