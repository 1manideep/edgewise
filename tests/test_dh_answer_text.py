"""An old session answer keeps its text when a note it cites is later withdrawn (docs/sync.md)."""

from __future__ import annotations

from pathlib import Path

from edgewise import Edgewise
from edgewise.embed import HashEmbedder
from tests.conftest import DIMS
from tests.test_visible_members import WITHDRAWN, link_app, make_world

TEXT = "The export design doc says the CSV export streams rows."


def test_an_answer_keeps_its_text_when_a_cited_note_is_withdrawn(tmp_path: Path) -> None:
    world = make_world(tmp_path, withdrawn=False)
    with Edgewise.open(world.store, grant=world.grant, home=world.home, embedder=HashEmbedder(DIMS)) as ew:
        session = ew.start("what is in the export doc")
        ew.find("export design doc", session=session)
        ew.walk(WITHDRAWN, session=session)
        ew.answer(TEXT, [WITHDRAWN], session=session)
    sid = session.id if hasattr(session, "id") else str(session)
    saved = {p.name: p.read_bytes() for p in (world.home.root / "answers").glob("*.json")}
    assert len(saved) == 1

    with link_app(world) as c:
        before = c.get(f"/v/lnk/api/sessions/{sid}").json()["answers"][0]
        assert before["text"] == TEXT
        assert WITHDRAWN in before["cites"]

        world.withdraw([WITHDRAWN])  # the same running server, no restart
        after = c.get(f"/v/lnk/api/sessions/{sid}").json()["answers"][0]

    assert after["intact"] is True
    assert after["text"] == TEXT  # the sealed record is shown as it was given
    assert WITHDRAWN not in after["cites"]
    assert WITHDRAWN not in [n["id"] for n in after["nodes"]]
    assert {p.name: p.read_bytes() for p in (world.home.root / "answers").glob("*.json")} == saved
