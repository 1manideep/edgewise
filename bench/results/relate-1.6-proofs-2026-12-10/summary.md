# Edgewise on Relate 1.6.0: the proofs (Dec 10)

Edgewise now runs on Relate 1.6.0 and uses its full-text search, its `ALL SHORTEST` with the region as a
relationship predicate, and region walks inside Relate. These proofs hold that code to what the same tools
handed agents on Relate 1.5.0.

- **The 1.5.0 side:** commit `4ff223a`, the code before the move, with `relate-db` 1.5.0 and stores Relate 1.5.0
  built.
- **The 1.6.0 side:** commit `b601aff`, with `relate-db` 1.6.0 and stores Relate 1.6.0 built. Part 5 ran on
  `b601aff` plus one change to `scripts/prove_relate16.py`, the script that runs these proofs: its fence part
  names the two region test files that may differ from `4ff223a` (below). That change is commit `7065b5a`
  here; `results.json` records the run's own commit, `263f749`, made from `b601aff` before it was carried over.
- **Stores:** every store was copied before it was opened, and every source store was byte-identical
  afterwards.
- **Run:** Dec 10, 09:11 to 09:41 UTC (parts 1 to 4 and 6) and 09:17 to 09:32 UTC (part 5), on a 16-core cloud
  machine shared with other jobs.
- **Command:** [`command.txt`](command.txt). Every number: [`results.json`](results.json).

| Part | What | Result |
|---|---|---|
| 1 | World v2 briefs | All 120 identical (30 DEV questions, 2 scopes, hashed vectors and real embeddings). |
| 2 | Briefs on Relate's own repository | All 320 identical (80 DEV questions, 4 roles). Graph digest and each role's region the same on both sides. |
| 3 | Golden transcript | All 385 calls identical on world v2 with hashed vectors, the 72 `find` calls among them; 386 of 386 with real embeddings; 273 of 273 on world v1; 657 of 657 frozen call digests. |
| 4a | Leak sweep, world v2 | 0 leaks in 110 calls on the crew region (8 canaries, 11 facts, 2 fenced items, 3,706 members). With a renderer that prints a hidden id, the sweep caught 6. |
| 4b | Leak sweep, Relate's repository | 0 of the planted private items reached in 44,137 calls under 4 role grants. Without the fences, the same sweep reached 27. |
| 5 | Fence tests and the two security gates | 626 passed, 0 failed, 1 skipped, in 16 files. |
| 6 | Fresh clone | `uv sync --frozen` installed `relate-db` 1.6.0; `edgewise demo` built world v2 (30 MB), checked its graph digest against the recorded one and served it. With a Relate 1.6.0 CLI, `relate clone` compacted it to 11 MB, digest the same. |

## Notes

- **The freeze check.** `scripts/freeze_brief_digests.py --check --real-store` exits 1 on both sides, with the
  same two lines: `tests/golden/report_v2_readme.md` and `tests/golden/tool_tokens_life.json` were added after
  the freeze file was written, and are unchanged since `4ff223a`. All 120 briefs it checks are identical.
- **The skipped test.** `test_life_security.py::test_g13_shortcuts_never_join_more_than_the_oracle` needs the
  shortcut builder (`edgewise.lifecycle.shortcuts`), which neither commit has, so it skips on both sides.
- **The 80 DEV questions on Relate's repository.** Each brief was compared under each of the 4 roles, each role
  on its own copy of the store. The files, by SHA-256:
  - `bench/relate-repo/questions-dev.toml`: `ee4085dbfe5124608ef14edd9cee0b0b161c9182fb7e18832ffc32f0c5762932`
  - `bench/relate-repo/extra-dev/questions-extra-dev-2.toml`: `7978541047b6cfd45fbe23b09f466896079f13704f484c24d92f5463c6cfa3e6`
  - `bench/relate-repo/extra-dev/questions-extra-dev-3.toml`: `37423d8ab5e6d91c9c480897c0d45881df945f895221f34c827a5a27d9cbcb80`
  - `bench/relate-repo/extra-dev/questions-extra-dev-4.toml`: `ebb533b228f05de40ee07bc5152a6e42a36e2c01014b5c206fadb1f610023248`
- **Test files.** The two security gates, every fence test, `tests/golden` and `tests/conftest.py` are
  byte-identical to `4ff223a`. Two region test files that part 5 runs differ from it:
  - `tests/test_region_native.py` is new: it holds Relate's own region walks to the level-by-level search.
  - `tests/test_region_rank.py` drops the `COMBINE` way of fusing, which Relate 1.6.0 removed with the
    hybrid-search preview.
