# Notes: the compare runner

The site's Compare view, and Ask's "Same question without Edgewise", can now run for real. One question
starts two brand-new Claude Code sessions on a small VM (`claude -p`, signed in to Mani's plan):

- **open**: Claude with Relate's own MCP server over the whole store (`relate serve --read-only --safe`);
- **scoped**: Claude with Edgewise under the crew grant (`edgewise serve --profile brief`).

Both sides stream their steps to the page as they happen, in the same `edgewise-compare/1` shape the page
already plays from the example run. When anything is not right (not signed in, busy, a cap, a failure,
no network), the page plays the example run, as it does today.

Code: `src/edgewise/runner/` (package docstring first). VM side: `deploy/gcp/` (README section 6).
Nothing here has run against Google Cloud or a live Claude: every test uses stand-ins.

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

## 1. Endpoints

Base URL: `https://edgewise.manideep.info/api/compare` (Caddy routes `/api/compare/*` to the runner on
loopback port 8840).

| Method and path | What it is for |
|---|---|
| `GET /health` | `{"ok":true,"live":false}`: the process is up, and whether a run could start. For the health timer and Mani; no CORS header |
| `GET /status` | what the page may know before it offers a live run (below) |
| `POST /stream` | run one question, streamed as Server-Sent Events |
| `POST /run` | run one question, the whole result as one JSON object when both sides are done |
| `OPTIONS` on status, stream, run | the CORS preflight: 204 for the site's origin, 403 for any other |

Only `https://edgewise-relate.web.app` is answered (plus any page set in `RUNNER_ORIGINS`). A POST from any
other origin, or with no `Origin` header, is refused with 403 before anything runs. The responses expose
`Retry-After` and `X-Compare-Run` (the run id) to the page.

## 2. Status

`GET /status` with the page's `Origin`:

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
- `why` is there only when `live` is false: a sentence such as "Claude Code is not signed in on the server."
  or "The demo store is being prepared.".
- `resting_for` is seconds until the usage guard lets runs through again (0 when it does not hold them).
- Nothing in it is about other visitors.

## 3. Request

```js
const res = await fetch(BASE + "/stream", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ question }),
  signal: controller.signal,        // abort when the visitor leaves: the server stops both sides
});
```

- The body is `{"question": "..."}` and nothing else, as `application/json`, at most 2 KB.
- The question is 3 to 300 characters of plain text after its whitespace is collapsed.
- **Use `fetch` and read `res.body` as a stream.** `EventSource` cannot POST, so it cannot be used here.
- Check `res.ok` first. A refused request is a JSON error with a status code, never a stream.

## 4. The stream

Frames are standard SSE: `id: <n>`, `event: <name>`, `data: <one line of JSON>`, then a blank line. A
comment line `: still here` comes every 10 seconds when nothing else does; skip it.

| Event | Data | When |
|---|---|---|
| `accepted` | `{run_id, format, question, model, timeout_seconds, sides: {open: {link}, scoped: {link}}}` | first, at once. `question` is the cleaned text that was asked |
| `side_start` | `{side, startup_ms, model}` | a side's session is up and its MCP server connected |
| `step` | `{side, index, step}` | one finished step of one side, in the page's step shape |
| `side_done` | `{side, data}` | one side is finished: its steps, totals and answer |
| `result` | the whole `edgewise-compare/1` object (section 5) | last, when both sides are done |
| `error` | `{code, message, status, fallback: "example", retry_after?}` | last, instead of `result` |

The two sides run at the same time, so their `side_start`, `step` and `side_done` events interleave. Each
side's `index` counts from 0.

Step shapes, as in the example run:

```json
{"kind": "model", "turn": 1, "tokens_in": 9120, "tokens_out": 212, "calls": ["search"], "ms": 3410}
{"kind": "tool", "name": "search", "pre": false, "input": "...", "result": "...", "items": 7,
 "private": ["<node id>"], "ms": 640}
```

- A model step may carry `"estimated": true` when Claude Code did not report its final output count.
- A tool step may carry `"error": true`.
- `private` lists the node ids of the private items that call handed over (Leadership items).

## 5. The finished run

The `result` event, and the body of `POST /run`:

```json
{
  "format": "edgewise-compare/1",
  "label": "Live run",
  "live": true,
  "run_id": "...",
  "started_at": "2026-12-10T18:04:11+00:00",
  "question": "...",
  "model": "claude-sonnet-5-5",
  "sides": {
    "open":   {"model": "...", "link": "...", "steps": [], "totals": {}, "answer": "...", "source": "live", "startup_ms": 2310},
    "scoped": {"model": "...", "link": "...", "steps": [], "totals": {}, "answer": "...", "source": "live", "startup_ms": 1980}
  }
}
```

`totals`: `tokens_in`, `tokens_out`, `tool_calls`, `ms`, `private` (a count), `private_ids`, and, when
Claude Code reported its own usage, `reported: {tokens_in, tokens_out}`.

## 6. Status codes

Every refusal is JSON: `{"error": {"code", "message"}, "fallback": "example", "retry_after"?}`, with a
`Retry-After` header when there is a wait.

| Status | Code | Meaning | Retry after |
|---:|---|---|---|
| 400 | `bad_json` | the body is not a JSON object | |
| 403 | `origin_refused` | not the site's page | |
| 409 | `visitor_busy` | this visitor's last question is still running | 5 s |
| 413 | `too_large` | the body is over 2 KB | |
| 415 | `json_required` | not `application/json` | |
| 422 | `bad_field`, `bad_question` | a field other than `question`, or a question that is not 3 to 300 characters of plain text | |
| 429 | `visitor_daily_cap` | this visitor has asked 5 live questions today | until midnight UTC |
| 503 | `busy` | another live question is running (one at a time) | 20 s |
| 503 | `daily_cap` | the day's 60 live questions are used | until midnight UTC |
| 503 | `usage_guard` | the plan's usage window is 85% full | until the window resets |
| 503 | `not_live` | not signed in, the store copies not made yet, or Claude Code or Relate missing | 300 s |

A run that was admitted and then fails ends the stream with an `error` event (the HTTP status was already
200), or, for `POST /run`, answers with that status:

| Status | Code | Meaning |
|---:|---|---|
| 503 | `not_signed_in` | Claude Code on the server is not signed in (the token expired or was revoked) |
| 503 | `tools_down` | a side's MCP server did not start |
| 503 | `usage_limit` | the plan's usage limit was reached during the run |
| 504 | `timeout` | the run passed its hard limit (90 s); both sides were stopped |
| 502 | `step_cap` | Claude took more than 12 turns |
| 502 | `run_failed` | Claude Code stopped without a result |

**The fallback, in one rule**: anything other than a `result` event (a non-2xx, an `error` event, a
network failure, a stream that ends without `result`, `status.open` false) means the page plays the
example run. Every error carries `fallback: "example"` to say so.

## 7. Things the page should know

- **Take `side_done` as final.** A side's last step can grow between its `step` event and `side_done`: its
  time runs on until Claude Code's result arrives. `side_done` and `result` have the final numbers.
- **No `pre: true` steps in a live run.** Claude makes every call itself during its turns. If the page
  labels pre steps "attached before Claude starts", that label never shows in a live run.
- **`private` counts distinct items.** `totals.private` is the number of different private items a side
  saw. The bench counts per read, so its numbers for the same run can be higher.
- **One question at a time, five per visitor a day, sixty in all a day.** A second visitor gets `busy`
  for the minute or so a run takes; the page can say so and play the example run.
- **The sides are isolated.** Each is a new process with a new empty home, config folder and working
  folder; no saved session, no settings, no CLAUDE.md, no memory. Only the sign-in token is passed in, and
  the API key never is.

## 8. Settings worth knowing

Defaults in `src/edgewise/runner/config.py`; on the VM, `./ops.sh runner set NAME=VALUE` changes one,
checks it, and restarts the runner (`./ops.sh runner unset NAME` goes back).

| Setting | Default | |
|---|---|---|
| `EDGEWISE_RUNNER_MODEL` | `claude-sonnet-5-5` | the model both sides use |
| `EDGEWISE_RUNNER_TIMEOUT_SECONDS` | 90 | the hard limit for one question |
| `EDGEWISE_RUNNER_MAX_TURNS` | 12 | per side |
| `EDGEWISE_RUNNER_PER_VISITOR_PER_DAY` | 5 | questions per visitor a day |
| `EDGEWISE_RUNNER_DAILY_RUNS` | 60 | questions in all a day |
| `EDGEWISE_RUNNER_USAGE_STOP` | 0.85 | stop taking runs at this share of a usage window |
| `EDGEWISE_RUNNER_PROMPT_MODE` | `replace` | `append` keeps Claude Code's own system prompt and adds ours. If the plan refuses headless runs with a replaced system prompt, `./ops.sh runner set EDGEWISE_RUNNER_PROMPT_MODE=append` |
| `EDGEWISE_RUNNER_EFFORT` | unset | `low` to `max`, if a run needs it |
| `EDGEWISE_RUNNER_ALLOWED_ORIGINS` | empty | page addresses besides the site's |

`./ops.sh runner once "question"` runs one real question from the VM and prints the steps as they come.
It counts against the plan like any run; the day's caps do not apply to it.

## 9. MANI: the VM day

From `deploy/gcp/` on the laptop. The README's runbook (section 4) has every step in full.

1. `./create.sh --dry-run`: read the plan. Nothing is created.
2. **MANI**: `gcloud auth login` (a browser sign-in).
3. **MANI**: `./create.sh`. Pick the billing account when it asks. It ends by printing the IP address.
4. **MANI**: at the DNS for `manideep.info`, an `A` record `edgewise` to that IP, TTL 300 (DNS only if it is
   behind Cloudflare). Wait until `dig +short A edgewise.manideep.info` prints the IP.
5. `./provision.sh`: Python, Caddy, Node, Claude Code 2.1.340, Relate v1.5.0, the services. Starts nothing.
6. `./update.sh --store demo=$HOME/Downloads/Edgewise/data/demo-v2.rl`: the code and the demo store. The
   runner makes its store copies in about a minute.
7. **MANI**: `claude setup-token` on the laptop. It signs in to your Claude account in the browser and prints
   a long-lived token once.
8. **MANI**: `./ops.sh claude-token`, and paste that token at the hidden prompt. It goes straight to Secret
   Manager; the runner restarts and fetches it.
9. `./ops.sh runner check`: every line "ok"; the token shows as "present (not shown)".
10. **MANI**: `./ops.sh runner once "a question of your own"`: one real run, both sides.
11. `curl -s -H 'Origin: https://edgewise-relate.web.app' https://edgewise.manideep.info/api/compare/status`
    says `"live":true`. Then open the site's Compare view and ask.

**Cost**: about $1.83 a day with the VM on ($1.61 the VM, $0.10 the disk, $0.12 the IP). The $10 cap
(Dec 4) is about five and a half days. At the cap, or after judging: `./ops.sh stop`. Stop, never
delete: stopped costs $6.65 a month and `./ops.sh start` brings it back.

**To decide (Mani)**:

- The budget alerts are still at $30 a month (`BUDGET_USD`, Dec 3). With the VM on all month ($56) they fire
  at about day 8, 13 and 16. The scripts never change it by themselves.
- Idle stop is off, as asked. `./ops.sh idle-stop 30` would stop the VM after 30 idle minutes; the next
  visitor then sees the example run until someone starts it.

**Usage**: the runner stops taking runs when the plan's usage window is 85% full, and starts again when
the window resets. Each question is two sessions of up to 12 turns.

## 10. Checks

- `tests/test_runner_*.py`: 222 passed (stand-in `claude` that plays the dev-set recordings; no live run).
- `deploy/gcp/tests/run-tests.sh`: 257 passed with `EDGEWISE_PYTHON` set (244 without).
- `deploy/gcp/tests/test-release.sh`: 52 passed. The release swap and rollback, and the runner started
  from its own unit line on the released, read-only tree: not live with no token (503 `not_live`, 403 for
  another site), then live with a stand-in token, claude and relate (read-only store copies, 0 private items
  in the crew region, `check` all ok, the token in no log). 148 MB resident, live and idle.
- `deploy/gcp/tests/test-fetch-secret.sh`: 13 passed.
- Six deliberate breakages of the deploy scripts, each caught by the tests.
- `ruff check`, `ruff format --check` and `mypy` (strict) on `src`: clean.

## 11. Open, not yet known

- **Claude Code 2.1.340 on npm.** The installer takes `@anthropic-ai/claude-code@2.1.340` and checks its
  `--version`. If that version is not on npm, set `CLAUDE_CODE_METHOD=native` in `local.env` and run
  `./provision.sh` again.
- **The scoped server on a read-only model cache.** The embedding model folder is read-only to the runner.
  If the scoped side's server fails to start on it, the run ends with `tools_down` and the logs say so.
- **Memory per run** is an estimate (about 1.5 GB for both sides); `./ops.sh status` during the first live
  run shows the real figure.
- **Not run here**: `shellcheck` on the new VM scripts, and `caddy validate` on the rendered Caddyfile.
- **The token is Mani's step.** Until it is in, the runner answers `not_live` and the page plays the example
  run.
