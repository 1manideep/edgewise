"""The audit log cannot be forged quietly: every attack below makes verify fail, with its reason.

The log is Ratchet's unkeyed sha256 chain. Alone it proves only that the lines agree with each other, so
anyone can cut the end off, delete it, or edit a line and recompute every hash after it. Edgewise signs
the log's head (entry count and last hash) with a key derived from each store secret, and seals every
answer record into its receipt."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from ratchet_core import JsonlAuditSink, build_entry, verify_audit_chain
from typer.testing import CliRunner

from edgewise import EdgewiseError, Home, verify
from edgewise.audit import GENESIS_HASH, head_path
from edgewise.cli import app
from tests.conftest import walker

QUESTION = "which ticket blocks the export, privately asked"


def _walk(store_path: Path, home: Home) -> str:
    """One session: find, walk, answer and why. Returns the answer's id."""
    with walker(store_path, "open", home) as ew:
        s = ew.start(QUESTION)
        hit = ew.find("CSV export times out", k=2, session=s)
        ew.walk(hit.nodes[0].id, types=["BLOCKS"], session=s)
        done = ew.answer("ATL-2 blocks the export.", ["Ticket:ATL-2"], session=s)
        ew.why(done.answer_id)
        return done.answer_id


@pytest.fixture
def walked(store_path: Path, home: Home) -> tuple[Home, str]:
    answer_id = _walk(store_path, home)
    check = verify(home.audit_path)
    assert check.ok, check.reason
    return home, answer_id


def _reason(home: Home) -> str:
    check = verify(home.audit_path)
    assert not check.ok
    assert check.reason is not None
    assert "\n" not in check.reason  # one line
    return check.reason


def _rehash(lines: list[str]) -> list[str]:
    """Recompute every hash the way Ratchet does, with plain sha256: no key is needed."""
    out, prev = [], GENESIS_HASH
    for line in lines:
        rec = json.loads(line)
        body = {k: v for k, v in rec.items() if k not in ("prev_hash", "entry_hash")}
        body["prev_hash"] = prev
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        rec["prev_hash"], rec["entry_hash"] = prev, hashlib.sha256(canonical.encode()).hexdigest()
        prev = rec["entry_hash"]
        out.append(json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return out


# The four attacks in the brief, one test each -----------------------------------------------------------


def test_cutting_the_last_entries_off_fails(walked: tuple[Home, str]) -> None:
    home, _ = walked
    lines = home.audit_path.read_text().splitlines()
    home.audit_path.write_text("\n".join(lines[:-2]) + "\n")
    assert verify_audit_chain(home.audit_path)  # Ratchet alone cannot see it
    n = len(lines)
    assert (
        _reason(home) == f"the log has {n - 2} entries, but its signed head says {n}: the last 2 were cut off"
    )
    assert verify(home.audit_path).first_bad_line == n - 1
    home.audit_path.write_text("\n".join(lines[:-1]) + "\n")
    assert _reason(home).endswith("the last 1 was cut off")


def test_editing_a_receipt_and_rehashing_with_plain_sha256_fails(walked: tuple[Home, str]) -> None:
    home, _ = walked
    lines = home.audit_path.read_text().splitlines()
    denied = json.loads(lines[0])
    denied["decision"] = "DENY"  # rewrite history: the first call was refused
    forged = _rehash([json.dumps(denied), *lines[1:]])
    home.audit_path.write_text("\n".join(forged) + "\n")
    assert verify_audit_chain(home.audit_path)  # Ratchet alone cannot see it
    assert _reason(home) == (
        "the log was rewritten: its last entry is not the one its signed head names "
        "(an entry was edited and the hashes recomputed, or the log was replaced)"
    )


def test_deleting_the_log_fails(walked: tuple[Home, str]) -> None:
    home, _ = walked
    n = len(home.audit_path.read_text().splitlines())
    home.audit_path.unlink()
    assert verify_audit_chain(home.audit_path)  # Ratchet alone calls a missing log valid
    assert _reason(home) == f"the log is gone, but its signed head says it held {n} entries"
    home.audit_path.write_bytes(b"")  # emptied rather than deleted
    assert _reason(home) == f"the log has 0 entries, but its signed head says {n}: the last {n} were cut off"


def test_editing_an_answer_fails_and_why_refuses_it(store_path: Path, walked: tuple[Home, str]) -> None:
    home, answer_id = walked
    path = home.root / "answers" / f"{answer_id}.json"
    record = json.loads(path.read_text())
    record["text"] = "ATL-9 blocks the export."
    path.write_text(json.dumps(record, indent=2))
    n = _answer_entry(home, answer_id)
    assert _reason(home) == (
        f"answer {answer_id} (entry {n}) was changed after it was given: "
        "its record no longer matches its receipt"
    )
    with (
        walker(store_path, "open", home) as ew,
        pytest.raises(EdgewiseError, match="changed after it was given"),
    ):
        ew.why(answer_id)
    receipts = [json.loads(line) for line in home.audit_path.read_text().splitlines()]
    assert receipts[-1]["reason_code"] == "REFUSED"
    assert receipts[-1]["tool_name"] == "why"
    assert "answer changed" in receipts[-1]["args_digest"]


def _answer_entry(home: Home, answer_id: str) -> int:
    for n, line in enumerate(home.audit_path.read_text().splitlines(), start=1):
        rec = json.loads(line)
        if rec["tool_name"] == "answer" and rec["decision"] == "RESULT" and answer_id in rec["args_digest"]:
            return n
    raise AssertionError(answer_id)


# Around the attacks: the head, the secrets and the answers --------------------------------------------------


def test_deleting_the_head_and_the_log_together_fails(walked: tuple[Home, str]) -> None:
    home, _ = walked
    home.audit_path.unlink()
    head_path(home.audit_path).unlink()
    assert _reason(home).startswith(
        "the log and its signed head, audit.head, are both missing, but this home holds"
    )
    home.audit_path.write_bytes(b"")
    assert _reason(home).startswith("the log and its signed head, audit.head, are both missing")


def test_deleting_the_head_alone_fails(walked: tuple[Home, str]) -> None:
    home, _ = walked
    head_path(home.audit_path).unlink()
    assert _reason(home).startswith("the signed head, audit.head, is missing: it was deleted")


def test_deleting_the_secrets_too_fails_while_grants_remain(walked: tuple[Home, str]) -> None:
    home, _ = walked
    home.audit_path.unlink()
    head_path(home.audit_path).unlink()
    shutil.rmtree(home.root / "secrets")
    assert _reason(home) == "grants were issued in this home, but its store secrets are gone"


def test_a_head_signed_without_the_key_fails(walked: tuple[Home, str]) -> None:
    home, _ = walked
    lines = home.audit_path.read_text().splitlines()
    forged = _rehash(lines[:-1])
    home.audit_path.write_text("\n".join(forged) + "\n")
    head = json.loads(head_path(home.audit_path).read_text())
    head["entries"], head["last"] = len(forged), json.loads(forged[-1])["entry_hash"]
    head_path(home.audit_path).write_text(json.dumps(head, sort_keys=True, separators=(",", ":")) + "\n")
    assert "does not match: the head was edited or forged" in _reason(home)


def test_a_planted_store_secret_does_not_vouch_for_the_log(walked: tuple[Home, str]) -> None:
    home, _ = walked
    (home.root / "secrets" / "planted").write_bytes(b"k" * 32)
    assert _reason(home) == "audit.head is not signed for store planted: it was replaced or forged"


def test_entries_written_past_the_head_without_a_key_fail(walked: tuple[Home, str]) -> None:
    home, _ = walked
    sink = JsonlAuditSink(home.audit_path)  # Ratchet's own sink: it chains, but cannot sign
    lines = home.audit_path.read_text().splitlines()
    prev = json.loads(lines[-1])["entry_hash"]
    sink.append(
        build_entry(
            prev_hash=prev, delegation_chain=("x",), tool_name="t", args={}, resource=None,
            decision="RESULT", reason_code="OK", token_id="t", store_raw_args=True,
        )
    )  # fmt: skip
    assert verify_audit_chain(home.audit_path)
    n = len(lines) + 1
    assert _reason(home).startswith(f"entry {n} came after the signed head")


def test_a_deleted_answer_and_a_planted_one_fail(walked: tuple[Home, str]) -> None:
    home, answer_id = walked
    path = home.root / "answers" / f"{answer_id}.json"
    body = path.read_bytes()
    path.unlink()
    n = _answer_entry(home, answer_id)
    assert _reason(home) == f"answer {answer_id} (entry {n}) is gone from answers/"
    path.write_bytes(body)
    assert verify(home.audit_path).ok
    (home.root / "answers" / "0123456789abcdef.json").write_bytes(body)
    assert _reason(home) == (
        "answers/0123456789abcdef.json has no answer receipt in the log: "
        "it was added by hand, or its receipt was cut"
    )


def test_a_whole_home_rolled_back_passes_alone_but_fails_its_checkpoint(
    store_path: Path, walked: tuple[Home, str], tmp_path: Path
) -> None:
    home, _ = walked
    snapshot = tmp_path / "snapshot"
    shutil.copytree(home.root, snapshot)
    _walk(store_path, home)
    later = verify(home.audit_path)
    assert later.ok
    assert later.checkpoint is not None
    shutil.rmtree(home.root)
    shutil.copytree(snapshot, home.root)  # the whole home, as it was: consistent, so it verifies
    assert verify(home.audit_path).ok
    count, last = later.checkpoint.split(":")
    rolled = verify(home.audit_path, checkpoint=(int(count), last))
    assert not rolled.ok
    assert rolled.reason == (
        f"the log no longer holds checkpoint {count}:{last[:12]}: it was rolled back or rewritten since the "
        "checkpoint was taken"
    )


def test_a_clean_home_verifies_with_a_checkpoint_it_still_holds(
    store_path: Path, walked: tuple[Home, str]
) -> None:
    home, _ = walked
    first = verify(home.audit_path)
    assert first.checkpoint is not None
    _walk(store_path, home)  # the log grows past the checkpoint: that is fine
    count, last = first.checkpoint.split(":")
    assert verify(home.audit_path, checkpoint=(int(count), last)).ok


def test_a_fresh_home_verifies_and_signs_from_its_first_secret(tmp_path: Path) -> None:
    home = Home(tmp_path / "fresh")
    assert verify(home.audit_path).ok
    home.store_secret("s-1", create=True)
    assert head_path(home.audit_path).is_file()
    check = verify(home.audit_path)
    assert check.ok
    assert check.entries == 0


def test_a_second_store_signs_the_same_log(store_path: Path, walked: tuple[Home, str]) -> None:
    home, _ = walked
    home.store_secret("second-store", create=True)
    head = json.loads(head_path(home.audit_path).read_text())
    assert set(head["macs"]) == {*home.store_ids()}
    assert len(head["macs"]) == 2
    assert verify(home.audit_path).ok
    _walk(store_path, home)
    assert verify(home.audit_path).ok


# Sealing: the owner's way out of a crash, never a way to launder a cut ------------------------------------


def test_seal_signs_a_log_from_before_heads_and_refuses_to_sign_over_a_cut(walked: tuple[Home, str]) -> None:
    home, _ = walked
    runner = CliRunner()
    lines = home.audit_path.read_text().splitlines()
    home.audit_path.write_text("\n".join(lines[:-1]) + "\n")
    refused = runner.invoke(app, ["audit", "seal", "--yes", "--home", str(home.root)])
    assert refused.exit_code == 1
    assert "Sealing never signs over that" in refused.output
    assert not verify(home.audit_path).ok

    home.audit_path.write_text("\n".join(lines) + "\n")
    head_path(home.audit_path).unlink()  # a log from before signed heads
    assert runner.invoke(app, ["audit", "seal", "--home", str(home.root)]).exit_code == 1  # no yes, no tty
    sealed = runner.invoke(app, ["audit", "seal", "--yes", "--home", str(home.root)])
    assert sealed.exit_code == 0, sealed.output
    assert f"Sealed {len(lines)} entries" in sealed.output
    assert verify(home.audit_path).ok


def test_cli_prints_the_reason_and_takes_a_checkpoint(walked: tuple[Home, str]) -> None:
    home, _ = walked
    runner = CliRunner()
    ok = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert ok.exit_code == 0
    assert ok.output.startswith(f"ok: {verify(home.audit_path).entries} entries, chain intact")
    checkpoint = ok.output.split("checkpoint ")[1].split()[0]
    held = runner.invoke(app, ["audit", "verify", "--checkpoint", checkpoint, "--home", str(home.root)])
    assert held.exit_code == 0
    bad = runner.invoke(app, ["audit", "verify", "--checkpoint", "nope", "--home", str(home.root)])
    assert bad.exit_code == 1
    assert "is not a checkpoint" in bad.output
    home.audit_path.unlink()
    broken = runner.invoke(app, ["audit", "verify", "--home", str(home.root)])
    assert broken.exit_code == 1
    assert broken.output.startswith("BROKEN: the log is gone, but its signed head says it held")


# Any damage at all: random byte edits, line deletions and truncations of the log, head and answer --------


@pytest.fixture(scope="module")
def pristine(store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("pristine") / "home"
    _walk(store_path, Home(root))
    assert verify(Home(root).audit_path).ok
    return root


def _targets(root: Path) -> list[Path]:
    answers = sorted((root / "answers").glob("*.json"))
    assert answers
    return [root / "audit.jsonl", root / "audit.head", *answers]


def _damage(data: bytes, kind: str, a: int, b: int) -> bytes:
    if kind == "edit":
        at = a % len(data)
        new = (data[at] + 1 + b % 255) % 256  # any other byte
        return data[:at] + bytes([new]) + data[at + 1 :]
    if kind == "delete-line":
        lines = data.split(b"\n")
        lines = [line for line in lines if line] if len(lines) > 1 else lines
        del lines[a % len(lines)]
        return b"".join(line + b"\n" for line in lines) if data.endswith(b"\n") else b"\n".join(lines)
    return data[: a % len(data)]  # truncate


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    target=st.integers(min_value=0, max_value=2),
    kind=st.sampled_from(["edit", "delete-line", "truncate"]),
    a=st.integers(min_value=0, max_value=1 << 20),
    b=st.integers(min_value=0, max_value=1 << 20),
)
def test_any_damage_to_the_log_head_or_an_answer_fails(
    pristine: Path, target: int, kind: str, a: int, b: int
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "home"
        shutil.copytree(pristine, root)
        path = _targets(root)[target]
        data = path.read_bytes()
        damaged = _damage(data, kind, a, b)
        assert damaged != data
        path.write_bytes(damaged)
        check = verify(root / "audit.jsonl")
        assert not check.ok, (path.name, kind, a, b)
        assert check.reason
        assert "\n" not in check.reason


def test_a_wiped_home_looks_fresh_alone_but_fails_its_checkpoint(walked: tuple[Home, str]) -> None:
    home, _ = walked
    check = verify(home.audit_path)
    assert check.checkpoint is not None
    shutil.rmtree(home.root)  # secrets, grants, log, head and answers: everything
    assert verify(home.audit_path).ok  # indistinguishable from a home never used
    count, last = check.checkpoint.split(":")
    wiped = verify(home.audit_path, checkpoint=(int(count), last))
    assert not wiped.ok
    assert wiped.reason is not None
    assert wiped.reason.startswith(f"the log no longer holds checkpoint {count}:")
