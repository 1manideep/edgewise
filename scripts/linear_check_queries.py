"""Check every query ``edgewise world linear`` sends against Linear's published GraphQL schema.

    python scripts/linear_check_queries.py [--sdl FILE]

Fetches ``packages/sdk/src/schema.graphql`` from the linear/linear repository at the pinned commit (or
reads ``--sdl``), checks its sha256, validates each query with graphql-core (``pip install graphql-core``;
it is not a dependency of Edgewise) and prints each query's digest, for ``VALIDATED`` in
src/edgewise/linear/queries.py. Exits 1 when the schema does not match its pin or a query does not
validate.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from edgewise.linear import queries as q  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sdl", type=Path, help="A copy of the schema file, instead of fetching it.")
    args = ap.parse_args()
    if args.sdl is not None:
        raw = args.sdl.read_bytes()
    else:
        url = f"https://raw.githubusercontent.com/{q.SDL_REPO}/{q.SDL_COMMIT}/{q.SDL_PATH}"
        with urllib.request.urlopen(url, timeout=60) as r:
            raw = r.read()
    got = hashlib.sha256(raw).hexdigest()
    if got != q.SDL_SHA256:
        print(f"the schema's sha256 is {got}, not the pinned {q.SDL_SHA256}")
        return 1
    import graphql

    schema = graphql.build_schema(raw.decode("utf-8"))
    bad = 0
    for name, text in q.QUERIES.items():
        errors = graphql.validate(schema, graphql.parse(text))
        for e in errors:
            print(f"{name}: {e.message}")
        bad += len(errors)
        print(f"{name}: {'valid' if not errors else 'NOT valid'}, digest {q.digest(text)}")
    print(
        f"schema {q.SDL_REPO}@{q.SDL_COMMIT[:12]} {q.SDL_PATH}, sha256 ok, graphql-core {graphql.__version__}"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
