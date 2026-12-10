#!/usr/bin/env python3
"""The rule that keeps the Ask box's question out of Caddy's logs (vm/Caddyfile.tmpl), checked without Caddy.

Both of Caddy's logs rewrite the request URI with one regexp, `request>uri regexp <pattern> "${1}${2}${3}"`.
Go's regexp and Python's re agree on this pattern (leftmost-first alternation, lazy repeats, scoped flags,
unmatched groups as empty), so it is checked here with Python's re, and against a real Caddy in run-tests.sh
when one is installed.

  test-log-uri.py <Caddyfile.tmpl>                  the checks below; exits 1 on any failure
  test-log-uri.py <Caddyfile.tmpl> rewrite <uri>... prints each URI as the logs would write it, one per line

The checks:
  - both logs carry the rule, character for character, and no "query" filter is left;
  - a table of request targets and the URI each is logged as;
  - 20,000 random targets (fixed seed) built from the pieces that broke or could break the old filter.
    For each, no question text an upstream could read as q (under either of uvicorn's parsers) is in the
    logged URI. For each that Go's server passes on to Caddy, the logged URI also keeps the path, holds no
    "#" and no encoded "?", and no part of its query holds a q in any form.
"""

import random
import re
import sys
from urllib.parse import parse_qsl

LINE = re.compile(r'^\s*request>uri regexp `([^`]*)` "\$\{1\}\$\{2\}\$\{3\}"$', re.M)


def load(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return text, LINE.findall(text)


def rewrite(pattern, uri):
    return re.sub(pattern, r"\g<1>\g<2>\g<3>", uri)


def upstream_q(target):
    """Every value an upstream on the live service's routes could read as q from this request target.

    Starlette splits the query on "&" only and unquotes names and values (parse_qsl). uvicorn's httptools
    parser cuts the query at "#"; its h11 parser does not. An absolute-form target loses its scheme and
    host first. Both readings are returned, so the check covers either parser."""
    t = target
    m = re.match(r"(?i)^[a-z][a-z0-9+.-]*://[^/?#]*", t)
    if m:
        t = t[m.end() :]
    if "?" not in t:
        return []
    query = t.split("?", 1)[1]
    found = []
    for q in (query, query.split("#", 1)[0]):
        found += [v for k, v in parse_qsl(q, keep_blank_values=True) if k == "q"]
    return found


TABLE = [
    # The Ask box, as the site sends it, and its neighbours: the other parameters stay.
    ("/api/brief?q=SECRET&lang=en", "/api/brief?lang=en"),
    ("/api/brief?lang=en&q=SECRET", "/api/brief?lang=en"),
    ("/api/brief?lang=en&q=SECRET&mark=ask", "/api/brief?lang=en&mark=ask"),
    ("/api/brief?q=SECRET", "/api/brief"),
    ("/api/brief?mark=ask", "/api/brief?mark=ask"),
    # What the old "query" filter logged whole: Go could not parse the URI, so it was left as it came.
    (
        "http://edgewise-api.manideep.info/api/brief?q=SECRET#%zz",
        "http://edgewise-api.manideep.info/api/brief",
    ),
    ("/api/brief?q=SECRET#%zz", "/api/brief"),
    ("/api/brief?lang=en#%zz&q=SECRET", "/api/brief?lang=en"),
    # A q by another name, or hidden in a part the old filter kept.
    ("/api/brief?%71=SECRET", "/api/brief"),
    ("/api/brief?%51=SECRET", "/api/brief"),
    ("/api/brief?Q=SECRET&lang=en", "/api/brief?lang=en"),
    ("/api/brief?q%20=SECRET", "/api/brief"),
    ("/api/brief?+q=SECRET", "/api/brief"),
    ("/api/brief?q[]=SECRET", "/api/brief"),
    ("/api/brief?a=1;q=SECRET", "/api/brief"),
    ("/api/brief?q=SECRET;x=1&lang=en", "/api/brief?lang=en"),
    ("/api/brief?q=x&q=SECRET", "/api/brief"),
    ("/api/brief?lang=en&q=x&lang=fr&q=SECRET", "/api/brief?lang=en&lang=fr"),
    ("/api/brief??q=SECRET", "/api/brief"),
    ("/api/brief?x=%3Fq%3DSECRET", "/api/brief"),
    ("/api/brief%3Fq=SECRET", "/api/brief"),
    ("/api/brief%3fq=SECRET", "/api/brief"),
    ("/api/brief?q=%zzSECRET", "/api/brief"),
    ("/api/brief?q=SECRET%", "/api/brief"),
    ("/api/brief#?q=SECRET", "/api/brief"),
    # What idle stop reads stays: the path, and the runner's probe=ops.
    ("/api/compare/status?probe=ops", "/api/compare/status?probe=ops"),
    ("/api/compare/status?probe=ops&q=SECRET#%zz", "/api/compare/status?probe=ops"),
    ("/api/compare/stream?run=r1&probe=ops", "/api/compare/stream?run=r1&probe=ops"),
    ("/api/brief/runs/7f3a", "/api/brief/runs/7f3a"),
    ("/api/fence/receipts", "/api/fence/receipts"),
    ("/v/open/%2Fx?q=SECRET", "/v/open/%2Fx"),
    ("/mcp/scoped", "/mcp/scoped"),
    ("*", "*"),
    ("", ""),
]

# What a random target is built from ("=" and "&" are listed more than once, to come up more often).
PIECES = [
    "q",
    "Q",
    "%71",
    "%51",
    "%7",
    "%5",
    "=",
    "=",
    "&",
    "&",
    "&",
    ";",
    "#",
    "?",
    "%3F",
    "%3f",
    "%3",
    "%",
    "%zz",
    "+",
    "%20",
    "%00",
    "[]",
    "lang=en",
    "probe=ops",
    "a",
    "x=1",
    "%E9",
    "é",
    "/",
]
STARTS = [
    "/api/brief",
    "/api/brief?",
    "/api/brief?q=",
    "/mcp/scoped?",
    "/api/compare/status?",
    "/a%2Fb?",
    "//h/api/brief?",
    "http://edgewise-api.manideep.info/api/brief?",
    "http://h/api/brief?q=",
]


def target(rng, n):
    """A random target. Each slot that could hold question text gets its own marker, M<n>N<j>X."""
    out, j = [rng.choice(STARTS)], 0
    for _ in range(rng.randint(1, 12)):
        if rng.random() < 0.3:
            out.append(f"M{n}N{j}X")
            j += 1
        else:
            out.append(rng.choice(PIECES))
    return "".join(out)


def go_accepts(target):
    """Whether Go's HTTP server passes this target on to Caddy at all. It answers 400 itself, before any log,
    when the path (everything before the first "?") holds a "%" that is not a valid escape."""
    return not re.search(r"%(?![0-9A-Fa-f]{2})", target.split("?", 1)[0])


def shape_ok(original, logged):
    """The logged URI keeps the path, holds no "#" and no encoded "?", and no query part holds a q."""
    cut = re.search(r"(?i)[?#]|%3F", original)
    path = original[: cut.start()] if cut else original
    if not logged.startswith(path):
        return False
    rest = logged[len(path) :]
    if "#" in rest or re.search(r"(?i)%3F", rest):
        return False
    if rest and not rest.startswith("?"):
        return False
    return not any(re.search(r"(?i)q|%[57]1", part) for part in rest[1:].split("&") if rest)


def main():
    path = sys.argv[1]
    text, rules = load(path)
    if len(sys.argv) > 2 and sys.argv[2] == "rewrite":
        if not rules:
            print(f"no request>uri regexp line in {path}", file=sys.stderr)
            return 2
        for uri in sys.argv[3:]:
            print(rewrite(rules[0], uri))
        return 0
    failed = 0

    def check(what, ok):
        nonlocal failed
        print(f"  {'ok  ' if ok else 'FAIL'}  {what}")
        failed += 0 if ok else 1

    same = len(rules) == 2 and rules[0] == rules[1]
    check("both of Caddy's logs carry the URI rule, character for character", same)
    check(
        '  and no "query" log filter is left (it logs a URI Go cannot parse unchanged)',
        not re.search(r"request>uri\s+query", text),
    )
    if not rules:
        return 1
    pattern = rules[0]
    bad = [(t, rewrite(pattern, t), want) for t, want in TABLE if rewrite(pattern, t) != want]
    for t, got, want in bad:
        print(f"        {t!r}: logged as {got!r}, expected {want!r}")
    what = "the Ask box, bad escapes, other names for q, ';', a repeated q, an encoded '?', probe=ops"
    check(f"the URI as logged, for {len(TABLE)} request targets ({what})", not bad)
    rng = random.Random(20261210)  # noqa: S311 - a fixed seed, so a failure can be replayed; not for secrets
    leaks, shapes, read, accepted = [], [], 0, 0
    for n in range(20000):
        t = target(rng, n)
        logged = rewrite(pattern, t)
        values = upstream_q(t)
        read += any("M" in v for v in values)
        for v in values:
            for marker in re.findall(r"M\d+N\d+X", v):
                if marker in logged:
                    leaks.append((t, logged))
        if go_accepts(t):
            accepted += 1
            if not shape_ok(t, logged):
                shapes.append((t, logged))
    for t, logged in (leaks + shapes)[:5]:
        print(f"        {t!r} logged as {logged!r}")
    check(
        f"20,000 random targets ({read:,} with question text an upstream reads as q): none of it is logged",
        not leaks and read > 1000,
    )
    check(
        f"  and for the {accepted:,} that Go's server lets through (the rest get its 400, unlogged), "
        "the logged URI keeps the path, with no '#', no encoded '?' and no query part holding a q",
        not shapes and accepted > 10000,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
