"""Long id lists sent to Relate: one statement per piece, never one statement for the whole list.

Relate answers ``WHERE n.prop IN $ids`` quickly while the list holds up to 65,536 ids and falls off a
cliff one id above that: measured on a label of 67,200 members, 65,536 ids took 0.6 s, 65,537 ids took
60 s, and 66,000 ids took 74 s. The same ids in pieces of 2,000 took 1.35 s in all. Pieces of 10,000
took 3.2 s for the same rows, so 2,000 is the size to use, well under the cliff and not so small that
the per-statement cost shows. The cause is in Relate's executor: ``membership_index.rs`` indexes an
``IN`` list only up to 65,536 elements and 1 MiB of string bytes, and scans it linearly past either
cap, so longer ids hit the cliff sooner (52,429 ids of 20 bytes). Pieces of 2,000 stay far under
both. Filed with a fix as https://github.com/relatedb/relate/issues/1518 (0.06 s to 8 s on 1.6.0);
fixed upstream in https://github.com/relatedb/relate/pull/1525 (merged Dec 9, 2026, after 1.6.0). Keep
the pieces until a Relate release with that fix is the minimum Edgewise supports.

Every statement in this package that puts a list of ids in ``IN $ids`` goes through ``run_chunked``
(or loops over ``chunks``), unless its list is bounded by something small; ``tests/test_id_lists.py``
fails when a new ``IN $`` statement is neither. A list of at most ``MAX_IN_LIST`` ids runs as one
statement, exactly as before.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Any

MAX_IN_LIST = 2000  # ids per statement; see the module note for why not more

Run = Callable[[str, dict[str, Any]], list[dict[str, Any]]]


def chunks(ids: Sequence[Any]) -> Iterator[Sequence[Any]]:
    """``ids`` in pieces of at most ``MAX_IN_LIST``, in order; an empty list gives one empty piece, so a
    caller that ran one statement for an empty list still does."""
    size = MAX_IN_LIST
    if len(ids) <= size:
        yield ids
        return
    for i in range(0, len(ids), size):
        yield ids[i : i + size]


def run_chunked(
    run: Run, cypher: str, params: dict[str, Any], key: str, ids: Sequence[Any]
) -> list[dict[str, Any]]:
    """Run ``cypher`` once per piece of ``ids`` (as parameter ``key``) and return every row, piece by
    piece in the order given. Only for a statement whose rows do not depend on the other pieces: a
    plain lookup by id, not a count or a collect over the whole list."""
    rows: list[dict[str, Any]] = []
    for piece in chunks(ids):
        rows.extend(run(cypher, {**params, key: list(piece)}))
    return rows
