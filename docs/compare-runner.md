# The compare runner

The site's Compare view, and Ask's "Same question without Edgewise", can ask a question for real. One
question starts two brand-new Claude Code sessions (`claude -p`) on a small server:

- **open**: Claude with Relate's own MCP server over the whole store (`relate serve --read-only --safe`);
- **scoped**: Claude with Edgewise under the crew grant (`edgewise serve --profile brief`).

Both sides stream their steps to the page while they happen, in the same `edgewise-compare/1` shape the
page plays from its example run. Whenever a live run cannot happen, or stops partway, the page plays the
example run instead.

Code: `src/edgewise/runner/` (the package docstring is the map). Server setup: `deploy/gcp/README.md`,
section 6.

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
  "timeout_seconds": 90,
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
- Nothing in it is about other visitors.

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
| `side_start` | `{side, startup_ms, model}` | a side's session is up and its MCP server connected |
| `step` | `{side, index, step}` | one finished step of one side |
| `side_done` | `{side, data}` | one side is finished: its steps, totals and answer |
| `result` | the whole `edgewise-compare/1` object | last, when both sides are done |
| `error` | `{code, message, status, fallback: "example", retry_after?}` | last, instead of `result` |

The two sides run at the same time, so their events interleave. Each side's step `index` counts from 0.

```json
{"kind": "model", "turn": 1, "tokens_in": 9120, "tokens_out": 212, "calls": ["search"], "ms": 3410}
{"kind": "tool", "name": "search", "pre": false, "input": "...", "result": "...", "items": 7,
 "private": ["<node id>"], "ms": 640}
```

- `side_done` is final. A side's last step can still grow until Claude Code reports its result.
- A live run has no `pre: true` steps: Claude makes every call itself.
- A model step may carry `"estimated": true` when Claude Code did not report its final output count; a
  tool step may carry `"error": true`.
- `private` lists the private (Leadership) items a call handed over. `totals.private` counts distinct
  items.

## Limits

| Limit | Default |
|---|---|
| questions running at once, for everyone | 1 |
| questions per visitor per UTC day | 5 |
| questions per UTC day, for everyone | 60 |
| one question, both sides, start to finish | 90 s |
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
| 503 | `not_live` | not ready: not signed in, the store copies not made yet, or a tool missing |

A run that was admitted and then fails ends the stream with an `error` event: `not_signed_in`,
`tools_down` (a side's MCP server did not start), `usage_limit`, `timeout` (504, both sides stopped),
`step_cap` (more than 12 turns) or `run_failed`.

## Isolation

- Each side is a new process with a new, empty home, config folder, temp folder and working folder.
- No saved session, no settings files, no CLAUDE.md and no memory. Only the sign-in token is passed in;
  an API key never is.
- Each side may call its one MCP server's tools and nothing else: no built-in tools, no other server, no
  slash commands. Anything not allowed is denied, never asked.
- The two sides of one question share nothing, and the store copies they read are read-only.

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

`tests/test_runner_*.py` run the real runner against a stand-in `claude`
(`tests/runner_fake_claude.py`) that plays recorded dev-set sessions, so no test makes a live call.
`tests/runner_support.py` shows how to start it on loopback.
