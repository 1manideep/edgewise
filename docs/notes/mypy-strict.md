# Strict mypy

Run on Dec 9, 2026 with mypy 2.4.1, on Python 3.13.

## The product code: clean

`mypy`, with the settings in `pyproject.toml` (`strict = true`, `files = ["src"]`):

```
Success: no issues found in 154 source files
```

`bash scripts/check.sh` runs this on every check, so a type error in `src/` fails the check.

## Tests and scripts: not yet strict

`mypy --strict src tests scripts`:

```
Found 229 errors in 62 files (checked 340 source files)
```

None of the errors is in `src/`. 219 are in 58 test files and 10 in 4 scripts. Most are test code that passes keyword arguments from a loosely typed dict, passes a test stand-in where the real class is expected, or reads an optional value the test knows is set. A type error does not change how a test runs. They are listed here and left as they are, so the check covers `src/` only.

By error code:

| Code | Errors |
| --- | --- |
| `arg-type` | 91 |
| `attr-defined` | 24 |
| `union-attr` | 16 |
| `unused-ignore` | 16 |
| `no-any-return` | 15 |
| `assignment` | 13 |
| `func-returns-value` | 12 |
| `type-arg` | 9 |
| `call-overload` | 5 |
| `comparison-overlap` | 5 |
| `index` | 5 |
| `no-untyped-call` | 4 |
| `misc` | 4 |
| `no-untyped-def` | 3 |
| `list-item` | 2 |
| `return-value` | 2 |
| `var-annotated` | 1 |
| `dict-item` | 1 |
| `call-arg` | 1 |

By file:

| File | Errors |
| --- | --- |
| `tests/test_relay_e2e.py` | 17 |
| `tests/test_trace.py` | 15 |
| `tests/test_ledger.py` | 14 |
| `tests/test_postings_store.py` | 14 |
| `tests/test_serve_tiles.py` | 9 |
| `tests/test_trace_cost.py` | 9 |
| `tests/test_big_walks.py` | 8 |
| `tests/test_runner_app.py` | 7 |
| `tests/test_brief_count_cite.py` | 6 |
| `tests/test_crew_props.py` | 6 |
| `tests/test_firstrun_speed.py` | 6 |
| `tests/test_review_attacks_r2.py` | 6 |
| `tests/test_rf_readme.py` | 6 |
| `tests/test_rules_lift.py` | 6 |
| `tests/runner_support.py` | 5 |
| `tests/test_life_regression.py` | 5 |
| `tests/test_pathmem.py` | 5 |
| `tests/test_check_1m.py` | 4 |
| `tests/test_tiles_life.py` | 4 |
| `tests/test_hosts.py` | 3 |
| `tests/test_lifted_fences.py` | 3 |
| `tests/test_property.py` | 3 |
| `tests/test_race_units.py` | 3 |
| `tests/test_region.py` | 3 |
| `tests/test_shortest.py` | 3 |
| `tests/test_store_open_swap.py` | 3 |
| `tests/test_sync.py` | 3 |
| `tests/test_audit_integrity.py` | 2 |
| `tests/test_bench_relate_repo.py` | 2 |
| `tests/test_find_scale.py` | 2 |
| `tests/test_id_lists.py` | 2 |
| `tests/test_life_security.py` | 2 |
| `tests/test_race_app.py` | 2 |
| `tests/test_race_engine.py` | 2 |
| `tests/test_ratchet.py` | 2 |
| `tests/test_runner_admission.py` | 2 |
| `tests/test_title_index.py` | 2 |
| `tests/test_ui_api.py` | 2 |
| `tests/test_ui_api_life.py` | 2 |
| `tests/test_bench.py` | 1 |
| `tests/test_brief.py` | 1 |
| `tests/test_clients.py` | 1 |
| `tests/test_crew.py` | 1 |
| `tests/test_crew_idlists.py` | 1 |
| `tests/test_golden.py` | 1 |
| `tests/test_notes_tools.py` | 1 |
| `tests/test_pawl_sim.py` | 1 |
| `tests/test_race_backend.py` | 1 |
| `tests/test_race_harness.py` | 1 |
| `tests/test_realdata_stackexchange.py` | 1 |
| `tests/test_region_rank.py` | 1 |
| `tests/test_review_attacks.py` | 1 |
| `tests/test_rules_grammar.py` | 1 |
| `tests/test_runner_config.py` | 1 |
| `tests/test_runner_convert.py` | 1 |
| `tests/test_runner_run.py` | 1 |
| `tests/test_sp_first_run_cuts.py` | 1 |
| `tests/test_tiles.py` | 1 |
| `scripts/check_1m.py` | 7 |
| `scripts/freeze_brief_digests.py` | 1 |
| `scripts/realdata/build_store.py` | 1 |
| `scripts/realdata/openalex_fetch.py` | 1 |

To see them: `mypy --strict src tests scripts`.
