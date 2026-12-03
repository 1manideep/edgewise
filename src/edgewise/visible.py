"""Only what a person would see reaches an agent.

Text from the graph can carry characters that show nothing on a screen but that a model still reads:
zero-width spaces and joiners, bidi controls that reorder what is shown (U+202A to U+202E, U+2066 to
U+2069), the tag block (U+E0000 to U+E0FFF) that spells whole hidden sentences, variation selectors,
fillers and control codes. Render drops them from titles and values, and escapes them in ids, which an
agent copies back; the importer refuses them in keys.

The table is written out, not read from ``unicodedata``, so the explorer's TypeScript port
(``explorer/src/engine/visible.ts``) matches it byte for byte whatever Unicode version either side has.
It holds every control code that is not white space, every format character (Cf) and every other
default-ignorable code point, as of Unicode 15.1. A test derives the same set from ``unicodedata``.
White space is left alone here: callers fold it into single spaces.
"""

from __future__ import annotations

import re

INVISIBLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x0000, 0x0008),  # C0 controls, before tab
    (0x000E, 0x001B),  # C0 controls, after carriage return (0x1C to 0x1F are white space to Python)
    (0x007F, 0x0084),  # delete, C1 controls
    (0x0086, 0x009F),  # C1 controls (0x85, next line, is white space)
    (0x00AD, 0x00AD),  # soft hyphen
    (0x034F, 0x034F),  # combining grapheme joiner
    (0x0600, 0x0605),  # Arabic number marks (Cf)
    (0x061C, 0x061C),  # Arabic letter mark (bidi)
    (0x06DD, 0x06DD),  # Arabic end of ayah (Cf)
    (0x070F, 0x070F),  # Syriac abbreviation mark (Cf)
    (0x0890, 0x0891),  # Arabic pound and piastre marks (Cf)
    (0x08E2, 0x08E2),  # Arabic disputed end of ayah (Cf)
    (0x115F, 0x1160),  # Hangul fillers
    (0x17B4, 0x17B5),  # Khmer inherent vowels
    (0x180B, 0x180F),  # Mongolian variation selectors and vowel separator
    (0x200B, 0x200F),  # zero-width space, non-joiner, joiner; left-to-right and right-to-left marks
    (0x202A, 0x202E),  # bidi embeddings and overrides
    (0x2060, 0x206F),  # word joiner, invisible operators, bidi isolates (0x2066 to 0x2069), deprecated
    (0x3164, 0x3164),  # Hangul filler
    (0xD800, 0xDFFF),  # lone surrogates
    (0xFE00, 0xFE0F),  # variation selectors
    (0xFEFF, 0xFEFF),  # zero-width no-break space, byte order mark
    (0xFFA0, 0xFFA0),  # halfwidth Hangul filler
    (0xFFF0, 0xFFFB),  # reserved default-ignorables, interlinear annotation
    (0x110BD, 0x110BD),  # Kaithi number sign (Cf)
    (0x110CD, 0x110CD),  # Kaithi number sign above (Cf)
    (0x13430, 0x1343F),  # Egyptian hieroglyph format controls
    (0x1BCA0, 0x1BCA3),  # shorthand format controls
    (0x1D173, 0x1D17A),  # musical symbol format controls
    (0xE0000, 0xE0FFF),  # tags and variation selectors supplement
)

INVISIBLE = re.compile("[" + "".join(f"\\U{a:08x}-\\U{b:08x}" for a, b in INVISIBLE_RANGES) + "]")

# In an id, also every white space character but the plain and other visible spaces (Zs): line and
# paragraph breaks, tabs and the white-space control codes. And ``|``, which separates the fields of a line.
ID_BREAKS = "\t\n\v\f\r\x1c\x1d\x1e\x1f\x85\u2028\u2029|"
_ID_UNSAFE = re.compile(f"[{re.escape(ID_BREAKS)}]|{INVISIBLE.pattern}")


def visible(text: str) -> str:
    """``text`` without the characters that would not show."""
    return INVISIBLE.sub("", text)


def id_unsafe(key: str) -> str | None:
    """The first character of ``key`` that an id cannot hold, or None."""
    found = _ID_UNSAFE.search(key)
    return found.group() if found else None


def _escaped(found: re.Match[str]) -> str:
    ch = found.group()
    if ch == "|":
        return "\\|"
    cp = ord(ch)
    return f"\\u{cp:04x}" if cp <= 0xFFFF else f"\\U{cp:08x}"


def escape_id(key: str) -> str:
    """An id as it is, unless it holds a character an id cannot: then that character is escaped, ``|`` as
    ``\\|`` and the rest as ``\\uXXXX``, so the line keeps its shape and nothing hides in it. The importer
    refuses such keys, so only a store written some other way needs this."""
    return _ID_UNSAFE.sub(_escaped, key)


def char_name(ch: str) -> str:
    """``U+200B``, or ``'|'``: a character as an error message names it."""
    return "'|'" if ch == "|" else f"U+{ord(ch):04X}"
