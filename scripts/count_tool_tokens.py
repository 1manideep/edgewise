"""The size of every bench arm's published tool list, and the guard that pins it (spec 10.2).

Offline: no API call, and no token counting either, which is an API endpoint. Sizes are exact characters
and an estimate of tokens.

    python scripts/count_tool_tokens.py            print the sizes of the tree's tool lists
    python scripts/count_tool_tokens.py --check    exit 1 and say what differs from the golden
    python scripts/count_tool_tokens.py --write    record the tree's tool lists as the golden, on purpose

``tests/golden/tool_tokens.json`` is the golden. Review its diff like code: it is exactly what every
model is handed on every turn, and a bench run is only comparable with runs that carry the same list.
"""

from __future__ import annotations

import argparse
import sys

from edgewise.bench import tool_surface as ts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail if the tree's lists differ from the golden")
    mode.add_argument("--write", action="store_true", help="record the tree's lists as the golden")
    args = ap.parse_args()
    now = ts.current()
    for arm, row in now["arms"].items():
        names = ", ".join(row["tools"])
        size = f"{row['characters']:>5} characters, about {row['estimated_tokens']:>4} tokens (est.)"
        print(f"{arm}: {size}  {names}")
    if args.write:
        ts.GOLDEN.write_text(ts.render(now), encoding="utf-8")
        print(f"wrote {ts.GOLDEN}")
        return 0
    if args.check:
        found = ts.differences(ts.load_golden(), now)
        for line in found:
            print(line, file=sys.stderr)
        if found:
            print(f"the golden is stale; if the change is on purpose, run: {ts.REGEN}", file=sys.stderr)
        return 1 if found else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
