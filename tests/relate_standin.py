"""Stands in for the ``relate`` CLI where it is not installed, for ``tests/test_relate_recipes.py``.

It takes only the flags ``docs/relate-recipes.md`` uses: ``--read-only`` (required, so no recipe can
write), ``--database``, ``--param``, and one output mode: ``--markdown``, or ``--csv`` with or without
``--noheader``. It runs the statement through relate-db, the Python package of the same Relate release,
read only, and prints the rows the way the CLI prints them. In ``--markdown`` mode: a string in double
quotes, null as ``<null>``, each column padded to its widest cell. In ``--csv`` mode: a string bare, null
as an empty field, columns joined by commas, the header line left out with ``--noheader``. A value it
cannot print exactly as the CLI does is refused, as is any other flag, so a recipe cannot lean on behavior
this file only imitates.

    python tests/relate_standin.py --read-only --database data/demo-v2.rl --markdown 'RETURN 1 AS n'
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence

import relate

USAGE = (
    "usage: relate --read-only --database PATH [--param N=V ...] (--markdown | --csv [--noheader]) STATEMENT"
)


def param(raw: str) -> object:
    """``--param N=V``: V read as a JSON scalar, and anything else as a plain string, as the CLI does."""
    try:
        value = json.loads(raw)
    except ValueError:
        return raw
    return value if value is None or isinstance(value, str | int | float | bool) else raw


def cell(value: object, csv: bool = False) -> str:
    if value is None:
        return "" if csv else "<null>"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if csv and isinstance(value, str) and value.strip() == value and not any(c in value for c in ',"\n\r'):
        return value
    if not csv and isinstance(value, str) and not any(c in value for c in '"\\|\n'):
        return f'"{value}"'
    raise SystemExit(f"relate stand-in: no exact rendering for {value!r}; check the CLI's output by hand")


def table(columns: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in [columns, *rows]) for i in range(len(columns))]

    def line(row: Sequence[str]) -> str:
        return "| " + " | ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)) + " |"

    return [line(columns), "|" + "|".join("-" * (w + 2) for w in widths) + "|", *map(line, rows)]


def main(argv: Sequence[str]) -> int:
    read_only = markdown = csv = noheader = False
    database: str | None = None
    params: dict[str, object] = {}
    statements: list[str] = []
    args = iter(argv)
    for arg in args:
        if arg == "--read-only":
            read_only = True
        elif arg in ("--database", "-d"):
            database = next(args, None)
        elif arg == "--param":
            name, sep, raw = next(args, "").partition("=")
            if not sep:
                print(USAGE, file=sys.stderr)
                return 2
            params[name] = param(raw)
        elif arg == "--markdown":
            markdown = True
        elif arg == "--csv":
            csv = True
        elif arg == "--noheader":
            noheader = True
        elif arg.startswith("-"):
            print(f"relate stand-in: {arg} is not a flag the recipes use", file=sys.stderr)
            return 2
        else:
            statements.append(arg)
    if not (
        read_only and markdown != csv and not (noheader and markdown) and database and len(statements) == 1
    ):
        print(USAGE, file=sys.stderr)
        return 2
    conn = relate.connect(database, read_only=True)
    try:
        cursor = conn.cursor()
        cursor.execute(statements[0], params)
        records = cursor.fetchall()
        columns = list(cursor.columns)
    finally:
        conn.close()
    if csv:
        lines = [",".join(cell(r[c], csv=True) for c in columns) for r in records]
        print("\n".join(lines if noheader else [",".join(columns), *lines]))
    else:
        print("\n".join(table(columns, [[cell(r[c]) for c in columns] for r in records])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
