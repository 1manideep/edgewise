# The compare runner

The site's Compare view, and Ask's "Same question without Edgewise", can ask a question for real. One
question starts two brand-new Claude Code sessions (`claude -p`) on a small server:

- **open**: Claude with Relate's own MCP server over the whole store (`relate serve --read-only --safe`);
- **scoped**: Claude with Edgewise under the crew grant. Edgewise finds the brief for the question
  before Claude starts, and it comes with the question, as in the example runs (bench arm P). This side
  has no tool at all, so Claude answers in one turn.

Both sides stream their steps to the page while they happen, in the same `edgewise-compare/1` shape the
page plays from its example run. Whenever a live run cannot happen, or stops partway, the page plays the
example run instead.

Code: `src/edgewise/runner/` (the package docstring is the map; the brief is `attach.py`). Server setup:
`deploy/gcp/README.md`, section 6.

```mermaid
flowchart LR
  P[Compare view] -->|GET status| S{live and open?}
  S -->|no| E[play the example run]
  S -->|yes| R[POST stream]
  R -->|refused: JSON error| E
  R -->|200: events| L[draw steps as they come]
  L -->|error event| E
  L -->|result event| D[the finished live run]
```

## Endpoints

The runner listens on loopback; the web server routes `/api/compare/*` to it and nothing else.

| Method and path | What it is for |
|---|---|
| `GET /health` | `{"ok":true,"live":false}`: the process is up, and whether a run could start. No CORS header |
| `GET /status` | what the page may know before it offers a live run |
| `POST /stream` | run one question, streamed as Server-Sent Events |
| `POST /run` | run one question, the whole result as one JSON object when both sides are done |
| `OPTIONS` on status, stream, run | the CORS preflight: 204 for the site's origin, 403 for any other |

Only the site's own origin is answered (plus any page added in `EDGEWISE_RUNNER_ALLOWED_ORIGINS`). A POST
from any other origin, or with no `Origin` header, is refused with 403 before anything runs. Responses
expose `Retry-After` and `X-Compare-Run` (the run id) to the page.

### Status

```json
{
  "live": true,
  "format": "edgewise-compare/1",
  "model": "claude-sonnet-5-5",
  "timeout_seconds": 90.0,
  "question_chars": [3, 300],
  "running": 0,
  "max_concurrent": 1,
  "runs_left_today": 60,
  "resting_for": 0,
  "yours_left_today": 5,
  "yours_running": false,
  "open": true
}
```

- `open` is the one to read: true when a POST now would be admitted.
- `why` is present only when `live` is false, as one plain sentence ("The demo store is being prepared.").
- `resting_for` is the seconds until the usage guard lets runs through again.
- Two counts cover every visitor: `running` and `runs_left_today`. Nothing in it names or counts any one other
  visitor.

### Request

```js
const res = await fetch(BASE + "/stream", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ question }),
  signal: controller.signal,   // aborting stops both sides on the server
});
```

- The body is `{"question": "..."}` and nothing else, as `application/json`, at most 2 KB.
- The question is 3 to 300 characters of plain text once its whitespace is collapsed.
- Read `res.body` as a stream. `EventSource` cannot POST, so it cannot be used here.
- Check `res.ok` first: a refused request is a JSON error with a status code, never a stream.

### The stream

Frames are standard SSE: `id`, `event`, one line of JSON in `data`, then a blank line. A comment line
`: still here` comes every 10 seconds when nothing else does.

| Event | Data | When |
|---|---|---|
| `accepted` | `{run_id, format, question, model, timeout_seconds, sides}` | first, at once; `question` is the cleaned text |
| `side_start` | `{side, startup_ms, model}` | a side's session is up (on the open side, its MCP server connected) |
| `step` | `{side, index, step}` | one finished step of one side |
| `side_done` | `{side, data}` | one side is finished: its steps, totals and answer |
| `result` | the whole `edgewise-compare/1` object | last, when both sides are done |
| `error` | `{code, message, status, fallback: "example", retry_after?}` | last, instead of `result` |

The two sides run at the same time, so their events interleave. Each side's step `index` counts from 0.

Two steps of the open side, from the example run for "Which docs does QRY-134 reference?" in
`site/public/data/suggestions.json`. The tokens, calls and results are a dev-set recording's own. That
recording kept only its total time, so each step's `ms` is an estimate, marked `"estimated": true`
(`site/tools/export_suggestions.py`):

```json
{"kind": "model", "turn": 3, "tokens_in": 2750, "tokens_out": 122, "calls": ["read_cypher"], "ms": 1041, "estimated": true}
{"kind": "tool", "name": "read_cypher", "pre": false, "input": "MATCH (t:Ticket {key:'QRY-134'}) OPTIONAL MATCH (t)-[:REFERENCES]->(d:Doc) RETURN t.key, d.path LIMIT 50", "result": "QRY-134  docs/leadership/plan-perimore-budget.md\nQRY-134  docs/exports/report-template-runbook.md", "items": 3, "private": ["Doc:docs/leadership/plan-perimore-budget.md"], "ms": 14, "estimated": true}
```

- On the open side a tool step is `get_schema` or `read_cypher`, Relate's two tools. On the scoped side the
  only tool step is `brief`.

- `side_done` is final. A side's last step can still grow until Claude Code reports its result.
- The scoped side's first step is its brief, `"pre": true`, sent right after its `side_start` (see the
  next section). The open side has no `pre` step: Claude makes every call itself.
- A model step may carry `"estimated": true` when Claude Code did not report its final output count; a
  tool step may carry `"error": true`.
- `private` lists the private (Leadership) items a call handed over. `totals.private` counts distinct
  items.

## The scoped side's brief

```mermaid
flowchart LR
  G[the run's own crew grant] --> O[Edgewise opens on it]
  O --> B[brief for the question]
  B --> A[question, blank line, the brief]
  A -->|stdin| C[claude -p, no tool]
  C --> T[one turn, the answer]
```

The example runs are bench arm P: Edgewise's `brief` is asked for the question before the model's turn,
and the model gets one message, the question and then the brief under the line "Evidence from the
team's graph for this question (A -TYPE-> B: A links to B):". The live runner does the same for every
run, with the same engine, the run's own crew grant, the crew region and path memory off. The message
on stdin is byte for byte the one arm P sent (the tests hold it to every dev recording). The open side
is not touched: it gets the question alone, and the same command, environment and server as before.

The brief is built before either Claude Code process starts. If it cannot be built, the run stops
with `not_live` before anything is spent, and the page plays the example run. The open side does not
start either, so the comparison is never one-sided (the page ends the whole live run on any error, so a
run with one side could not be shown anyway). The brief has a time limit of its own, the same 90 s; past
it the run stops with `timeout`, unspent. Both sides keep their whole limit from their launch, as before.

How the brief is counted, as in the example runs:

| Counter | What it holds |
|---|---|
| `steps[0]` | `{"kind": "tool", "name": "brief", "pre": true, ...}`: the brief, attached before Claude starts |
| its `ms` | finding the brief and attaching it: the first thing on the side's clock |
| its `items`, `private` | the node ids in the brief's own receipt, and the Leadership ones among them (none, since the crew region holds none) |
| `totals.ms` | the brief's `ms`, then the session from ready to result |
| `totals.tokens_in` | everything the model read, the brief included |
| `totals.tool_calls` | Claude's own calls only, so 0: the brief is not one of Claude's calls |
| `startup_ms` | opening Edgewise and loading its embedding model, then starting Claude Code; not on either side's clock, as arm P's arm was built before its clock started |

The brief's `step` arrives with its `ms` already spent. A page that runs a clock from `side_start`
should start the scoped side's clock at that step's `ms`; `side_done` always has the true totals.

## Limits

| Limit | Default |
|---|---|
| questions running at once, for everyone | 1 |
| questions per visitor per UTC day | 5 |
| questions per UTC day, for everyone | 60 |
| one question, both sides, from their launch to the result (the brief before them has its own 90 s) | 90 s |
| model turns per side | 12 |
| question length | 3 to 300 characters |
| no new run while the Claude usage window is this full | 85% |
| model | Sonnet only |

Sonnet only is held in three places. A setting that names any other model (Opus, Haiku, an alias such
as `opus`) is refused when the runner starts and by `./ops.sh runner set`. Each side's environment points
the `opus` alias and any subagent at the run's own model. And a side whose stream reports a model that
is not Sonnet is stopped at once and plays the example run. Effort goes up to `high`.

A visitor is counted under a salted hash of their address, never the address itself.

### Status codes

Every refusal is JSON: `{"error": {"code", "message"}, "fallback": "example", "retry_after"?}`, with a
`Retry-After` header when there is a wait.

| Status | Code | Meaning |
|---:|---|---|
| 400 | `bad_json` | the body is not a JSON object |
| 403 | `origin_refused` | not the site's page |
| 409 | `visitor_busy` | this visitor's last question is still running |
| 413 | `too_large` | the body is over 2 KB |
| 415 | `json_required` | not `application/json` |
| 422 | `bad_field`, `bad_question` | a field other than `question`, or a question out of bounds |
| 429 | `visitor_daily_cap` | this visitor's questions for the day are used |
| 503 | `busy` | another live question is running |
| 503 | `daily_cap` | the day's questions are used |
| 503 | `usage_guard` | resting until the usage window resets |
| 503 | `not_live` | not ready: not signed in, the store copies not made yet, the brief's model not loaded, or a tool missing |

A run that was admitted and then fails ends the stream with an `error` event: `not_live` (the brief could
not be built; nothing started), `not_signed_in`, `tools_down` (the open side's MCP server did not start),
`usage_limit`, `timeout` (504, both sides stopped), `step_cap` (more than 12 turns) or `run_failed`.

## Isolation

- Each side is a new process with a new, empty home, config folder, temp folder and working folder.
- No saved session, no settings files, no CLAUDE.md and no memory. Only the sign-in token is passed in;
  an API key never is.
- The open side may call its one MCP server's tools and nothing else: no built-in tools, no other server,
  no slash commands. The scoped side has no server and no tool at all. Anything not allowed is denied,
  never asked.
- The question and the brief go to stdin, never on the command line.
- The two sides of one question share nothing, and the store copies they read are read-only. The brief
  is built in the runner under the run's own grant and home, which are deleted with the run.

## The fallback

Anything other than a `result` event means the page plays the example run:

- `status.open` is false, or the status request fails or times out;
- a non-2xx answer to the POST;
- an `error` event, or a stream that ends without `result`;
- a network failure.

The page says why in one quiet line and never calls the example run live. The site is built with the
runner's address in a build setting (`RUNNER_URL` in `site/build.sh`). Left empty, live is off and the page
never makes a request to a runner. The site sends no Content-Security-Policy; if one is added, its
`connect-src` takes the runner's origin from the same setting.

## Settings

Defaults are in `src/edgewise/runner/config.py`; each is an `EDGEWISE_RUNNER_*` setting.

| Setting | Default | |
|---|---|---|
| `EDGEWISE_RUNNER_MODEL` | `claude-sonnet-5-5` | the model both sides use; Sonnet only, any other model is refused |
| `EDGEWISE_RUNNER_TIMEOUT_SECONDS` | 90 | the hard limit for one question |
| `EDGEWISE_RUNNER_MAX_TURNS` | 12 | per side |
| `EDGEWISE_RUNNER_PER_VISITOR_PER_DAY` | 5 | questions per visitor a day |
| `EDGEWISE_RUNNER_DAILY_RUNS` | 60 | questions in all a day |
| `EDGEWISE_RUNNER_USAGE_STOP` | 0.85 | stop taking runs at this share of a usage window |
| `EDGEWISE_RUNNER_PROMPT_MODE` | `replace` | `append` keeps Claude Code's own system prompt and adds the bench's |
| `EDGEWISE_RUNNER_EFFORT` | unset | `low`, `medium` or `high` |
| `EDGEWISE_RUNNER_ALLOWED_ORIGINS` | empty | page addresses besides the site's |

## Tests

`tests/test_runner_run.py` and `tests/test_runner_app.py` run the real runner against a stand-in `claude`
(`tests/runner_fake_claude.py`) that plays recorded dev-set sessions (arm R for the open side, arm P for
the scoped side), so no test makes a live call. `tests/test_runner_convert.py` holds the converted steps to the
same recordings. `tests/runner_support.py` shows how to start it on loopback. `tests/test_runner_attach.py` builds the brief with the real engine on world v2 and holds it to
arm P's own message, byte for byte, on every dev question.
