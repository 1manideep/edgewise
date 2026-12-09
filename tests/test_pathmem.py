"""Path memory: decay, bounds, clearing, isolation between agents and regions, crash safety, and the
neutral path (no memory means today's ranking, byte for byte)."""

from __future__ import annotations

import json
import os
import random
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import pathmem, walker
from edgewise.pathmem import (
    NO_MEMORY,
    Alive,
    MemorySettings,
    PathMemory,
    PathMemoryError,
    Pattern,
    clear_agent,
    clear_region,
    derive_key,
    proposals,
    retain_regions,
)

SRC = str(Path(__file__).resolve().parents[1] / "src")
KEY = derive_key(b"s" * 32)
REGION = "crew@0123456789ab"
DIGEST = "d" * 64
DAY0 = date(2026, 12, 3)
IDS = [f"N-{i}" for i in range(40)]
HOP = Pattern.parse("Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket")
LONE = Pattern.parse("Person -MEMBER_OF-> Project")

FAST = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "home"


def mem(
    home: Path,
    agent: str = "chatgpt",
    region: str = REGION,
    *,
    live: object = None,
    digest: str = DIGEST,
    life: str = "L0",
    today: date = DAY0,
    **options: object,
) -> PathMemory:
    return PathMemory.open(
        home,
        agent,
        region,
        key=KEY,
        members_digest=digest,
        live=IDS if live is None else live,  # type: ignore[arg-type]
        life_digest=life,
        settings=MemorySettings(**options),  # type: ignore[arg-type]
        today=today,
    )


def file_of(home: Path, agent: str = "chatgpt", region: str = REGION) -> Path:
    return home / "pathmem" / agent / f"{region}.json"


def body(home: Path, agent: str = "chatgpt", region: str = REGION) -> dict:  # type: ignore[type-arg]
    return json.loads(file_of(home, agent, region).read_text())


def use(m: PathMemory, n: int, ids: list[str], pattern: Pattern | None = None, tag: str = "q") -> None:
    for i in range(n):
        m.record(f"{tag}{i}", items=ids, patterns=[pattern] if pattern else [])


# Settings and patterns ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "option",
    [
        {"weight": -0.1},
        {"weight": 1.5},
        {"weight": True},
        {"half_life_days": 0.5},
        {"half_life_days": 366},
        {"max_items": 31},
        {"max_items": 10_001},
        {"max_items": 40.5},
        {"promote": "all"},
        {"promote_uses": 1},
        {"promote_uses": 101},
        {"promote_questions": 1},
        {"shortcut_max_steps": 1},
        {"shortcut_max_steps": 5},
        {"enabled": "yes"},
    ],
)
def test_settings_out_of_range_refused(option: dict[str, object]) -> None:
    with pytest.raises(PathMemoryError):
        MemorySettings(**option)  # type: ignore[arg-type]


def test_settings_defaults_are_the_specs() -> None:
    s = MemorySettings()
    assert (s.enabled, s.weight, s.half_life_days, s.max_items) == (True, 0.25, 14, 512)
    assert (s.promote, s.promote_uses, s.promote_questions, s.shortcut_max_steps) == ("own", 5, 3, 4)


def test_rrf_constant_matches_the_walkers() -> None:
    assert pathmem.RRF_K == walker.RRF_K


NAMES = st.from_regex(r"[A-Z][A-Za-z0-9_]{0,10}", fullmatch=True)


@st.composite
def patterns(draw: st.DrawFn) -> Pattern:
    n = draw(st.integers(1, 4))
    labels = tuple(draw(NAMES) for _ in range(n + 1))
    steps = tuple((draw(NAMES).upper(), draw(st.booleans())) for _ in range(n))
    return Pattern(labels, steps)


@FAST
@given(patterns())
def test_pattern_round_trips(p: Pattern) -> None:
    assert Pattern.parse(str(p)) == p


def test_pattern_text_is_the_rules_grammar() -> None:
    assert str(HOP) == "Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket"
    assert HOP.steps == (("MEMBER_OF", True), ("IN_PROJECT", False))


@pytest.mark.parametrize(
    "text",
    ["", "Person", "Person -X->", "Person X-> Project", "Person -X-> Project -Y->", "a b c", "A <-B-> C"],
)
def test_bad_pattern_text_refused(text: str) -> None:
    with pytest.raises(PathMemoryError):
        Pattern.parse(text)


def test_pattern_length_limits() -> None:
    five = "A -L-> B -L-> C -L-> D -L-> E -L-> F"
    with pytest.raises(PathMemoryError):
        Pattern.parse(five)
    with pytest.raises(PathMemoryError):
        Pattern(("A",), ())
    with pytest.raises(PathMemoryError):
        Pattern(("A", "bad name"), (("L", True),))


def test_walkable_asks_the_scope_in_the_direction_written() -> None:
    asked: list[tuple[str, str, str, str]] = []

    def ok(link: str, direction: str, here: str, there: str) -> bool:
        asked.append((link, direction, here, there))
        return True

    assert HOP.walkable(ok)
    assert asked == [("MEMBER_OF", "out", "Person", "Project"), ("IN_PROJECT", "in", "Project", "Ticket")]
    assert not HOP.walkable(lambda *_: False)
    assert not HOP.walkable(ok, shows=lambda label: label != "Ticket")


# Recording and decay -----------------------------------------------------------------------------------


def test_record_counts_once_per_result(home: Path) -> None:
    m = mem(home)
    m.record("q1", items=["N-1", "N-1", "N-2"])
    m.record("q1", items=["N-1"])
    assert m.count("N-1") == 2.0
    assert m.count("N-2") == 1.0
    assert m.count("N-3") == 0.0
    assert m.top_items() == [("N-1", 2.0), ("N-2", 1.0)]


def test_a_new_handle_reads_what_was_recorded(home: Path) -> None:
    use(mem(home), 3, ["N-5"], HOP)
    again = mem(home)
    assert again.count("N-5") == 3.0
    assert again.stats() == {"items": 1, "patterns": 1, "tiles": 0}


@FAST
@given(
    days=st.integers(0, 90),
    half=st.sampled_from([1.0, 7.0, 14.0, 30.0, 365.0]),
)
def test_decay_halves_every_half_life(days: int, half: float) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        mem(root, half_life_days=half).record("q", items=["N-1"])
        later = mem(root, half_life_days=half, today=DAY0 + timedelta(days=days))
        want = 0.5 ** (days / half)
        assert later.count("N-1") == (pytest.approx(want) if want >= 0.5 else 0.0)
        assert later.count("N-1") <= 1.0


def test_decay_edge_at_exactly_one_half_life_and_just_over(home: Path) -> None:
    mem(home).record("q", items=["N-1"])
    assert mem(home, today=DAY0 + timedelta(days=14)).count("N-1") == 0.5
    assert mem(home, today=DAY0 + timedelta(days=15)).count("N-1") == 0.0


def test_decayed_entries_leave_the_file(home: Path) -> None:
    mem(home).record("q", items=["N-1", "N-2"])
    mem(home, today=DAY0 + timedelta(days=30))  # opening prunes and rewrites
    assert not file_of(home).exists()  # nothing left: the file goes


def test_recording_adds_to_the_decayed_count(home: Path) -> None:
    mem(home).record("q", items=["N-1"])
    mem(home, today=DAY0 + timedelta(days=14)).record("q2", items=["N-1"])
    assert body(home)["items"]["N-1"] == [1.5, (DAY0 + timedelta(days=14)).isoformat()]


def test_the_clock_going_backwards_does_not_inflate(home: Path) -> None:
    mem(home).record("q", items=["N-1"])
    assert mem(home, today=DAY0 - timedelta(days=30)).count("N-1") == 1.0


def test_records_drop_ids_that_are_not_live(home: Path) -> None:
    m = mem(home, live={"N-1"})
    m.record("q", items=["N-1", "HIDDEN-9"], tiles=["t1"])
    assert set(body(home)["items"]) == {"N-1"}
    assert "HIDDEN-9" not in file_of(home).read_text()


def test_nothing_to_record_writes_nothing(home: Path) -> None:
    m = mem(home, live={"N-1"})
    m.record("q", items=["HIDDEN-9"])
    m.record("q", items=[])
    assert not (home / "pathmem").exists()


def test_record_needs_a_question_token(home: Path) -> None:
    with pytest.raises(PathMemoryError):
        mem(home).record("", items=["N-1"])


def test_the_file_never_holds_a_question_or_its_words(home: Path) -> None:
    question = "what is Ana working on under the Orchid reorganization"
    m = mem(home)
    m.record(question, items=["N-1"], patterns=[HOP])
    text = file_of(home).read_text()
    for word in re.findall(r"[A-Za-z]+", question):
        if word not in ("on", "is", "what", "under", "the"):  # short words appear in JSON keys by chance
            assert word.lower() not in text.lower()
    assert question not in text
    token = body(home)["patterns"][str(HOP)][2][0]
    assert re.fullmatch(r"[0-9a-f]{12}", token)
    assert token not in question


def test_the_same_question_counts_once_per_pattern(home: Path) -> None:
    m = mem(home)
    for _ in range(4):
        m.record("one", patterns=[HOP])
    entry = body(home)["patterns"][str(HOP)]
    assert entry[0] == 4.0
    assert len(entry[2]) == 1


def test_files_are_private(home: Path) -> None:
    mem(home).record("q", items=["N-1"])
    assert stat.S_IMODE(file_of(home).stat().st_mode) == 0o600
    assert stat.S_IMODE(file_of(home).parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((home / "pathmem").stat().st_mode) == 0o700


def test_same_history_gives_the_same_bytes(tmp_path: Path) -> None:
    for name in ("a", "b"):
        m = mem(tmp_path / name)
        m.record("q1", items=["N-2", "N-1"], patterns=[HOP], tiles=["t-1"])
        m.record("q2", items=["N-1"], patterns=[HOP, LONE])
    assert file_of(tmp_path / "a").read_bytes() == file_of(tmp_path / "b").read_bytes()


def test_a_read_only_home_never_stops_a_question(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    m = mem(blocker)
    m.record("q", items=["N-1"])  # must not raise
    assert m.last_error is not None
    assert m.count("N-1") == 1.0  # still works in memory


def test_deferred_records_wait_for_flush(home: Path) -> None:
    m = mem(home)
    m.record("a", items=["N-1"], patterns=[HOP], defer=True)
    m.record("b", items=["N-1", "N-2"], defer=True)
    assert m.count("N-1") == 2.0  # this handle already knows
    assert not file_of(home).exists()  # the disk does not, yet
    m.flush()
    again = mem(home)
    assert again.count("N-1") == 2.0
    assert again.count("N-2") == 1.0
    assert body(home)["patterns"][str(HOP)][0] == 1.0
    m.flush()  # nothing waiting: nothing happens


def test_a_plain_record_writes_the_deferred_ones_too(home: Path) -> None:
    m = mem(home)
    m.record("a", items=["N-1"], defer=True)
    m.record("b", items=["N-2"])
    assert set(body(home)["items"]) == {"N-1", "N-2"}


def test_deferred_records_merge_with_what_another_process_wrote(home: Path) -> None:
    m = mem(home)
    m.record("a", items=["N-1"], defer=True)
    other = mem(home)
    other.record("b", items=["N-2"])
    m.flush()
    assert set(body(home)["items"]) == {"N-1", "N-2"}
    assert m.count("N-2") == 1.0


def test_too_many_deferred_records_write(home: Path) -> None:
    m = mem(home)
    for n in range(pathmem.MAX_DEFERRED + 1):
        m.record(f"q{n}", items=["N-1"], defer=True)
    assert file_of(home).exists()
    assert m.count("N-1") == pathmem.MAX_DEFERRED + 1


def test_deferred_records_that_cannot_be_written_stay_waiting(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    m = mem(blocker)
    m.record("a", items=["N-1"], defer=True)
    m.flush()
    assert m.last_error is not None
    assert m.count("N-1") == 1.0


def test_threads_share_one_handle(home: Path) -> None:
    m = mem(home)

    def work(n: int) -> None:
        for i in range(10):
            m.record(f"t{n}-{i}", items=[f"N-{n}"])

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    again = mem(home)
    assert [again.count(f"N-{n}") for n in range(8)] == [10.0] * 8


# Bounds -------------------------------------------------------------------------------------------------


def test_caps_hold_and_the_strongest_survive(home: Path) -> None:
    many = [f"I{i}" for i in range(300)]
    m = mem(home, live=set(many), max_items=32)
    for start in range(0, 300, 50):
        m.record("fill", items=many[start : start + 50])
    for _ in range(5):
        m.record("hot", items=many[:10])
    b = body(home)
    assert len(b["items"]) == 32
    assert set(many[:10]) <= set(b["items"])
    pats = [Pattern(("A", "B"), ((f"L{i}", True),)) for i in range(100)]
    tiles = [f"tile-{i}" for i in range(200)]
    m.record("fill", patterns=pats, tiles=tiles)
    m.record("fill", patterns=pats[:3])
    b = body(home)
    assert len(b["patterns"]) <= pathmem.PATTERN_CAP
    assert len(b["tiles"]) <= pathmem.TILE_CAP
    assert str(pats[0]) in b["patterns"]  # used twice: kept over once-used ones


@FAST
@given(
    st.lists(
        st.tuples(
            st.lists(st.sampled_from(IDS), max_size=60),
            st.lists(patterns(), max_size=40),
            st.lists(st.from_regex(r"t[0-9]{1,3}", fullmatch=True), max_size=80),
        ),
        max_size=6,
    )
)
def test_a_file_stays_bounded_whatever_is_recorded(
    calls: list[tuple[list[str], list[Pattern], list[str]]],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        m = mem(root, max_items=32)
        for n, (items, pats, tiles) in enumerate(calls):
            m.record(f"q{n}", items=items, patterns=pats, tiles=tiles)
        if file_of(root).exists():
            b = body(root)
            assert len(b["items"]) <= 32
            assert len(b["patterns"]) <= pathmem.PATTERN_CAP
            assert len(b["tiles"]) <= pathmem.TILE_CAP
            assert file_of(root).stat().st_size < 64 * 1024


def test_an_oversized_file_is_reset_not_read(home: Path) -> None:
    mem(home).record("q", items=["N-1"])
    file_of(home).write_bytes(b" " * (pathmem.MAX_FILE_BYTES + 1))
    assert mem(home).count("N-1") == 0.0
    assert not file_of(home).exists()


# Clearing -----------------------------------------------------------------------------------------------


def test_a_changed_members_digest_resets_everything(home: Path) -> None:
    use(mem(home), 3, ["N-1"], HOP)
    fresh = mem(home, digest="e" * 64)
    assert fresh.count("N-1") == 0.0
    assert fresh.stats() == {"items": 0, "patterns": 0, "tiles": 0}
    assert not file_of(home).exists()
    assert mem(home).count("N-1") == 0.0  # and the old digest does not bring it back


def test_a_long_lived_handle_resets_on_refresh(home: Path) -> None:
    m = mem(home)
    use(m, 2, ["N-1"], HOP)
    m.sync(members_digest="f" * 64)
    assert m.count("N-1") == 0.0
    assert not file_of(home).exists()
    m.record("q", items=["N-2"])
    assert body(home)["members_digest"] == "f" * 64


def test_items_that_go_outdated_are_dropped_at_load(home: Path) -> None:
    use(mem(home), 2, ["N-1", "N-2", "N-3"])
    after = mem(home, live=Alive(IDS, lambda i: i == "N-2"), life="L1")
    assert after.count("N-2") == 0.0
    assert after.count("N-1") == 2.0
    b = body(home)
    assert set(b["items"]) == {"N-1", "N-3"}
    assert b["life_digest"] == "L1"


def test_nothing_moves_to_a_successor(home: Path) -> None:
    use(mem(home), 4, ["N-1"])
    after = mem(home, live=Alive(IDS, lambda i: i == "N-1"), life="L1")  # N-1 replaced by N-2
    assert after.count("N-2") == 0.0
    assert after.count("N-1") == 0.0


def test_sync_follows_the_log_head(home: Path) -> None:
    m = mem(home)
    use(m, 2, ["N-1", "N-2"])
    m.sync(live=Alive(IDS, lambda i: i == "N-1"), life_digest="L2")
    assert m.count("N-1") == 0.0
    assert m.count("N-2") == 2.0
    assert set(body(home)["items"]) == {"N-2"}
    m.sync(live=IDS, life_digest="L3")  # an item cannot come back: what was dropped stays dropped
    assert m.count("N-1") == 0.0


def test_a_life_digest_change_alone_keeps_the_counts(home: Path) -> None:
    use(mem(home), 2, ["N-1"], HOP)
    assert mem(home, life="L9").count("N-1") == 2.0
    assert body(home)["life_digest"] == "L9"


def test_explicit_clear(home: Path) -> None:
    m = mem(home)
    use(m, 2, ["N-1"])
    m.clear()
    assert m.count("N-1") == 0.0
    assert not file_of(home).exists()
    m.record("q", items=["N-2"])
    assert m.count("N-2") == 1.0


def test_clear_agent_leaves_other_agents(home: Path) -> None:
    for agent in ("chatgpt", "dex"):
        use(mem(home, agent), 2, ["N-1"])
        use(mem(home, agent, "other@aaaaaaaaaaaa"), 2, ["N-1"])
    assert clear_agent(home, "chatgpt") == 2
    assert not file_of(home, "chatgpt").exists()
    assert mem(home, "dex").count("N-1") == 2.0
    assert clear_agent(home, "ghost") == 0


def test_clear_region_clears_every_agent_for_that_region_only(home: Path) -> None:
    for agent in ("chatgpt", "dex"):
        use(mem(home, agent), 1, ["N-1"])
        use(mem(home, agent, "other@aaaaaaaaaaaa"), 1, ["N-1"])
    assert clear_region(home, REGION) == 2
    assert mem(home, "dex", "other@aaaaaaaaaaaa").count("N-1") == 1.0
    assert clear_region(tempfile.gettempdir() + "/nowhere-pathmem", REGION) == 0


def test_a_grant_change_drops_regions_the_agent_no_longer_holds(home: Path) -> None:
    for region in ("a@111111111111", "b@222222222222", "c@333333333333"):
        use(mem(home, "chatgpt", region), 1, ["N-1"])
    assert retain_regions(home, "chatgpt", {"b@222222222222"}) == 2
    assert mem(home, "chatgpt", "b@222222222222").count("N-1") == 1.0
    assert mem(home, "chatgpt", "a@111111111111").count("N-1") == 0.0
    assert retain_regions(home, "chatgpt", set()) == 1  # a revoke


def test_clearing_removes_leftover_temp_files(home: Path) -> None:
    use(mem(home), 1, ["N-1"])
    (file_of(home).parent / f".{REGION}.json.zzzz.tmp").write_bytes(b"half")
    clear_agent(home, "chatgpt")
    assert [p.name for p in file_of(home).parent.iterdir() if p.name.endswith(".tmp")] == []


def test_a_file_failing_its_seal_is_reset_never_trusted(home: Path) -> None:
    use(mem(home), 2, ["N-1"])
    b = body(home)
    b["items"]["N-1"][0] = 99.0  # an edit that does not re-seal
    file_of(home).write_text(json.dumps(b))
    assert mem(home).count("N-1") == 0.0
    assert not file_of(home).exists()


@pytest.mark.parametrize("damage", ["truncate", "garbage", "empty", "list", "flip"])
def test_a_damaged_file_is_reset(home: Path, damage: str) -> None:
    use(mem(home), 2, ["N-1"])
    raw = file_of(home).read_bytes()
    file_of(home).write_bytes(
        {
            "truncate": raw[: len(raw) // 2],
            "garbage": b"\x00\xff not json",
            "empty": b"",
            "list": b"[1, 2]",
            "flip": raw.replace(b'"N-1"', b'"N-9"'),
        }[damage]
    )
    m = mem(home)
    assert m.count("N-1") == 0.0
    assert m.count("N-9") == 0.0
    m.record("q", items=["N-3"])  # and it can be written again
    assert mem(home).count("N-3") == 1.0


def _sealed(**changes: object) -> bytes:
    good: dict[str, object] = {
        "v": 1,
        "agent": "chatgpt",
        "region": REGION,
        "members_digest": DIGEST,
        "life_digest": "L0",
        "items": {"N-1": [2.0, "2026-12-03"]},
        "patterns": {str(HOP): [2.0, "2026-12-03", ["0123456789ab"]]},
        "tiles": {"t1": [1.0, "2026-12-03"]},
    }
    body = {**good, **changes}
    return json.dumps({**body, "mac": pathmem._mac(KEY, body)}).encode()


def test_a_sealed_file_of_the_right_shape_loads(home: Path) -> None:
    file_of(home).parent.mkdir(parents=True)
    file_of(home).write_bytes(_sealed())
    m = mem(home)
    assert m.count("N-1") == 2.0
    assert m.hot_tiles() == ["t1"]


@pytest.mark.parametrize(
    "changes",
    [
        {"v": 2},
        {"agent": "dex"},
        {"region": "other@aaaaaaaaaaaa"},
        {"members_digest": 5},
        {"items": []},
        {"items": {"": [1.0, "2026-12-03"]}},
        {"items": {"N-1": "x"}},
        {"items": {"N-1": [True, "2026-12-03"]}},
        {"items": {"N-1": [-1.0, "2026-12-03"]}},
        {"items": {"N-1": [1.0, "12/03/2026"]}},
        {"items": {"N-1": [1.0, "2026-13-45"]}},
        {"tiles": {"not a tile": [1.0, "2026-12-03"]}},
        {"patterns": {"nonsense": [1.0, "2026-12-03", []]}},
        {"patterns": {str(HOP): [1.0, "2026-12-03"]}},
        {"patterns": {str(HOP): [1.0, "2026-12-03", ["not-a-token"]]}},
        {"patterns": {str(HOP): [1.0, "2026-12-03", ["0123456789ab"] * 101]}},
    ],
)
def test_a_sealed_file_of_the_wrong_shape_is_reset(home: Path, changes: dict[str, object]) -> None:
    file_of(home).parent.mkdir(parents=True)
    file_of(home).write_bytes(_sealed(**changes))
    assert mem(home).top_items() == []
    assert not file_of(home).exists()


def test_a_file_made_with_another_key_is_rejected(home: Path) -> None:
    use(mem(home), 2, ["N-1"])
    other = PathMemory.open(
        home, "chatgpt", REGION, key=derive_key(b"t" * 32), members_digest=DIGEST, live=IDS, today=DAY0
    )
    assert other.count("N-1") == 0.0


def test_the_key_must_be_real(home: Path) -> None:
    with pytest.raises(PathMemoryError):
        PathMemory.open(home, "chatgpt", REGION, key=b"short", members_digest=DIGEST, live=IDS)


@pytest.mark.parametrize("agent", ["", "ChatGPT", "../x", "a/b", "x" * 60])
def test_bad_agent_names_refused(home: Path, agent: str) -> None:
    with pytest.raises(PathMemoryError):
        mem(home, agent)


@pytest.mark.parametrize("region", ["", "../x", "a/b", ".hidden", "x" * 200])
def test_bad_region_ids_refused(home: Path, region: str) -> None:
    with pytest.raises(PathMemoryError):
        mem(home, "chatgpt", region)


# Isolation ----------------------------------------------------------------------------------------------


def test_agents_never_share(home: Path) -> None:
    use(mem(home, "chatgpt"), 5, ["N-1", "N-2"], HOP)
    b = mem(home, "dex")
    assert b.count("N-1") == 0.0
    assert b.top_items() == []
    assert b.learned() == []
    assert not file_of(home, "dex").exists()
    assert b.order(["N-2", "N-1"]) == ["N-2", "N-1"]


def test_regions_never_share(home: Path) -> None:
    use(mem(home, "chatgpt", "a@111111111111"), 5, ["N-1"])
    assert mem(home, "chatgpt", "b@222222222222").count("N-1") == 0.0


def test_a_sealed_file_moved_to_another_agent_or_region_is_rejected(home: Path) -> None:
    use(mem(home, "chatgpt"), 3, ["N-1"])
    target = file_of(home, "dex")
    target.parent.mkdir(parents=True)
    target.write_bytes(file_of(home, "chatgpt").read_bytes())
    assert mem(home, "dex").count("N-1") == 0.0
    other = file_of(home, "chatgpt", "x@111111111111")
    other.write_bytes(file_of(home, "chatgpt").read_bytes())
    assert mem(home, "chatgpt", "x@111111111111").count("N-1") == 0.0


def test_a_sealed_file_naming_a_foreign_item_says_nothing_about_it(home: Path) -> None:
    state = pathmem._State.fresh(DIGEST, "L0")
    state.items = {"N-1": (3.0, DAY0.toordinal()), "PRIVATE-7": (9.0, DAY0.toordinal())}
    path = file_of(home)
    path.parent.mkdir(parents=True)
    path.write_bytes(pathmem._to_json(state, "chatgpt", REGION, KEY))
    m = mem(home, live={"N-1", "N-2"})
    assert m.count("PRIVATE-7") == 0.0
    assert m.top_items() == [("N-1", 3.0)]
    fused = [("N-2", 0.02), ("PRIVATE-7", 0.01)]
    assert [i for i, _ in m.vote(fused)] == ["N-2", "PRIVATE-7"]  # the caller's list, nothing added
    assert "PRIVATE-7" not in file_of(home).read_text()  # and the load cleaned it out


@FAST
@given(
    first=st.sets(st.sampled_from(IDS), min_size=1),
    second=st.sets(st.sampled_from(IDS)),
    used=st.lists(st.sampled_from(IDS), max_size=30),
    reshaped=st.booleans(),
)
def test_memory_never_names_an_item_outside_the_current_region(
    first: set[str], second: set[str], used: list[str], reshaped: bool
) -> None:
    """A region that shrinks (a new digest, or items outdated) leaves nothing about what it lost."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        use(mem(root, live=first), 1, used)
        digest = "e" * 64 if reshaped else DIGEST
        m = mem(root, live=second, digest=digest)
        seen = {i for i, _ in m.top_items(100)}
        assert seen <= second
        assert {i for i in IDS if m.count(i) > 0.0} <= second
        assert set(m.order(IDS)) == set(IDS)
        fused = [(i, 1.0 / (60 + n)) for n, i in enumerate(IDS, 1)]
        assert {i for i, _ in m.vote(fused)} == set(IDS)  # only ever the caller's candidates
        if file_of(root).exists():
            assert set(body(root)["items"]) <= second
        if reshaped:
            assert m.top_items(100) == []


ACTIONS = st.one_of(
    st.tuples(st.just("record"), st.lists(st.sampled_from(IDS), max_size=8), st.booleans()),
    st.tuples(st.just("clear")),
    st.tuples(st.just("shrink"), st.sets(st.sampled_from(IDS))),
    st.tuples(st.just("reshape")),
)


def _observe(root: Path, agent: str) -> tuple[object, ...]:
    m = mem(root, agent)
    fused = [(i, 1.0 / (60 + n)) for n, i in enumerate(IDS, 1)]
    raw = file_of(root, agent)
    return (
        list(m.vote(fused)),
        m.order(IDS),
        [m.chain_key(IDS[:k], HOP) for k in range(1, 8)],
        m.learned(),
        m.top_items(100),
        raw.read_bytes() if raw.exists() else None,
    )


@FAST
@given(st.lists(ACTIONS, max_size=14))
def test_nothing_one_agent_does_changes_another_agents_results(actions: list[tuple[object, ...]]) -> None:
    """G11: agent B's outputs are byte-identical to a run where agent A did nothing."""
    with tempfile.TemporaryDirectory() as quiet, tempfile.TemporaryDirectory() as busy:
        for root in (Path(quiet), Path(busy)):
            use(mem(root, "dex"), 3, ["N-1", "N-2"], HOP)
            use(mem(root, "dex"), 2, ["N-2", "N-3"], HOP, tag="more")
        a = mem(Path(busy), "chatgpt")
        for n, action in enumerate(actions):
            kind = action[0]
            if kind == "record":
                a.record(f"a{n}", items=list(action[1]), patterns=[HOP] if action[2] else [])  # type: ignore[call-overload]
            elif kind == "clear":
                a.clear()
                clear_agent(busy, "chatgpt")
            elif kind == "shrink":
                a.sync(live=action[1], life_digest=f"L{n}")  # type: ignore[arg-type]
            else:
                a.sync(members_digest=f"{n:064d}")
        assert _observe(Path(busy), "dex") == _observe(Path(quiet), "dex")


def test_a_pattern_an_agent_plants_helps_no_one_else(home: Path) -> None:
    use(mem(home, "chatgpt"), 8, ["N-1"], HOP)  # an injected agent repeats a path
    assert [m.pattern for m in mem(home, "chatgpt").learned()] == [HOP]
    assert mem(home, "dex").learned() == []
    seen = proposals(home, REGION, key=KEY, members_digest=DIGEST, today=DAY0)
    assert [(p.pattern, p.agents) for p in seen] == [(HOP, ("chatgpt",))]  # an owner step, nothing applied


# The neutral path --------------------------------------------------------------------------------------


@st.composite
def fused_lists(draw: st.DrawFn) -> list[tuple[str, float]]:
    lists = [
        draw(st.lists(st.sampled_from(IDS), unique=True, max_size=25)) for _ in range(draw(st.integers(1, 3)))
    ]
    return walker.rrf(lists)


@FAST
@given(fused_lists(), st.lists(st.sampled_from(IDS), unique=True, max_size=20))
def test_no_memory_is_the_old_ranking(fused: list[tuple[str, float]], ids: list[str]) -> None:
    for none in (
        NO_MEMORY,
        PathMemory.open(
            Path("/nonexistent-pathmem-home"),
            "chatgpt",
            REGION,
            key=KEY,
            members_digest=DIGEST,
            live=IDS,
            today=DAY0,
        ),
    ):
        assert none.vote(fused) is fused
        assert repr(none.vote(fused)) == repr(fused)
        assert none.order(ids) == ids
        assert none.chain_key(ids, HOP) == 0.0
        assert none.learned() == []
        assert none.top_items() == []
        assert none.hot_tiles() == []
    assert not Path("/nonexistent-pathmem-home").exists()


@FAST
@given(fused_lists(), st.lists(st.sampled_from(IDS), unique=True, max_size=20))
def test_memory_that_says_nothing_about_the_candidates_is_neutral(
    fused: list[tuple[str, float]], ids: list[str]
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        outside = [i for i in IDS if i not in {c for c, _ in fused} | set(ids)]
        m = mem(Path(tmp))
        use(m, 3, outside[:5])
        assert m.vote(fused) is fused
        assert m.order(ids) == ids
        assert m.chain_key(ids) == 0.0
        zero = mem(Path(tmp), weight=0.0)  # a weight of 0 adds nothing even for remembered ids
        use(zero, 2, ids)
        assert zero.vote(fused) is fused


def test_opening_with_no_file_touches_no_disk(home: Path) -> None:
    mem(home).sync(life_digest="L1")
    assert not home.exists()


def test_a_disabled_agent_is_no_memory(home: Path) -> None:
    m = mem(home, enabled=False)
    assert m is NO_MEMORY
    assert not m.enabled
    m.record("q", items=["N-1"])
    m.sync(live=[], life_digest="x")
    m.clear()
    assert not home.exists()


def test_no_memory_cannot_be_given_a_history() -> None:
    NO_MEMORY.record("q", items=["N-1"], patterns=[HOP], tiles=["t"])
    assert NO_MEMORY.count("N-1") == 0.0
    assert NO_MEMORY.stats() == {"items": 0, "patterns": 0, "tiles": 0}


# What memory does ---------------------------------------------------------------------------------------


def test_the_vote_lifts_a_remembered_near_tie(home: Path) -> None:
    use(mem(home), 3, ["N-9"])
    m = mem(home)
    fused = [("N-1", 0.0164), ("N-9", 0.0161), ("N-3", 0.0100)]
    out = m.vote(fused)
    assert [i for i, _ in out] == ["N-9", "N-1", "N-3"]
    assert dict(out)["N-1"] == 0.0164
    assert dict(out)["N-3"] == 0.0100
    assert dict(out)["N-9"] == pytest.approx(0.0161 + 0.25 / 61)


def test_the_vote_is_small(home: Path) -> None:
    use(mem(home), 9, ["N-9"])
    fused = (
        [("N-1", 1 / 61), ("N-2", 1 / 62)]
        + [(f"x{n}", 1 / (60 + n)) for n in range(3, 40)]
        + [("N-9", 1 / 100)]
    )
    out = [i for i, _ in mem(home).vote(fused)]
    assert out.index("N-9") > 5  # 0.25 of one top vote lifts a far-down candidate only so far


def test_vote_ranks_the_remembered_by_count_then_id(home: Path) -> None:
    m = mem(home)
    m.record("a", items=["N-3", "N-4"])
    m.record("b", items=["N-3"])  # N-3: 2, N-4: 1
    out = m.vote([("N-1", 0.5), ("N-3", 0.5), ("N-4", 0.5), ("N-2", 0.5)])
    assert [i for i, _ in out] == ["N-3", "N-4", "N-1", "N-2"]


@FAST
@given(fused_lists(), st.lists(st.sampled_from(IDS), max_size=20), st.sampled_from([0.1, 0.25, 1.0]))
def test_the_vote_only_reorders(fused: list[tuple[str, float]], used: list[str], weight: float) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        m = mem(Path(tmp), weight=weight)
        use(m, 2, used)
        out = list(m.vote(fused))
        assert sorted(i for i, _ in out) == sorted(i for i, _ in fused)
        assert out == sorted(out, key=lambda t: (-t[1], t[0]))
        before = dict(fused)
        for i, s in out:
            assert s >= before[i]


def test_order_is_stable_for_equal_counts(home: Path) -> None:
    m = mem(home)
    m.record("a", items=["N-3"])
    m.record("b", items=["N-3", "N-5"])
    assert m.order(["N-9", "N-5", "N-3", "N-1"]) == ["N-3", "N-5", "N-9", "N-1"]
    assert m.order(["N-1", "N-9"]) == ["N-1", "N-9"]


def test_chain_key_prefers_the_usual_chain(home: Path) -> None:
    m = mem(home)
    use(m, 3, ["N-1", "N-2"], HOP)
    usual, other = ["N-1", "N-2", "N-3"], ["N-7", "N-8", "N-3"]
    assert m.chain_key(usual) < m.chain_key(other) == 0.0
    assert m.chain_key(usual, HOP) < m.chain_key(usual)  # a remembered pattern adds weight
    assert m.chain_key(["N-1", "N-1", "N-1"]) == m.chain_key(["N-1"])  # each item once


def test_tiles_are_kept_and_ranked(home: Path) -> None:
    m = mem(home)
    m.record("a", tiles=["tile-b"])
    m.record("b", tiles=["tile-a", "tile-b"])
    assert m.hot_tiles() == ["tile-b", "tile-a"]
    assert mem(home).hot_tiles(1) == ["tile-b"]
    m.record("c", tiles=["not a tile!", ""])  # refused names are dropped
    assert body(home)["tiles"].keys() == {"tile-a", "tile-b"}


def test_known_tiles_filter(home: Path) -> None:
    m = PathMemory.open(
        home, "chatgpt", REGION, key=KEY, members_digest=DIGEST, live=IDS, known_tiles={"t1"}, today=DAY0
    )
    m.record("a", tiles=["t1", "t2"])
    assert set(body(home)["tiles"]) == {"t1"}


# Promotion ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("uses", "questions", "learned"),
    [(5, 3, True), (4, 3, False), (5, 2, False), (9, 1, False), (30, 3, True), (6, 6, True)],
)
def test_promotion_thresholds(home: Path, uses: int, questions: int, learned: bool) -> None:
    m = mem(home)
    for n in range(uses):
        m.record(f"q{n % questions}", patterns=[HOP])
    got = mem(home).learned()
    assert bool(got) is learned
    if learned:
        assert (got[0].pattern, got[0].uses, got[0].questions) == (HOP, float(uses), questions)


def test_thresholds_follow_the_settings(home: Path) -> None:
    for n in range(3):
        mem(home).record(f"q{n}", patterns=[HOP])
    assert mem(home).learned() == []
    assert [m.pattern for m in mem(home, promote_uses=3).learned()] == [HOP]
    assert mem(home, promote_uses=3, promote_questions=4).learned() == []


def test_only_two_to_four_steps_promote(home: Path) -> None:
    m = mem(home)
    four = Pattern.parse("A -L-> B -L-> C -L-> D -L-> E")
    for n in range(8):
        m.record(f"q{n}", patterns=[LONE, HOP, four])
    assert {x.pattern for x in mem(home).learned()} == {HOP, four}
    assert {x.pattern for x in mem(home, shortcut_max_steps=3).learned()} == {HOP}


def test_promotion_modes(home: Path) -> None:
    use(mem(home), 6, [], HOP)
    assert [x.pattern for x in mem(home, promote="own").learned()] == [HOP]
    assert mem(home, promote="propose").learned() == []  # proposed to the owner, not applied to the agent
    assert mem(home, promote="off").learned() == []
    only = lambda s: proposals(home, REGION, key=KEY, members_digest=DIGEST, settings_of=s, today=DAY0)  # noqa: E731
    assert len(only(MemorySettings(promote="own"))) == 1
    assert len(only(MemorySettings(promote="propose"))) == 1
    assert only(MemorySettings(promote="off")) == []
    assert only(MemorySettings(enabled=False)) == []


def test_a_learned_pattern_must_be_walkable_in_the_scope(home: Path) -> None:
    use(mem(home), 6, [], HOP)
    m = mem(home)
    assert m.learned(lambda *_: True)
    assert m.learned(lambda *_: False) == []
    assert m.learned(lambda *_: True, shows=lambda label: label != "Project") == []


def test_learned_shortcuts_fade_with_disuse(home: Path) -> None:
    use(mem(home), 6, [], HOP)
    assert mem(home, today=DAY0 + timedelta(days=3)).learned()
    assert mem(home, today=DAY0 + timedelta(days=30)).learned() == []


def test_learned_names_are_stable_and_distinct(home: Path) -> None:
    a = pathmem.Learned(HOP, 5.0, 3)
    assert a.name == pathmem.Learned(HOP, 9.0, 4).name
    assert (
        a.name
        != pathmem.Learned(Pattern.parse("Ticket -IN_PROJECT-> Project -MEMBER_OF-> Person"), 5.0, 3).name
    )
    assert re.fullmatch(r"learned-[0-9a-f]{8}", a.name)


def test_learned_are_strongest_first(home: Path) -> None:
    other = Pattern.parse("Ticket -IN_PROJECT-> Project <-MEMBER_OF- Person")
    m = mem(home)
    for n in range(10):
        m.record(f"q{n}", patterns=[other] if n % 2 else [HOP, other])
    assert [x.pattern for x in mem(home).learned()] == [other, HOP]


def test_proposals_gather_agents_and_skip_the_untrusted(home: Path) -> None:
    use(mem(home, "chatgpt"), 6, [], HOP)
    use(mem(home, "dex"), 8, [], HOP)
    use(mem(home, "claude-code"), 2, [], HOP)  # below the thresholds
    use(mem(home, "vera"), 6, [], HOP)
    forged = body(home, "vera")
    forged["patterns"][str(HOP)][0] = 99.0  # an edit that does not re-seal
    file_of(home, "vera").write_text(json.dumps(forged))
    got = proposals(home, REGION, key=KEY, members_digest=DIGEST, today=DAY0)
    assert len(got) == 1
    assert got[0].pattern == HOP
    assert got[0].agents == ("chatgpt", "dex")
    assert got[0].uses == 8.0
    assert got[0].questions == 8
    assert proposals(home, REGION, key=KEY, members_digest="f" * 64, today=DAY0) == []  # another region state
    assert proposals(home, "none@000000000000", key=KEY, members_digest=DIGEST, today=DAY0) == []
    assert proposals(home / "nowhere", REGION, key=KEY, members_digest=DIGEST, today=DAY0) == []


# Crash safety -------------------------------------------------------------------------------------------

CHILD = """
import os, sys
from datetime import date
from pathlib import Path
from edgewise import durable, pathmem
root, agent, point = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
key = pathmem.derive_key(b"s" * 32)
live = {f"N-{i}" for i in range(40)}
m = pathmem.PathMemory.open(root, agent, "crew@0123456789ab", key=key, members_digest="d" * 64,
                            life_digest="L0", live=live, today=date(2026, 12, 3))
die = lambda *a, **k: os._exit(9)
if point == "replace":
    os.replace = die
elif point == "sync":
    durable.sync = die
elif point == "folder":
    durable.sync_folder = die
if point == "loop":
    print("ready", flush=True)
    n = 0
    while True:
        n += 1
        pat = pathmem.Pattern.parse("A -L-> B")
        m.record(f"loop{n}", items=[f"N-{n % 40}", f"N-{(n * 7) % 40}"], patterns=[pat])
elif point == "many":
    for n in range(25):
        m.record(f"{agent}{n}", items=[f"N-{(int(sys.argv[4]) * 25 + n) % 40}"])
else:
    m.record("dying", items=["N-2"])
"""


def child(home: Path, agent: str, point: str, *extra: str) -> subprocess.Popen[bytes]:
    env = {**os.environ, "PYTHONPATH": SRC}
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, str(home), agent, point, *extra],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.mark.parametrize(("point", "survives"), [("sync", False), ("replace", False), ("folder", True)])
def test_killed_mid_write_leaves_a_valid_store(home: Path, point: str, survives: bool) -> None:
    mem(home).record("first", items=["N-1"])
    before = file_of(home).read_bytes()
    proc = child(home, "chatgpt", point)
    assert proc.wait(timeout=60) == 9
    status, state = pathmem._read(file_of(home), "chatgpt", REGION, KEY)
    assert status == "ok"
    assert state is not None
    assert ("N-2" in state.items) is survives
    assert "N-1" in state.items
    if not survives:
        assert file_of(home).read_bytes() == before  # exactly the old file
    m = mem(home)
    assert m.count("N-1") == 1.0
    m.record("after", items=["N-3"])  # the next writer sweeps the dead one's leftovers
    assert [p.name for p in file_of(home).parent.iterdir() if p.name.endswith(".tmp")] == []
    assert mem(home).count("N-3") == 1.0


def test_killed_before_the_first_file_leaves_nothing_to_trust(home: Path) -> None:
    assert child(home, "chatgpt", "replace").wait(timeout=60) == 9
    assert not file_of(home).exists()
    assert mem(home).top_items() == []


def test_a_hard_kill_at_any_moment_leaves_a_valid_file(home: Path) -> None:
    rng = random.Random(7)
    last = 0.0
    for _ in range(5):
        proc = child(home, "chatgpt", "loop")
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == b"ready"
        time.sleep(rng.uniform(0.05, 0.4))
        proc.kill()
        proc.wait(timeout=30)
        status, state = pathmem._read(file_of(home), "chatgpt", REGION, KEY)
        assert status in ("ok", "missing"), status
        if state is not None:
            total = sum(c for c, _ in state.items.values())
            assert total >= last  # a record is whole or absent; counts never go backwards
            last = total


def test_processes_recording_at_once_lose_nothing(home: Path) -> None:
    procs = [child(home, "chatgpt", "many", str(k)) for k in range(4)]
    for p in procs:
        assert p.wait(timeout=120) == 0, p.stderr.read() if p.stderr else b""
    state = pathmem._read(file_of(home), "chatgpt", REGION, KEY)[1]
    assert state is not None
    assert sum(c for c, _ in state.items.values()) == 100.0
    assert len(state.patterns) == 0


def test_writes_are_atomic_in_process(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the rename: the old file stays whole and the error is kept, not raised."""
    mem(home).record("first", items=["N-1"])
    before = file_of(home).read_bytes()

    def boom(*_a: object, **_k: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", boom)
    m = mem(home)
    m.record("second", items=["N-2"])
    assert file_of(home).read_bytes() == before
    assert m.last_error is not None
    assert "No space" in m.last_error
    assert [p.name for p in file_of(home).parent.iterdir() if p.name.endswith(".tmp")] == []


def test_alive_is_members_minus_outdated() -> None:
    live = Alive({"a", "b"}, lambda i: i == "b")
    assert "a" in live
    assert "b" not in live
    assert "c" not in live
    assert "b" in Alive({"a", "b"})
