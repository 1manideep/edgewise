# Prompt hook latency: before and after the quick path, 30 prompts

Task G7 of the fixes lane, run on 2026-12-10. Claude Code runs `edgewise brief-hook` on every prompt. At
`6cfe4f1` every prompt, even one that names nothing, opened the store, loaded the embedder and searched
before it decided to add nothing. Now the hook first checks the prompt against a names file of the grant's
region and returns before it imports the store when the prompt names nothing; when the prompt names an
item and `edgewise demo` runs on the same store and home, it asks the demo instead of starting Relate and
the model itself. Every number below is in `summary.json`; every run is a line of `raw.jsonl`.

## What was run

- Machine: 16 cores (`nproc`), shared with other jobs: the load average (1 min) of every run is in
  `raw.jsonl`, and its range per row is in the table.
- Checkouts: `before` is `6cfe4f1` (a `git worktree add --detach` of it), `after` is this branch. Each has
  its own copy of world v2's store at `data/demo-v2.rl`.
- For each checkout: `edgewise demo` on a port of its own, `edgewise install claude-code` into a new
  project folder (no `claude` on PATH), then the hook command the installer wrote, run once per prompt as
  Claude Code runs it: a new process through `/bin/sh -c`, from the project folder, the event's JSON on
  stdin. First with the demo running, then again after it stopped.
- Both checkouts issue the hook's grant from the same region, `bench/v2/scope-crew.toml` (the region of the
  demo's `/mcp/scoped`, which `install claude-code` uses now; `6cfe4f1` used the QA region), so they do the
  same work and their outputs compare byte for byte.
- Prompts: `prompts.json`, 15 coding prompts that name nothing and 15 that name an item of the crew region
  by key or by title, written for this run. Each condition starts with two prompts that are not counted
  (one of each kind); the first is in the table as "first, uncounted".

## Results

| checkout | demo | prompts | n | p50 s | p95 s | first, uncounted s | attached | load (1 min) |
|---|---|---|---|---|---|---|---|---|
| before | up | names nothing | 15 | 4.288 | 4.513 | 4.546 | 0 | 5.73 to 7.41 |
| before | up | names something | 15 | 2.668 | 3.246 | 2.505 | 15 | 6.02 to 7.93 |
| before | down | names nothing | 15 | 4.578 | 9.220 | 4.370 | 0 | 6.99 to 9.01 |
| before | down | names something | 15 | 2.720 | 5.871 | 2.287 | 15 | 10.37 to 13.14 |
| after | up | names nothing | 15 | 0.065 | 0.075 | 2.639 | 0 | 8.98 to 9.41 |
| after | up | names something | 15 | 0.095 | 0.123 | 0.124 | 15 | 8.98 to 8.98 |
| after | down | names nothing | 15 | 0.062 | 0.071 | 0.061 | 0 | 8.74 to 8.74 |
| after | down | names something | 15 | 2.448 | 2.579 | 2.516 | 15 | 8.36 to 9.79 |

- A prompt that names nothing: 4.3 to 4.6 s at p50 before, 0.06 s after, with the demo up or down.
- A prompt that names an item: 2.7 s before; 0.1 s after when the demo runs; 2.4 s after when it does not
  (the same in-process brief as before).
- The first uncounted prompt with the demo up (2.6 s) is the hook's first in that home: there is no names
  file yet, so it asks the demo for the brief and the region's names, and the demo opens its walker for
  the grant once. The names file stays current after the demo stops (0.06 s for the first prompt then).
- Output: the 15 naming prompts give the same bytes in all four columns (before and after, demo up and
  down): `outputs.json` holds them, and the script exits 1 when they differ. Nothing in the output varies
  per run, so nothing is normalised.
- Receipts: before, each prompt that names nothing left a receipt (an allow and a result line in the
  audit log, for a guessed brief) and spent the grant's model budget. After, it opens nothing and leaves
  nothing. A prompt that names an item leaves one receipt, under the hook's grant, as before.

## The quick path never skips what the brief would attach

`prefilter-check.json`: `scripts/hook_prefilter_check.py` builds 8,759 prompts from every key and every
title or name of the crew region, each in a varied sentence, plus 1,550 coding prompts that name nothing,
and runs both the quick check and the full brief on each. Missed (the quick check says nothing, the brief
attaches): 0.

## How to rerun it

From the repo root of this branch, with a copy of world v2's store at `data/demo-v2.rl`, and a checkout of
`6cfe4f1` with its own copy:

```bash
git worktree add --detach /tmp/ew-before 6cfe4f1
cp /path/to/demo-v2.rl /tmp/ew-before/data/demo-v2.rl
PYTHONPATH=src .venv/bin/python scripts/hook_latency.py --tree before=/tmp/ew-before --tree after=. \
    --port 7610 --out bench/results/hook-latency-2026-12-10
PYTHONPATH=src .venv/bin/python scripts/hook_prefilter_check.py --store data/demo-v2.rl \
    --scope bench/v2/scope-crew.toml --out bench/results/hook-latency-2026-12-10/prefilter-check.json
```

The latency script puts each checkout's own `src` first on PYTHONPATH for that checkout's commands, works
in a temporary home and project per checkout, uses ports 7610 and 7611, and stops both demos. Here both
scripts ran through the machine's queue for heavy jobs, whose few slots other work shared.
