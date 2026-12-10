# Test tiers

Two tiers, chosen by one list, [tests/slow_tests.txt](../../tests/slow_tests.txt):

| Tier | Command | What runs |
| --- | --- | --- |
| Fast | `pytest -m "not slow"` | every test not on the list |
| Full | `pytest` | every test |

[tests/conftest.py](../../tests/conftest.py) marks each listed test `slow`. A slow test runs as it always
did, in the full suite. `bash scripts/check.sh` runs the fast tier after ruff, strict mypy and the lock
check.

## Measured on Dec 10, 2026

On the same 16-core Debian VM, at the integ-dec10 merge. The runs below shared the VM with each other and with
other checks, so their times are higher than a run alone would give.

Fast tier, at commit 071c8cf, with the list as it was then (1,014 entries), one pytest process:

```
1 failed, 4380 passed, 5 skipped, 1443 deselected in 944.76s (0:15:44)
```

In that run, 79 tests new since Dec 9 were over the bar. They are on the list now, five files whole, because each
of those files has a module fixture whose setup took over 1 s. Fast tier again with the list as it is now:

```
1 failed, 4157 passed, 6 skipped, 1665 deselected in 463.22s (0:07:43)
```

Both failures are the same test, fixed in commit 8839dcf; the second run had loaded it before that commit.

Fast tier once more, at commit fd0b46a, after the slow tier had ended, with lighter checks beside it, one pytest
process:

```
4159 passed, 6 skipped, 1665 deselected in 159.79s (0:02:39)
```

Slow tier, at commit 071c8cf, with the list as it was then (1,443 tests), in four pytest processes started
together, each with a quarter of the test files. The first two fast-tier runs above ran beside them:

| Process | Test files | Passed | Failed | Time |
|---|---:|---:|---:|---:|
| 1 | 41 | 317 | 0 | 3,199 s |
| 2 | 41 | 413 | 1 | 3,028 s |
| 3 | 41 | 334 | 0 | 1,522 s |
| 4 | 42 | 378 | 0 | 1,922 s |

The slow tier took 53 minutes from start to the last process's end. The one failure is
`test_the_block_matches_a_fresh_run[README.md:180]` in `tests/test_readme_transcripts.py`: the README shows
`edgewise demo --download` fetching the 47 MB compacted graph, and that file is not on the `demo-data-v2`
release yet, so the run built the graph instead, as the README says it does when the download fails.

`bash scripts/check.sh` on a fresh clone at commit 53e07c3, in a new venv: `uv pip install -e ".[dev]"` took
2.8 s with uv's cache warm, then `check passed in 277 s`. mypy's first run took 30 s and the fast tier 247 s:

```
4120 passed, 102 skipped, 1666 deselected in 242.58s (0:04:02)
```

`pytest --collect-only` collects 5,888 tests; the fast tier is 4,222 of them. On the same tree with its caches
warm, the check passed in 222 s.

## Measured on Dec 9, 2026

On a 16-core Debian VM that other jobs were sharing, Python 3.13, one pytest process.

Fast tier, at commit 43db24d:

```
3161 passed, 11 skipped, 1221 deselected in 83.41s (0:01:23)
```

`bash scripts/check.sh`, at commit ff98d48: `check passed in 125 s`, of which the fast tier took 101 s.

Full suite: about 85 minutes, as the sum of each of the 160 test files run alone. A single run of the
whole suite builds shared fixtures once, so it should take less; it was not timed in one process.

## How the list was made

1. Each test file ran alone, with every phase of every test timed. A test whose call took 0.3 s or more
   went on the list. A file still running after 150 s was stopped; the tests it had not finished went on
   the list and were timed in later runs.
2. The fast tier ran in one process, timed the same way. A test whose call took 0.15 s or more there, or
   whose setup took 1 s or more, went on the list. So did every test that shares a module fixture with
   such a setup; otherwise the setup only moves to the next test that uses the fixture.
3. test_life_security.py and test_life_regression.py are the security gates. Every test of theirs under
   1 s stays in the fast tier. Their costly tests are on the list, and the full suite runs them.

Each entry carries the time that put it there. tests/test_tiers.py checks that every entry still names a
real test, once, so a renamed slow test cannot slip into the fast tier unnoticed.

## When to change it

A new test that takes long belongs on the list: add its id with its time. A listed test that got fast can
come off.
