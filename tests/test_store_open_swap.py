"""Store.open when the file is swapped for a new one while it is being opened (a sync swap)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise import store as store_mod
from edgewise.store import OPEN_TRIES, SWAPPED_WHILE_OPENING, StoreError, _connect


def _fake_connect(failures: list[str]) -> tuple[list[int], Any]:
    calls: list[int] = []
    real = relate.connect

    def connect(path: str, *, read_only: bool) -> relate.Connection:
        calls.append(1)
        if failures:
            raise relate.Error(failures.pop(0))
        return real(path, read_only=read_only)

    return calls, connect


@pytest.fixture
def plain_file(tmp_path: Path) -> Path:
    path = tmp_path / "plain.rl"
    relate.connect(str(path), read_only=False).close()
    return path


def test_a_swap_mid_open_is_tried_again_and_opens_the_new_file(
    plain_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, connect = _fake_connect([f"storage error: {SWAPPED_WHILE_OPENING} {plain_file}"] * 2)
    monkeypatch.setattr(store_mod.relate, "connect", connect)
    monkeypatch.setattr(store_mod, "OPEN_PAUSE_S", 0.0)
    _connect(plain_file, read_only=True).close()
    assert len(calls) == 3


def test_a_file_that_keeps_changing_is_refused_after_the_last_try(
    plain_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, connect = _fake_connect([f"storage error: {SWAPPED_WHILE_OPENING} x"] * OPEN_TRIES)
    monkeypatch.setattr(store_mod.relate, "connect", connect)
    monkeypatch.setattr(store_mod, "OPEN_PAUSE_S", 0.0)
    with pytest.raises(StoreError, match="cannot open the store"):
        _connect(plain_file, read_only=True)
    assert len(calls) == OPEN_TRIES


def test_any_other_open_error_is_raised_at_once(plain_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls, connect = _fake_connect(["storage error: checksum mismatch"])
    monkeypatch.setattr(store_mod.relate, "connect", connect)
    with pytest.raises(StoreError, match="checksum mismatch"):
        _connect(plain_file, read_only=True)
    assert len(calls) == 1
