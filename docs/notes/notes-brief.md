# The live scoped side gets its brief with the question

Branch `runner-brief`, from integ-dec4 `569ef78`. Commits: `87b7c29` (the change), `667a4f7` (the
embedding model loads in startup), `4aa6324` (docs), `53632cf` (the brief's own time limit), and the one
holding these notes. Nothing pushed or deployed; no Claude call, no cloud command, nothing spent.

## What the example runs did (bench arm P)

The recorded runs the site plays (`pilot-dev-5-notes`, arm P, `PreBriefedArm` in `src/edgewise/bench/arm_attached.py`):

- `prebrief.brief_once(ew, question)` asks Edgewise's `brief` for the question, as a question of its own,
  on the crew grant (crew region, path memory off), and `render` turns it into the tool's text.
- The model gets one user message: `attach(q, [prebrief.block(text)])`, which is the question, a blank
  line, the line "Evidence from the team's graph for this question (A -TYPE-> B: A links to B):" and the
  brief.
- System prompt: the bench's `BASE_PROMPT`. Tools: none. So it answers in one turn.
- The recorded `steps[0]` is `{"kind": "tool", "name": "brief", "pre": true, ...}` and its `ms` is the
  first thing on the side's clock.

## What the live runner does now

```mermaid
flowchart LR
  G[run's crew grant issued] --> O[Edgewise opens on it, model loaded: startup]
  O --> B[brief for the question: on the scoped clock]
  B --> A[question, blank line, HEAD, brief]
  A -->|stdin| S[scoped claude -p, no server, no tool]
  Q[question alone] -->|stdin| P[open claude -p with relate, unchanged]
```

- `src/edgewise/runner/attach.py` (new): `EngineBriefer` loads and checks the run's own grant against the
  run's Edgewise home, loads settings exactly as the old scoped server resolved them (`memory.enabled=off`,
  only `EDGEWISE_MODEL_CACHE` from the environment), opens the walker on the scoped copy with
  `follow_sync=True` and a new embedding model per run, then runs `prebrief.brief_once`, `render` and
  `attach`, and closes. All on one worker thread. The items are the node ids in the brief's own receipt
  in the run's audit log. `Attached.step()` gives the `pre` step.
- `run.py`: the brief is built after the grant and before either Claude Code process starts. The scoped
  stdin is the attached message; the open stdin is the question, as before. `warm()` loads the model
  once at service start; if it cannot, the runner is not live.
- `launch.py`: the scoped side has `{"mcpServers": {}}` with `--strict-mcp-config`, `--tools ""` and no
  `--allowedTools` (there is nothing to allow). Every other flag, the prompt mode and the environment are
  the open side's. All isolation guarantees in the docstring hold for both sides.
- `convert.py`: the `pre` step comes first on the scoped clock; `tool_calls` counts Claude's own calls.
- `__main__.py`: `check` names the embedding model and whether it is on the server; `once` prints the
  brief step.

The message on stdin is byte for byte arm P's: `test_runner_attach.py` builds it with the real engine on
every dev question and compares it to `PreBriefedArm.prepare`, and `test_runner_convert.py` holds it to
all 30 recordings.

## Decision: the scoped side keeps no MCP server

Evidence: arm P had no tools; the brief profile offers only `brief` and `answer` (no read of an item, so
there is no "follow up read" to keep); its instructions tell Claude to call `brief`, which would bring
back the two tool calls the example runs do not have; and tools plus instructions cost about 611 tokens
per turn (arm E 818 prompt tokens against arm P 207, from the bench manifest). Keeping the server would
make the live side a different arm from the one the site shows. One process less per run, too.

## Where it differs from arm P, and why

| Point | Arm P | Live runner | Why |
|---|---|---|---|
| Session client name | `edgewise-bench pre-brief` | `prebrief.CLIENT` | bookkeeping only; the message is identical (tested) |
| System prompt | `BASE_PROMPT` through the API | `BASE_PROMPT` as `claude -p`'s system prompt (prompt mode replace), as on the open side | the live harness may add its own framing; both sides share it, so it stays fair |
| Sync | arm's own open | `follow_sync=True`, as the scoped server opened it | same engine settings as the live server it replaces |
| A refused or failed brief | attached as error text | the run stops `not_live` before anything starts | stricter; never sends Claude an error as evidence |
| Model instance | one per bench run | a new one per run, loaded in startup | nothing of a run stays in the runner |

## The counters and the clock

| Counter | Holds |
|---|---|
| `steps[0]` | the `pre` brief step, as in the example runs |
| its `ms` | `brief_once` + `render` + `attach`: the start of the scoped clock |
| `items`, `private` | the receipt's node ids; Leadership ones among them (none: the crew region holds none, checked on every dev question) |
| `totals.ms` | brief ms, then Claude's session from ready to result |
| `totals.tokens_in` | as Claude Code reports it, so the attached brief is in it |
| `totals.tool_calls` | Claude's own calls: 0 |
| `startup_ms` | opening Edgewise and loading its model, then Claude Code's start; not on the clock, as arm P's arm was built before its clock |

The clock starts at the brief because that is where the question's own work starts: arm P's clock did
the same. Opening the walker and loading the model are setup a running Edgewise does once; they are still
shown, in `startup_ms`.

No new field: `edgewise-compare/1` keeps its shape (`pre` already existed in the recorded steps).

## Time limits

The brief is bounded by the run's 90 s on its own (past it: `timeout`, unspent). Both sides keep their
whole 90 s from their launch, exactly as before, so the open side's limit did not move
(`test_the_sides_keep_their_whole_time_limit_after_the_brief`).

## If the brief cannot be built

503 `not_live`, "The Edgewise brief could not be built.", `spent=False`, no event, no Claude process,
run folders gone, the log names only the exception type (never the question). The open side does not start
either. The task asked for the scoped side to fail while the open side is unaffected; I chose to stop both
because the page ends the whole live run on any `error` event (`app.js` `liveEvent` calls `liveFail`,
which aborts the stream and so stops both sides), so a one sided run could not be shown, and stopping
first spends nothing. The page then shows "The live runner is not taking questions just now." and the
example run. The next run is normal (tested).

## Measured locally, without Claude (chars / 4, the bench's estimate)

Scratch copy of the demo store, the runner's own `prepare`, the real bge model
(`scratchpad/brief-measure/measure.py`, data in `scratchpad/brief-measure/run/measure.json`).

| Question | Attached block | Whole stdin | Items | Leadership | Brief ms (model loaded) |
|---|---|---|---|---|---|
| docs, as the site asks it | 63 | 85 | 2 | 0 | about 490 |
| docs, as recorded | 55 | 64 | 2 | 0 | about 170 |
| count, as the site asks it | 65 | 85 | 7 | 0 | about 170 |
| count, as recorded | 65 | 91 | 7 | 0 | about 170 |
| owner, as the site asks it | 74 | 96 | 1 | 0 | about 470 |
| owner, as recorded | 66 | 78 | 1 | 0 | about 195 |

Arm P's recorded brief steps: 163, 226 and 163 ms. Opening the walker: about 610 to 710 ms (startup).

Prediction for the live scoped side: one turn, no tool call, about 900 tokens in for the docs question
(today's live per turn base of about 1,430, minus about 611 for the brief tool's schema and instructions,
plus the block), against about 4,700 over 3 turns with 2 tool calls today. The example runs show 310, 360
and 345 because the bench called the API with only `BASE_PROMPT`; `claude -p` adds its own overhead on
both sides. Time should drop by the two tool round trips.

## Tests and checks

- Runner tests: 265 passed (`-k runner`). New: `tests/test_runner_attach.py` (real engine; arm P
  identity on every dev question, receipt items, no private item, the two times, model load in startup,
  settings, no path memory, one thread, grant and model refusals, warm). `test_runner_run.py` covers the
  open side launched exactly as at `569ef78` (literal argv, env, MCP config, stdin), the scoped stdin, the
  brief on the clock, brief failure over three kinds of exception, brief timeout, cancel during the brief,
  and the time limit.
- `ruff check` and `ruff format --check` on src and tests: clean. `mypy` (project scope, src): clean.
- `deploy/gcp/tests/run-tests.sh`: 403 passed.
- Full suite through heavy.sh: see the result line at the end of these notes.

## Before it goes live on the VM

1. The pinned bge model must be in the runner's model cache (`/var/lib/edgewise/models`, readable through
   the edgewise group). Otherwise `warm` fails and the runner stays not live; `check` says so.
2. Run `python -m edgewise.runner once "..."` once: it confirms that Claude Code 2.1.340 accepts an empty
   `mcpServers` with `--strict-mcp-config` (not verifiable here without a `claude` call).
3. Restart the runner after the release. Memory: one MCP server less per run, plus the model in the
   runner process; measure with `./ops.sh status` on the first live run.

## Open questions

- The page starts the scoped clock at `side_start`, so while it runs live the scoped time reads behind by
  the brief's ms until `side_done` corrects it. A one line page change (start the clock at the `pre`
  step's ms) would fix it; it is UI, so not done here.
- The not live text for a failed brief is the page's generic one; a specific code would need a page change.
