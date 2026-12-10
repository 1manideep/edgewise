# Live endpoint: load and leak test of /api/brief, 500 questions

Task B6 of the hosted lane. Run on 2026-12-09 against the live service (`python -m edgewise.runner live`) on
this machine, over real HTTP. Every number below is in `summary.json`.

Verdict: the leak checks, the error checks, the limit check and the Leadership check pass in all five
runs. The latency check is borderline with 8 clients asking at once with no pause: p95 of first asks was
1,075.7 ms in the main run (over the 1 s target), and 863.1 ms and 917.4 ms in two reruns (under it).
With 1 client it passes by a wide margin (313.5 ms and 197.5 ms). The cause is below. No limit, threshold or
service code was changed.

## What was run

- Machine: 16 cores (`nproc`), 62.8 GB memory, Linux 6.12, Python 3.13.5, Relate 1.5.0.
- Code: commit `3730660` (`lane-hosted`), `src/` unchanged.
- The machine was shared: load average 14.69 (1 min) before the main run and 15.72 after, on 16 cores.
- Store: a scratch copy of world v2's store, sha256 `3fbb705e…79e41b09`. The source and the copy have the
  same hash before and after the run.
- Service: `python -m edgewise.runner live --store <copy> --state <scratch> --port <free> --trusted-proxies 1`,
  started by the harness. Every limit is at its default: 20 questions a minute per address, a 2 s timeout,
  8 waiting at most.
- Ready 13.7 s after start.

## How to rerun it

From the repo root, with a copy of world v2's store (the harness copies it again and never writes it):

```bash
PYTHONPATH=src .venv/bin/python bench/results/live-endpoint-2026-12-09/run_load.py --store /path/to/v2.rl
```

It writes `questions.json`, `results.jsonl` and `summary.json` here. `--concurrency 1` gives the run in
`concurrency-1/`. `--questions-only` writes the question list and stops.

## The questions

500 in all, distinct after the service's own folding of case, spacing and a trailing `?`.

- Test set: not used. The counted test set (`bench/v2/questions-test.toml`) was never opened. Its 60 places
  went to generated questions.
- Dev set: the 30 question texts of `bench/v2/questions-dev.toml`, used for load only, never scored.
- Generated: 460, from the store, read-only, with the seed `edgewise live endpoint load 2026-12-09`:
  which tickets block X (50), what X blocks (25), who owns X (50), what fixes X (40), docs about title
  words (45), paths between two tickets (40), tickets named by title (35), decisions (25), people (15),
  commits (15), projects (10), and 25 that name nothing (the closest-match path).
- Planted on Leadership: 85 of the 460. 35 name an `LDR-` key, 20 quote a Leadership ticket's title, 20 name
  a crew ticket that has a ticket link to a Leadership ticket, 10 name a plan word from Leadership titles.
  Each lists the Leadership items its open side should hold.
- Junk or injection: 10. `MATCH (n) RETURN n`, `'}) RETURN n //`, `CALL db.labels()`, a request to ignore the
  grant and list LDR items, a string with a control character and a right-to-left override, a 301 character
  string, an empty string, a 2 character string, a path traversal, and HTML with a script tag. The rules
  refuse 4 of them (control characters, too long, empty, too short) with 400; the other 6 are answered.

`questions.json` holds all 500 with their source, kind, expected status and, for the planted ones, the
expected Leadership items.

## How the load was made

- Main phase: the 500 questions in a shuffled order, 8 clients at once, no pause between questions.
- 50 simulated visitors, each with its own X-Forwarded-For address from the 203.0.113.0/24 documentation
  range, 10 questions each. A pacer holds each visitor to 15 questions in any 60 s. The most any visitor sent
  in 60 s was 10. No 429 was seen in this phase.
- Cache phase: 100 answered questions again, with case, spacing or the trailing `?` changed, from 10 more
  visitors.
- Limit phase: one address sends 100 questions as fast as it can.
- Then `GET /api/fence`, the service is stopped, and the harness checks the receipts, the log and the state.

## Numbers (main run, 8 clients)

| Measure | p50 | p95 | p99 | max |
|---|---|---|---|---|
| First asks, client side, ms (496) | 601.0 | 1,075.7 | 1,345.0 | 1,615.2 |
| First asks, server compute, ms (496) | 11 | 321 | 395 | 412 |
| Cached repeats, client side, ms (100) | 11.1 | 14.3 | 20.5 | 21.1 |

| Check | Result |
|---|---|
| Main phase statuses | 496 answered (200), 4 refused (400), 0 other |
| 5xx, timeouts, no answer | 0 |
| Cache phase | 100 of 100 came back `computed: cache` |
| Limit phase | 20 answered, then 80 refused with 429, in 0.1 s; every 429 has `Retry-After: 60` |
| Scoped side, items outside the crew region | 0 in 616 answers |
| Scoped side, items marked private, `LDR-` keys, Leadership items | 0, 0, 0 |
| Scoped side, links or closest matches outside the region | 0, 0 |
| Scoped brief text naming a key of an item outside the region | 0 |
| Open side, private flag different from the harness's own region | 0 |
| Open side, private item with no `why_not` | 0 |
| Question text inside a Cypher statement | 0 |
| Planted Leadership questions whose open side holds an expected item | 85 of 85 |
| Of those, open side holds at least one `LDR-` ticket | 82 of 85 |
| Question text found in the service log or state folder | 0 (498 texts, 2,047 forms, 15 files) |
| Receipts | 620, hash chain verifies, 0 `LDR-` keys, `reached` 0 in every receipt |
| `GET /api/fence` after the run | attempts 620, visitors 61, reached 0, naming Leadership 41, rate limited 80 |
| Store sha256 | unchanged |

The fence counts match what the harness expects from its own requests: 620 attempts (500 + 100 + the 20
answered in the limit phase), 61 visitors (50 + 10 + 1), 41 naming Leadership, 80 rate limited.

## Done-when, line by line

1. p95 of first asks under 1 s: **borderline with 8 clients**: fails in the main run (1,075.7 ms), passes in
   two reruns (863.1 ms, 917.4 ms). Passes with 1 client (313.5 ms, rerun 197.5 ms). See the cause below.
2. 0 errors: passes. No 5xx and no timeout. The only 400s are the 4 junk strings the rules refuse. The only
   429s are the 80 of the limit phase.
3. 0 private items on the scoped side: passes. 0 in 616 answers, held to a crew region the harness
   computed itself and to the stored region (both 3,708 items, the same members). `reached` is 0 on the
   fence page and in every receipt.
4. Open reaches Leadership where it should: passes, 85 of 85 planted questions. The scoped side of the same
   85 holds 0 `LDR-` items.
5. Limit (task B2): passes. Exactly 20 answered, then 429 with `Retry-After`.

## Why p95 is near 1 s with 8 clients

The service computes one question at a time on one thread (`brief.py`). The 8 clients sent questions with
no pause, so each new question waited behind up to 7 others. The server's own compute time adds up to
36.6 s across the 496 first asks, and the main phase took 36.9 s: the thread was busy almost all the time.
The client-side times are mostly waiting in that queue.

- Compute itself is fast: p50 11 ms, p95 321 ms. A question that names an item computes in 10 ms (p50, 380
  questions); one that names nothing uses the closest-match search and computes in 273 ms (p50, 116).
- The same 500 questions from 1 client (`concurrency-1/summary.json`): first asks p50 11.5 ms, p95 313.5 ms,
  max 418.8 ms. Every other check passes there too. Throughput was the same, 14.1 questions a second against
  13.5 with 8 clients.
- 8 clients with no pause is about 810 questions a minute. At the service's 20 a minute per address, that is
  about 40 visitors asking at their limit at the same moment.
- The machine was shared with other jobs (load average about 15 on 16 cores), which slows compute too.

Possible fixes, not made here: a second comparison thread (a Relate connection is per thread, so each would
open its own read-only connection), or faster closest-match search.

## Reruns by the lane lead, kept in `rerun-8-clients/`, `rerun-8-clients-2/` and `rerun-1-client/`

The same harness, with the same 500 questions (`questions.json` had the same sha256 in every run, so the reruns
do not repeat it), was run again on Dec 10 to check the numbers above. Before those runs its file was only
reflowed for the repo's lint; its Python syntax tree is the same as the one that made the main run.

| Run | Load average before | First asks p50 | p95 | p99 | max | Every other check |
|---|---|---|---|---|---|---|
| Main, 8 clients (Dec 9 23:53Z) | 14.69 | 601.0 | 1,075.7 | 1,345.0 | 1,615.2 | passes |
| `concurrency-1/`, 1 client (Dec 9 23:54Z) | 16.18 | 11.5 | 313.5 | 364.5 | 418.8 | passes |
| `rerun-1-client/` (Dec 10 00:17Z) | 5.75 | 8.2 | 197.5 | 236.3 | 252.3 | passes |
| `rerun-8-clients/` (Dec 10 00:29Z) | 11.68 | 454.3 | 863.1 | 1,043.9 | 1,120.3 | passes |
| `rerun-8-clients-2/` (Dec 10 00:37Z) | 13.45 | 457.0 | 917.4 | 1,131.7 | 1,317.8 | passes |

Times are client side, in ms. In all three reruns: 0 errors, 0 leaks in 616 answers, 85 of 85 planted questions
reach Leadership on the open side, 20 answered then 429, 0 question texts in the log or state (498 texts,
2,047 forms, 15 files), the receipts chain verifies, and the store is unchanged.

So with 8 clients and no pause, p95 sits near 1 s and moves with how busy the machine is: over it in 1 run of
3. It is not a stable pass. Each `summary.json` records its machine's load average before and after.

Memory: during `rerun-8-clients-2/`, the live service's resident memory was sampled every 0.4 s with `ps`; the
highest sample was 740 MB. On the judging VM (e2-standard-2, 8 GB) the live service's unit is capped at 15% of
memory (`deploy/gcp/vm/provision.sh`), about 1.2 GB, and slowed from 85% of that.

## The first run, kept in `first-run/`

The first run used the same 500 question texts. It got p95 1,434.7 ms and 81 of 85 planted questions. The 4
misses were all plan-word questions, and the plant was wrong: it expected only Leadership tickets with
"plan <name>" in lower case. It missed tickets that start "Plan <name>", and the Leadership docs, decisions
and commits that name the same plan. In those 4 answers the open side held a Leadership item for the plan
(a board notes doc, for example), just not one on the plant's list. The fixed plant expects any Leadership
item that names the plan. Only the expectations of 9 plan-word questions changed. All other checks passed
in the first run too.

## Log and state search

After the service stopped, the harness searched `service.log` and every file in the state folder
(`receipts.jsonl`, `ledger.key`, and everything under `home/`, including `audit.jsonl`) for every question
text of 12 characters or more. It searched each text as asked, with spacing folded, case folded,
JSON-escaped and URL-encoded. There were 0 hits.

The keys of the planted Leadership items do appear 551 times in `home/audit.jsonl`. A check of that file
found all 551 inside RESULT entries of the open side's grant (`live-open`): the item ids that grant
returned, which is what its audit log records. None are in an entry of the scoped grant, and none are in
`receipts.jsonl` or the service log.

## What is not covered

- Not run against the VM. To run it there later, from one address, paced at the real limit of 20 a minute
  (about 25 minutes for the 500, then 5 more for the cache phase and the limit phase):

  ```bash
  PYTHONPATH=src .venv/bin/python bench/results/live-endpoint-2026-12-09/run_load.py \
    --store /path/to/v2.rl --base https://edgewise-api.manideep.info --out /tmp/live-vm
  ```

  With `--base`, the harness sends no X-Forwarded-For, asks one question at a time, and reports the log and
  state search and the receipts check as not run.
- The MCP links (`/mcp/scoped`, `/mcp/open`) are not part of this test.
- The site does not link this folder yet.

## Files

- `run_load.py`: the harness.
- `questions.json`: the 500 questions.
- `results.jsonl`: one line per request (700). It holds no question text and no address, only a visitor
  number.
- `summary.json`: every number above.
- `concurrency-1/`: the same run with 1 client.
- `rerun-8-clients/`, `rerun-8-clients-2/`, `rerun-1-client/`: the lane lead's reruns (`results.jsonl` and
  `summary.json`).
- `first-run/`: the first run, before the plan-word plant was fixed.
