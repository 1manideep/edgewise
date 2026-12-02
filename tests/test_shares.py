"""Shares (docs/specs/one-memory-many-ais.md section 3): the rule file and the token bound to the reader, the
check with no audit sink, ``edgewise share add`` with its preview and the yes, ``share revoke`` taking
effect on the reader's next check, ``share list``, and the SHARE and UNSHARE lines in the audit log."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import relate
from ratchet_core import Broker, CaveatKind, ProposedToolCall
from typer.testing import CliRunner

from edgewise import Home, Store, cli, clients, memory, shares
from edgewise.audit import verify as audit_verify
from edgewise.cli import NEEDS_YES, app
from edgewise.grants import Gate, Grant, grant_for_store, load_agent, new_agent
from edgewise.memory import MemoryReader, Note, note_digest, write_note
from edgewise.shares import ShareError
from tests.conftest import SCOPES, build_store

T0 = 1796306520.0  # 2026-12-03T14:02Z
NOW = 1796310000.0  # 2026-12-03T15:00Z
DAY = 86400.0
DISPLAY = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
# ChatGPT's region: the Atlas project and what is in it, one step in. Five nodes of the test workspace.
ATL_SCOPE = """id = "atl"
description = "The Atlas project and what is in it."
labels = ["Project", "Ticket", "Doc", "Decision"]

[relationships]
IN_PROJECT = "in"

[region]
start = ["Project:ATL"]
depth = 1
"""
ATL_MEMBERS = {"Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5", "Doc:docs/export.md"}


@pytest.fixture(scope="module")
def share_store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The test workspace in its own store, so the regions written here touch no other test's store."""
    return build_store(tmp_path_factory.mktemp("shares") / "work.rl")


class World:
    """A home with three clients on one store, as ``client add`` leaves it: Claude sees everything and
    writes, ChatGPT sees the Atlas project and writes, Gemini sees everything but people and only reads."""

    def __init__(self, root: Path, store: Path) -> None:
        self.root, self.store = root, store
        self.home = Home(root / "home")
        (root / "atl.toml").write_text(ATL_SCOPE)
        scope_files = {
            "claude": SCOPES / "open.toml",
            "chatgpt": root / "atl.toml",
            "gemini": SCOPES / "no-people.toml",
        }
        self.grants: dict[str, Grant] = {}
        for slot, (name, scope) in enumerate(scope_files.items()):
            self.grants[name] = grant_for_store(
                self.home, store, agent=name, scope_path=scope, ttl_seconds=30 * DAY, write=name != "gemini"
            )
            clients.upsert(self.home, name, DISPLAY[name], slot)
        self.store_id = self.grants["claude"].store_id

    def note(self, agent: str, about: str, text: str, at: float) -> Note:
        """A note through the real write path, with its RESULT receipt, as the walker will leave it."""
        grant = self.grants[agent]
        written = write_note(
            self.home,
            grant=grant,
            region_id=grant.region_id,
            about=about,
            about_label=about.split(":")[0],
            text=text,
            now=at,
        )
        gate = Gate(self.home, grant, load_agent(self.home, agent), grant.store_id)
        gate.receipt("remember", {"session_id": "5be1c0a7", **memory.receipt_fields(written)}, "OK")
        return written

    def share(self, reader: str, author: str, *, ttl: float = 14 * DAY) -> shares.Share:
        made = shares.issue(self.home, reader=reader, author=author, store_id=self.store_id, ttl_seconds=ttl)
        return shares.add(self.home, made)

    def seen(self, reader: str, notes: MemoryReader | None = None) -> set[str]:
        """The note ids ``reader`` would be shown on its own nodes now: its own notes and those of every
        author it holds a live share from, checked the way the walker will check them on each call."""
        members = self.members(reader)
        live = shares.live(
            self.home, reader=reader, identity=load_agent(self.home, reader), store_id=self.store_id
        )
        authors = {reader, *(s.author for s in live)}
        own = notes or MemoryReader(self.home)
        try:
            own.refresh()
            return {n.ref for n in own.notes_about(self.store_id, members, authors)}
        finally:
            if notes is None:
                own.close()

    def members(self, reader: str) -> frozenset[str]:
        with Store.open(self.store, read_only=True) as st:
            regions = shares.reader_regions(self.home, st, reader)
        return frozenset().union(*regions.values())

    def audit(self) -> list[dict[str, Any]]:
        lines = self.home.audit_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]


@pytest.fixture
def world(tmp_path: Path, share_store: Path) -> World:
    w = World(tmp_path, share_store)
    w.note("claude", "Ticket:ATL-1", "The CSV timeout is the export worker's sixty second limit.", T0)
    w.note("claude", "Ticket:BCN-3", "The reset token is checked before the session is made.", T0 + 60)
    w.note("claude", "Decision:D-1", "Queue first, then raise the timeout.", T0 + 120)
    w.note("chatgpt", "Ticket:ATL-2", "Moving to the queue lets exports run past a minute.", T0 + 180)
    return w


def run(world: World, *args: str, code: int = 0, given: str | None = None) -> str:
    out = CliRunner().invoke(app, [*args, "--home", str(world.home.root)], input=given)
    assert out.exit_code == code, out.output
    return out.output


def add_args(world: World, reader: str, author: str) -> list[str]:
    return ["share", "add", "--reader", reader, "--author", author, "--store", str(world.store)]


# The share itself --------------------------------------------------------------------------------------


def test_a_share_shows_the_authors_notes_on_the_readers_own_nodes_and_no_others(world: World) -> None:
    assert world.members("chatgpt") == ATL_MEMBERS
    assert world.seen("chatgpt") == {"Note:N-4"}
    share = world.share("chatgpt", "claude")
    # N-1 is on ATL-1, in ChatGPT's region. N-2 (BCN-3) and N-3 (D-1) are on nodes it cannot see.
    assert world.seen("chatgpt") == {"Note:N-1", "Note:N-4"}
    assert world.seen("claude") == {"Note:N-1", "Note:N-2", "Note:N-3"}  # a share is one way
    assert world.seen("gemini") == set()
    assert re.fullmatch(r"s-[0-9a-f]{8}", share.id)
    assert share.id == "s-" + share.token_id[:8]


def test_the_rule_file_is_four_lines_the_owner_can_read_and_the_token_carries_its_digest(
    world: World,
) -> None:
    share = world.share("chatgpt", "claude")
    rule = shares.rule_path(world.home, "chatgpt", "claude")
    assert rule.read_text() == (
        "# Written by edgewise share add. The share's token carries this file's SHA-256:\n"
        "# edit it and the share stops.\n"
        'kind   = "notes-by-author"\n'
        'reader = "chatgpt"\n'
        'author = "claude"\n'
        f'store  = "{world.store_id}"\n'
    )
    assert share.share_digest == shares.rule_digest(rule.read_text())
    saved = json.loads(shares.token_path(world.home, "chatgpt", "claude").read_text())
    assert saved["id"] == share.id
    assert saved["fingerprint"] == load_agent(world.home, "chatgpt").fingerprint
    for path in (rule, shares.token_path(world.home, "chatgpt", "claude")):
        assert path.stat().st_mode & 0o777 == 0o600


def test_a_share_for_claude_cannot_be_used_by_chatgpts_identity(world: World) -> None:
    share = world.share("claude", "chatgpt")
    chatgpt = load_agent(world.home, "chatgpt")
    assert shares.check(world.home, share, load_agent(world.home, "claude")) == "ALLOW"
    assert shares.check(world.home, share, chatgpt) == "NOT_BOUND"
    assert shares.live(world.home, reader="claude", identity=chatgpt, store_id=world.store_id) == []
    # Copied under ChatGPT's own name, the token is still Claude's: it is skipped, never used.
    folder = shares.folder(world.home)
    for suffix in ("toml", "token"):
        src = folder / f"claude.chatgpt.{suffix}"
        (folder / f"chatgpt.gemini.{suffix}").write_bytes(src.read_bytes())
    assert shares.live(world.home, reader="chatgpt", identity=chatgpt, store_id=world.store_id) == []
    assert world.seen("chatgpt") == {"Note:N-4"}


def test_a_share_token_allows_one_call_and_cannot_be_passed_on(world: World) -> None:
    share = world.share("claude", "chatgpt")
    claude = load_agent(world.home, "claude")
    broker = Broker(secret=world.home.store_secret(world.store_id))
    args = {"author": "chatgpt", "share_digest": share.share_digest}

    def verdict(tool: str, call: dict[str, str], resource: str) -> str:
        decision = broker.authorize(
            share.token,
            presenting_identity=claude,
            proposed_tool_call=ProposedToolCall(tool_name=tool, args=call, resource=resource),
        )
        return "ALLOW" if decision.allowed else decision.reason_code

    memory_uri = shares.resource(world.store_id)
    assert verdict("read_notes", args, memory_uri) == "ALLOW"
    assert verdict("find", args, memory_uri) == "CAVEAT_NOT_SATISFIED"  # a share is not a grant
    assert verdict("remember", args, memory_uri) == "CAVEAT_NOT_SATISFIED"
    assert verdict("read_notes", {**args, "author": "gemini"}, memory_uri) == "CAVEAT_NOT_SATISFIED"
    assert verdict("read_notes", args, "edgewise-memory://another-store") == "CAVEAT_NOT_SATISFIED"
    assert verdict("read_notes", args, f"edgewise://{world.store_id}") == "CAVEAT_NOT_SATISFIED"
    depth = [c.params for c in share.token.caveats if c.kind is CaveatKind.MAX_DEPTH]
    assert depth == [{"depth": 0}]  # never passed on to another agent


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(lambda t: t.replace('author = "gemini"', 'author = "chatgpt"'), id="another-author"),
        pytest.param(lambda t: t.replace('reader = "claude"', 'reader = "gemini"'), id="another-reader"),
        pytest.param(lambda t: re.sub(r'store  = ".*"', 'store  = "another-store"', t), id="another-store"),
        pytest.param(lambda t: t + "# shared until next year\n", id="a-comment"),
        pytest.param(lambda t: t.replace("   = ", " = "), id="whitespace"),
        pytest.param(lambda t: "not toml [", id="not-toml"),
    ],
)
def test_an_edited_rule_file_stops_the_share(world: World, edit: Any) -> None:
    share = world.share("claude", "gemini")
    world.share("chatgpt", "claude")
    rule = shares.rule_path(world.home, "claude", "gemini")
    edited = edit(rule.read_text())
    assert edited != rule.read_text()
    rule.write_text(edited)
    claude = load_agent(world.home, "claude")
    assert shares.check(world.home, share, claude) == "CAVEAT_NOT_SATISFIED"
    assert shares.status(world.home, share) == "broken: its rule file was changed"
    assert shares.live(world.home, reader="claude", identity=claude, store_id=world.store_id) == []
    assert (
        len(
            shares.live(
                world.home,
                reader="chatgpt",
                identity=load_agent(world.home, "chatgpt"),
                store_id=world.store_id,
            )
        )
        == 1
    )


def test_a_deleted_rule_file_or_an_edited_token_file_stops_the_share(world: World) -> None:
    share = world.share("claude", "chatgpt")
    claude = load_agent(world.home, "claude")
    rule = shares.rule_path(world.home, "claude", "chatgpt")
    kept = rule.read_text()
    rule.unlink()
    assert shares.check(world.home, share, claude) == "CAVEAT_NOT_SATISFIED"
    rule.write_text(kept)
    assert shares.check(world.home, share, claude) == "ALLOW"
    # The token file's own fields are not trusted: they must agree with the rule and the signed token.
    token = shares.token_path(world.home, "claude", "chatgpt")
    body = json.loads(token.read_text())
    token.write_text(json.dumps({**body, "author": "gemini"}))
    assert shares.live(world.home, reader="claude", identity=claude, store_id=world.store_id) == []
    token.write_text(json.dumps({**body, "store_id": "another-store"}))
    assert shares.live(world.home, reader="claude", identity=claude, store_id="another-store") == []
    token.write_text("{")
    assert shares.list_shares(world.home) == []


def test_a_share_holds_on_its_own_store_only(world: World) -> None:
    world.share("chatgpt", "claude")
    chatgpt = load_agent(world.home, "chatgpt")
    assert len(shares.live(world.home, reader="chatgpt", identity=chatgpt, store_id=world.store_id)) == 1
    assert shares.live(world.home, reader="chatgpt", identity=chatgpt, store_id="another-store") == []


def test_checking_a_share_writes_no_audit_line(world: World) -> None:
    world.share("chatgpt", "claude")
    before = world.home.audit_path.read_bytes()
    for _ in range(3):
        world.seen("chatgpt")
    assert world.home.audit_path.read_bytes() == before


# Revocation and expiry ---------------------------------------------------------------------------------


def test_revoke_takes_effect_on_the_next_check_with_no_restart(world: World) -> None:
    share = world.share("chatgpt", "claude")
    with MemoryReader(world.home) as notes:  # one long-lived reader, as a running walker holds
        assert world.seen("chatgpt", notes) == {"Note:N-1", "Note:N-4"}
        out = run(world, "share", "revoke", share.id)  # the owner's command; the reader is not restarted
        assert out == f"Revoked {share.id}. ChatGPT stops seeing Claude's notes on its next call.\n"
        assert world.seen("chatgpt", notes) == {"Note:N-4"}
        world.note("claude", "Ticket:ATL-5", "Same timeout as ATL-1.", T0 + 240)  # and nothing comes back
        assert world.seen("chatgpt", notes) == {"Note:N-4"}
    assert shares.status(world.home, share) == "revoked"
    run(world, "share", "revoke", share.id, code=1)


def test_an_expired_share_shows_nothing_and_can_be_replaced(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    share = world.share("chatgpt", "claude", ttl=60)
    assert world.seen("chatgpt") == {"Note:N-1", "Note:N-4"}
    later = time.time() + 120
    monkeypatch.setattr(time, "time", lambda: later)  # Ratchet's clock, and every other one
    assert shares.status(world.home, share) == "expired"
    assert world.seen("chatgpt") == {"Note:N-4"}
    assert f"{share.id}  claude -> chatgpt  expired {shares.ends_on(share)}" in run(world, "share", "list")
    fresh = world.share("chatgpt", "claude")
    assert fresh.id != share.id
    assert world.seen("chatgpt") == {"Note:N-1", "Note:N-4"}


def test_a_second_share_for_a_pair_waits_for_the_first_to_end(world: World) -> None:
    share = world.share("chatgpt", "claude")
    with pytest.raises(ShareError, match=f"already reads claude's notes \\({share.id}, until "):
        world.share("chatgpt", "claude")
    out = run(world, *add_args(world, "chatgpt", "claude"), "--yes", code=1)
    assert f"To change it, revoke it first: edgewise share revoke {share.id}" in out
    shares.revoke(world.home, share.id)
    fresh = world.share("chatgpt", "claude")
    (listed,) = shares.list_shares(world.home)
    assert listed.id == fresh.id != share.id


# share add: the preview and the yes --------------------------------------------------------------------


def test_share_add_without_a_terminal_and_without_yes_refuses_after_the_preview(world: World) -> None:
    out = run(world, *add_args(world, "chatgpt", "claude"), code=1)
    assert out.startswith("ChatGPT would read 1 note by Claude now")
    assert out.endswith(NEEDS_YES + "\n")
    assert not shares.folder(world.home).exists()
    assert {line["decision"] for line in world.audit()} == {"RESULT"}


def test_share_add_prints_every_note_it_would_show_and_counts_the_hidden_ones(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "time", SimpleNamespace(time=lambda: NOW))
    region = world.grants["chatgpt"].region_id
    out = run(world, *add_args(world, "chatgpt", "claude"), code=1)
    assert out == (
        "ChatGPT would read 1 note by Claude now, on a node ChatGPT can already see:\n"
        "  Note:N-1 on Ticket:ATL-1, 2026-12-03T14:02Z: "
        '"The CSV timeout is the export worker\'s sixty second limit."\n'
        "2 more notes by Claude are on nodes ChatGPT cannot see; they stay hidden.\n"
        "Notes Claude writes later show too, on nodes ChatGPT can see, until this share ends on 2026-12-17.\n"
        f"Nothing else changes: ChatGPT's region stays {region} (5 nodes).\n"
        f"{NEEDS_YES}\n"
    )
    world.note("chatgpt", "Ticket:ATL-1", "Line one.\n\tLine   two.", T0 + 300)
    region = world.grants["claude"].region_id
    out = run(world, *add_args(world, "claude", "chatgpt"), "--ttl-days", "1", code=1)
    assert out.splitlines()[:3] == [
        "Claude would read 2 notes by ChatGPT now, all on nodes Claude can already see:",
        '  Note:N-5 on Ticket:ATL-1, 2026-12-03T14:07Z: "Line one. Line two."',
        "  Note:N-4 on Ticket:ATL-2, 2026-12-03T14:05Z: "
        '"Moving to the queue lets exports run past a minute."',
    ]
    assert "until this share ends on 2026-12-04." in out
    assert f"Claude's region stays {region} (13 nodes)." in out


def test_share_add_says_so_when_nothing_or_everything_is_hidden(
    tmp_path: Path, share_store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "time", SimpleNamespace(time=lambda: NOW))
    w = World(tmp_path, share_store)
    out = run(w, *add_args(w, "chatgpt", "gemini"), code=1).splitlines()
    assert out[:2] == [
        "ChatGPT would read no notes by Gemini now: none are on nodes ChatGPT can see.",
        "Notes Gemini writes later show too, on nodes ChatGPT can see, until this share ends on 2026-12-17.",
    ]
    w.note("claude", "Ticket:BCN-3", "The reset token is checked first.", T0)
    out = run(w, *add_args(w, "chatgpt", "claude"), code=1).splitlines()
    assert out[:2] == [
        "ChatGPT would read no notes by Claude now: none are on nodes ChatGPT can see.",
        "1 note by Claude is on a node ChatGPT cannot see; it stays hidden.",
    ]
    w.note("claude", "Person:ana", "Ana owns the export queue.", T0 + 60)
    out = run(w, *add_args(w, "gemini", "claude"), code=1).splitlines()
    assert out[:3] == [
        "Gemini would read 1 note by Claude now, on a node Gemini can already see:",
        '  Note:N-1 on Ticket:BCN-3, 2026-12-03T14:02Z: "The reset token is checked first."',
        "1 more note by Claude is on a node Gemini cannot see; it stays hidden.",
    ]


def test_share_add_asks_and_shares_only_on_y(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    for answer in ("n", "", "no", "yes please", "y es"):
        out = run(world, *add_args(world, "chatgpt", "claude"), code=1, given=answer + "\n")
        assert out.endswith(f"Share? [y/N] {answer}\nNot shared.\n")
    assert not shares.folder(world.home).exists()
    out = run(world, *add_args(world, "chatgpt", "claude"), given=" Y \n")
    (share,) = shares.list_shares(world.home)
    assert out.endswith(
        f"Share? [y/N]  Y \nShared {share.id}. Revoke it with: edgewise share revoke {share.id}\n"
    )
    assert world.seen("chatgpt") == {"Note:N-1", "Note:N-4"}


def test_share_add_with_yes_needs_no_terminal(world: World) -> None:
    out = run(world, *add_args(world, "claude", "chatgpt"), "--yes")
    (share,) = shares.list_shares(world.home)
    assert "Share?" not in out
    assert out.splitlines()[-1] == f"Shared {share.id}. Revoke it with: edgewise share revoke {share.id}"
    assert 14 * DAY - 60 < share.expires_at - time.time() <= 14 * DAY  # 14 days by default


@pytest.mark.parametrize(
    ("reader", "author", "extra", "message"),
    [
        ("claude", "claude", [], "An AI already reads its own notes; a share is from one AI to another."),
        ("claude", "copilot", [], "No agent named 'copilot'."),
        ("Claude!", "chatgpt", [], "'Claude!' is not a valid agent name (reader)."),
        ("claude", "chatgpt", ["--ttl-days", "0"], "--ttl-days must be positive."),
    ],
)
def test_share_add_refuses_a_pair_no_share_can_hold(
    world: World, reader: str, author: str, extra: list[str], message: str
) -> None:
    assert message in run(world, *add_args(world, reader, author), *extra, "--yes", code=1)
    assert not shares.folder(world.home).exists()


def test_share_add_refuses_a_reader_with_no_grant_on_the_store(world: World) -> None:
    new_agent(world.home, "copilot")
    out = run(world, *add_args(world, "copilot", "claude"), "--yes", code=1)
    assert out.startswith("copilot holds no active grant on ")
    assert "work.rl, so a share would show it nothing. Give it one first: edgewise client add copilot" in out


def test_a_planted_note_cannot_move_the_owners_terminal(world: World) -> None:
    last = MemoryReader(world.home)
    (head,) = last.all_notes()[:1]
    last.close()
    fields: dict[str, Any] = {
        **head.props(),
        "seq": head.seq + 1,
        "id": f"N-{head.seq + 1}",
        "author": "claude",
        "about": "Ticket:ATL-2",
        "text": "Fine.\x1b[2J\x9b31m ‮gnp.exe",
        "prev": head.digest,
    }
    fields["digest"] = note_digest(fields)
    conn = relate.connect(str(memory.store_path(world.home)))
    try:
        conn.execute("CREATE (n:Note) SET n = $f", {"f": fields})
    finally:
        conn.close()
    memory._write_head(world.home, fields["seq"], fields["digest"])
    out = run(world, *add_args(world, "chatgpt", "claude"), code=1)
    assert '"Fine.\\u001b[2J\\u009b31m \\u202egnp.exe"' in out
    assert not {"\x1b", "\x9b", "‮"} & set(out)


def test_quoted_matches_the_note_line_grammar_for_every_note_remember_can_store() -> None:
    for text in ("Plain.", "Ünïcödé, “quotes” and \\ backslash", "tab\there and\nnew line", "  pad  "):
        assert memory.quoted(text) == json.dumps(" ".join(text.split()), ensure_ascii=False)
    assert memory.quoted("\U000f0000 private") == '"\\udb80\\udc00 private"'
    assert memory.minute(round(T0 * 1000)) == "2026-12-03T14:02Z"


# share list and the audit log --------------------------------------------------------------------------


def test_share_list_shows_state_notes_now_and_use(world: World) -> None:
    assert run(world, "share", "list") == (
        "No shares yet. Add one with: edgewise share add --reader NAME --author NAME --store PATH\n"
    )
    a = world.share("chatgpt", "claude")
    b = world.share("claude", "gemini")
    until = shares.ends_on(a)
    assert run(world, "share", "list") == (
        f"{a.id}  claude -> chatgpt  active until {until}  not used yet\n"
        f"{b.id}  gemini -> claude  active until {until}  not used yet\n"
    )
    # Two calls by ChatGPT that showed notes through the share, as their receipts will record it.
    gate = Gate(world.home, world.grants["chatgpt"], load_agent(world.home, "chatgpt"), world.store_id)
    for _ in range(2):
        gate.receipt("find", {"session_id": "0d4c9e21", "notes": ["Note:N-1"], "shares": [a.id]}, "OK")
    last = time.strftime("%H:%M", time.gmtime(world.audit()[-1]["timestamp"]))
    out = run(world, "share", "list", "--store", str(world.store))
    assert out.splitlines() == [
        f"{a.id}  claude -> chatgpt  active until {until}  1 note now, used in 2 calls, last {last} UTC",
        f"{b.id}  gemini -> claude  active until {until}  0 notes now, not used yet",
    ]
    run(world, "share", "revoke", b.id)
    assert run(world, "share", "list").splitlines()[1] == f"{b.id}  gemini -> claude  revoked  not used yet"
    run(world, "share", "list", "--store", str(world.root / "missing.rl"), code=1)


def test_share_list_counts_past_audit_lines_it_cannot_read(world: World) -> None:
    share = world.share("chatgpt", "claude")
    gate = Gate(world.home, world.grants["chatgpt"], load_agent(world.home, "chatgpt"), world.store_id)
    gate.receipt("find", {"session_id": "0d4c9e21", "notes": ["Note:N-1"], "shares": [share.id]}, "OK")
    last = time.strftime("%H:%M", time.gmtime(world.audit()[-1]["timestamp"]))
    with world.home.audit_path.open("a", encoding="utf-8") as fh:
        # A RESULT line whose body is a hash, then a line torn mid-write: audit verify reports both.
        hashed = {"decision": "RESULT", "args_digest": "sha256:" + "0" * 64, "x": '"shares'}
        fh.write(json.dumps(hashed) + "\n")
        fh.write('{"decision": "RESULT", "args_digest": "{\\"shares\\": [\\"' + share.id)
    until = shares.ends_on(share)
    assert run(world, "share", "list").splitlines() == [
        f"{share.id}  claude -> chatgpt  active until {until}  used in 1 call, last {last} UTC"
    ]


def test_share_and_unshare_lines_are_recorded_and_the_chain_verifies(world: World) -> None:
    share = world.share("chatgpt", "claude")
    shares.revoke(world.home, share.id)
    share_line, unshare_line = (line for line in world.audit() if line["tool_name"] == "share")
    for line, decision, reason in (
        (share_line, "SHARE", "OWNER_YES"),
        (unshare_line, "UNSHARE", "OWNER_REVOKED"),
    ):
        assert line["decision"] == decision
        assert line["reason_code"] == reason
        assert line["delegation_chain"] == ["human:owner"]
        assert line["token_id"] == share.token_id
        assert line["resource"] == f"edgewise-memory://{world.store_id}"
        assert json.loads(line["args_digest"]) == {
            "reader": "chatgpt",
            "author": "claude",
            "share_id": share.id,
            "share_digest": share.share_digest,
            "expires_at": json.loads(shares.token_path(world.home, "chatgpt", "claude").read_text())[
                "expires_at"
            ],
        }
    assert audit_verify(world.home.audit_path).ok
    assert run(world, "audit", "verify").startswith(f"ok: {len(world.audit())} entries, chain intact")
    assert memory.verify(world.home) == []  # the share lines are not remember receipts


def test_revoke_refuses_an_id_that_is_not_a_share(world: World) -> None:
    assert "is not a share id" in run(world, "share", "revoke", "3f9a2c1b", code=1)
    assert "No share s-00000000 in this home" in run(world, "share", "revoke", "s-00000000", code=1)
