# The race server: endpoints and events

The live side-by-side race on the website runs the same question on two sides at once, from the same
instant, and streams both to the page as server-sent events.

- **Folder side** (`side: "folder"`): Claude with three folder tools (`list_files`, `grep`, `read_file`)
  over the notes folder, read from disk on every call, nothing preloaded. A manual tool loop: request,
  tool calls, results, request, until it answers or hits a limit.
- **Edgewise side** (`side: "edgewise"`): the brief is built first (its own segment of the clock), then
  one request with no tools.

Both sides use the same model, effort, system prompt, output limit, cache setting and budget. The mode
that counts is `fair`: both sides see the same files.

```mermaid
sequenceDiagram
  participant P as Page
  participant S as Race server
  participant F as Folder side
  participant E as Edgewise side
  P->>S: POST /run {question}
  S-->>P: start (t = 0)
  par same instant
    S->>F: request 1
  and
    S->>E: build brief
  end
  E-->>P: brief (ms, chars, items)
  F-->>P: turn, thinking, text, tool_call
  F-->>P: tool_result (sizes), usage, cost
  E-->>P: turn, text, usage, cost
  E-->>P: done
  F-->>P: done
  S-->>P: race_done (ratios, receipt)
```

## Endpoints

Mounted as `Mount("/api/race", create_race_app(service))`, the paths are:

| Method and path | What it does |
|---|---|
| `POST /api/race/run` | Starts a race and streams it (`text/event-stream`). Body is JSON with `Content-Type: application/json`: `{"question": "...", "mode": "fair", "dataset": "default"}`. `mode` and `dataset` are optional. The response header `X-Race-Id` holds the race id. |
| `GET /api/race/status` | What the page may know: whether a live race can start now, the dollars left today. Poll it to decide between live and replay. |
| `GET /api/race/receipt/{race_id}` | The record of a finished race (a JSON download): every event, the API's raw usage objects, the model, the price table. |

`POST` only, with `Content-Type: application/json`: a page on another site cannot start a race (the
browser would need a preflight the server never answers). `EventSource` cannot POST, so read the stream
with `fetch`:

```js
const res = await fetch('/api/race/run', {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({question}),
  signal: controller.signal,           // controller.abort() leaves the race: the server cancels it
});
if (!res.ok) { const {error, retry_after, fallback} = await res.json(); /* show the replay */ }
const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
let buffer = '';
for (;;) {
  const {value, done} = await reader.read();
  if (done) break;
  buffer += value;
  let end;
  while ((end = buffer.indexOf('\n\n')) >= 0) {
    const block = buffer.slice(0, end); buffer = buffer.slice(end + 2);
    const name = /^event: (.*)$/m.exec(block)?.[1];
    const data = /^data: (.*)$/m.exec(block)?.[1];
    if (name && data) handle(name, JSON.parse(data));   // a block with no event line is a keepalive comment
  }
}
```

## The envelope

On the wire an event is three lines and a blank line:

```
id: 14
event: text
data: {"race":"Zk3...","side":"folder","seq":14,"t":2.318,"turn":1,"delta":"The ","chars":4}
```

Every event's JSON starts with the same four fields:

| Field | Meaning |
|---|---|
| `race` | The race id. |
| `side` | `"folder"`, `"edgewise"`, or `null` for an event about the race itself. |
| `seq` | A counter over the whole race, from 1, in the order events were made. |
| `t` | Seconds since the race started, on the server's monotonic clock, to the millisecond. One zero for both sides. It is stamped where the event happens, so a slow connection cannot skew a clock. Show this, not the browser's clock. |

(`id:` on the wire repeats `seq`.) A line starting with `:` is a keepalive comment every 15 seconds of
silence; ignore it.

The order within a side is always: `turn`, then `thinking`/`text`/`tool_call`/`usage`/`cost` as they
happen, then `tool_result`s, then the next `turn` or `done`. The two sides interleave freely. The stream
always ends with `race_done`, unless the visitor left.

## Events

### `start`

First event. What is about to run, and the limits and prices it runs under.

| Field | Meaning |
|---|---|
| `question` | The question, as accepted (trimmed). |
| `mode` | `"fair"`: both sides see the same files. |
| `model` | The model id, for example `claude-sonnet-5-5`. |
| `effort` | The effort setting, the same on both sides. |
| `cache` | Whether prompt caching is on, for both sides or neither. |
| `budget` | The hard limits per side: `max_turns`, `max_tokens`, `max_dollars`, `max_seconds`, `max_output_tokens`. |
| `prices` | The pinned price table: `model`, `version` (its date) and `per_million_tokens_usd` (`input`, `output`, `cache_write`, `cache_read`). Show it next to the meters. |
| `sides` | A label for each side id. |

### `turn`

A request to the model leaves. `turn` counts from 1 for each side. The Edgewise side has one.

| Field | Meaning |
|---|---|
| `turn` | The request's number. |

### `thinking`

The model's hidden reasoning started or stopped. Its text is never sent (and never shown by this API),
but its tokens are billed, so this is the honest sign of a model that is working but not yet writing.

| Field | Meaning |
|---|---|
| `turn` | The request it belongs to. |
| `phase` | `"start"` or `"stop"`. |

### `brief`

Edgewise side only. The brief was built. The time from the race's start to this event is the brief's own
segment of the clock.

| Field | Meaning |
|---|---|
| `ms` | How long building it took, in milliseconds. |
| `chars` | Its length in characters. |
| `items` | How many items it names. |
| `text` | The brief itself, which is what the model is handed with the question. |

### `tool_call`

Folder side only. The model asked for a tool.

| Field | Meaning |
|---|---|
| `turn` | The request it came from. |
| `call_id` | Pairs this with its `tool_result`. |
| `tool` | `list_files`, `grep` or `read_file`. |
| `input` | The arguments (long values are cut at 400 characters). |

### `tool_result`

Folder side only. A tool finished. Only sizes are sent: what the model read stays on the server. Calls
in the same turn run at once, so their results may arrive in any order.

| Field | Meaning |
|---|---|
| `turn` | The request it came from. |
| `call_id` | The matching `tool_call`. |
| `tool` | The tool's name. |
| `ok` | False when the call was refused (a bad argument, a missing file, a timeout); the model is told and goes on. |
| `bytes` | Size of the text handed back to the model, in UTF-8 bytes. |
| `chars` | The same in characters. |
| `items` | How many files the result names or shows. |
| `ms` | How long the call took, in milliseconds. |

### `text`

A piece of the model's reply. On the folder side it includes narration before tool calls; the answer is
the `answer` of `done`.

| Field | Meaning |
|---|---|
| `turn` | The request it belongs to. |
| `delta` | The new text. |
| `chars` | Length of this request's reply so far. The API reports output tokens only at the end of a request, so between `usage` events a live meter can only interpolate from this. |

### `usage`

Token counts from the API. Each request sends two or more: one when it starts (the input is known, the
output is 0) and updates as the API reports more. The last one of a request has `final: true`.

| Field | Meaning |
|---|---|
| `turn` | The request. |
| `final` | True once the request's output is counted. |
| `usage` | This request: `input` (uncached), `cache_write`, `cache_read`, `output`, `input_total`, `total`. |
| `total` | This side so far, this request included, in the same fields. |
| `raw` | The API's usage object, as received. |

### `cost`

Dollars, sent with every `usage` event. It is `usage` times the pinned price table and nothing else: no
estimate enters it.

| Field | Meaning |
|---|---|
| `turn` | The request. |
| `final` | The same flag as the matching `usage`. |
| `turn_usd` | This request's cost. |
| `total_usd` | This side's cost so far. Show this on the meter. |

### `done`

A side is finished, for any reason. `status` says why.

| Field | Meaning |
|---|---|
| `status` | One of the statuses below. |
| `reason` | A sentence, when there is something to say (which limit was reached, for example). |
| `stop_reason` | The model's own stop reason, or null. |
| `elapsed` | Seconds from the race's start to this side's end. For the Edgewise side this includes the brief. |
| `turns` | Requests made. |
| `tool_calls` | Tool calls made (folder side). |
| `usage` | The side's total tokens, in the fields of `usage.total`. |
| `cost_usd` | The side's total cost. |
| `model` | The model id. |
| `answer` | The model's last reply (empty if it never wrote one). |

Statuses:

| Status | Meaning |
|---|---|
| `answered` | The model finished its answer. |
| `max_turns` | The turn limit was reached before an answer. |
| `budget_tokens` | The token limit would have been crossed. |
| `budget_dollars` | The dollar limit would have been crossed. |
| `budget_seconds` | The time limit was reached. |
| `max_output` | The reply was cut at the output limit. |
| `refused` | The model declined to answer (a safety stop). Nothing is retried on another model. |
| `error` | A failure on the way; see the side's `error` event. |
| `cancelled` | The visitor left. Only in the receipt, never sent. |

### `error`

Something failed. With a `side`, only that side ended (a `done` with status `error` follows) and the
other goes on. With `side: null`, the race itself failed.

| Field | Meaning |
|---|---|
| `code` | A stable code: `upstream_auth`, `upstream_rate_limit`, `upstream_overloaded`, `upstream_timeout`, `upstream_unreachable`, `upstream_bad_request`, `upstream_error`, `unexpected_stop`, `internal_error`. |
| `message` | A sentence for the visitor. It never repeats the model service's own text. |
| `retryable` | Whether trying again later may work. |
| `fatal` | True: the side (or race) ended. |

### `race_done`

Last event: both sides are finished.

| Field | Meaning |
|---|---|
| `elapsed` | Seconds, start to the last side's end. |
| `statuses` | Each side's `done` status. |
| `cost_usd` | Each side's total cost. |
| `tokens` | Each side's total tokens. |
| `seconds` | Each side's `elapsed`. |
| `ratios` | `time`, `cost` and `tokens` as folder divided by Edgewise, only when both sides answered; otherwise null. A ratio of 45 means the folder side took 45 times as much. |
| `receipt` | Where to download the record, relative to the race app's mount: `receipt/<race id>`. |

## Time, cost and caching

- **Clock.** Both requests leave in the same event-loop tick. The Edgewise side's `elapsed` includes the
  brief. Every `t` is server time.
- **Cost.** Only the API's `usage` times the price table in `start.prices`. The folder side's later
  requests re-read their history; with caching on, most of that is billed as `cache_read`. Caching is on
  for both sides or off for both (`start.cache`).
- **No fallbacks.** If the model declines, the side ends with `refused`. The request is not re-run on a
  different model, because that would make the comparison unequal.
- **Hidden reasoning.** The model may reason before it writes. Those tokens are billed as output and
  counted in `usage`, but are not streamed: `thinking` marks the time.

## When a race is refused

A race that cannot start answers with JSON instead of a stream, always with `fallback: "replay"`: show a
recorded race.

```json
{"error": {"code": "per_address_limit", "message": "..."}, "retry_after": 41230, "fallback": "replay"}
```

| HTTP | `code` | Meaning |
|---|---|---|
| 415 | `json_required` | The body was not sent as `application/json`. |
| 413 | `too_large` | The body is over 16 KB. |
| 400 | `bad_json` | Not a JSON object. |
| 422 | `bad_question`, `bad_mode` | The question is not 3 to 2,000 characters of text, or the mode is not served. |
| 404 | `no_such_data` | The dataset is not one the server has. |
| 404 | `no_receipt` | (From `GET /receipt/{id}`.) There is no record of that race. |
| 429 | `per_address_limit` | This address has run its live races for the UTC day (default 3). A judge passcode in the `X-Race-Passcode` header lifts this limit and only this one. |
| 503 | `busy` | Two races are already running. |
| 503 | `daily_cap` | The day's dollar budget is spent, counting what running races may still spend. Resets at 00:00 UTC. |
| 503 | `no_model_access` | The server has no API key. |
| 403 | `refused` | A bot check the server was given refused the request. |

`retry_after` (seconds, also the `Retry-After` header) is when asking again can work.

## Limits and settings

Each side runs under hard limits, checked before every request. The request's `max_tokens` is capped so
that even a reply that runs to the cap cannot take the side past its dollar or token limit, and the next
request's input is estimated on the high side, so a side may stop a little early but never late. Settings
are read from the environment (`RaceConfig.from_env`):

| Variable | Default | Meaning |
|---|---|---|
| `EDGEWISE_RACE_MODEL` | `claude-sonnet-5-5` | The model for both sides. It must have a price in the pinned table. |
| `EDGEWISE_RACE_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max`. |
| `EDGEWISE_RACE_MAX_OUTPUT_TOKENS` | 16000 | Output limit of one request. |
| `EDGEWISE_RACE_CACHE` | on | Prompt caching, for both sides. |
| `EDGEWISE_RACE_EAGER_INPUT_STREAMING` | on | Stream tool inputs as they are generated (folder side). |
| `EDGEWISE_RACE_MAX_TURNS` | 25 | Requests per side. |
| `EDGEWISE_RACE_MAX_TOKENS_SIDE` | 1500000 | Every token a side sends or receives. |
| `EDGEWISE_RACE_MAX_USD_SIDE` | 0.60 | Dollars per side. |
| `EDGEWISE_RACE_MAX_SECONDS` | 180 | Seconds per side. |
| `EDGEWISE_RACE_DAILY_USD` | 10 | The global cap on one UTC day. Each admitted race reserves what both sides may spend at most; when it ends, the reserve is replaced by its real cost. |
| `EDGEWISE_RACE_PER_IP_PER_DAY` | 3 | Live races per address per UTC day. |
| `EDGEWISE_RACE_MAX_CONCURRENT` | 2 | Races running at once. |
| `EDGEWISE_RACE_PASSCODE` | none | Lifts the per-address limit, never the dollar cap. |
| `EDGEWISE_RACE_TRUST_FORWARDED` | off | Behind one trusted proxy, count visitors by the last `X-Forwarded-For` entry. |
| `EDGEWISE_RACE_LEDGER` | none | A file that keeps the day's spend and counts across restarts. Without it they live in memory. A damaged file closes the day rather than reopening it. |
| `EDGEWISE_RACE_RECORDS` | none | A folder that keeps every receipt. Without it the last 50 are kept in memory. |

The API key is `ANTHROPIC_API_KEY`, read from the environment by the SDK; nothing in this package logs
it, the question or an answer. Do not run the server with `ANTHROPIC_LOG=debug`: the SDK's own debug log
prints request bodies.

## When the visitor leaves

Closing the stream (or `controller.abort()`) cancels both sides at once. The race still settles: the day's
ledger is charged what the race may have cost (for a request cut off mid-way, the input the stream had
reported plus the output the elapsed time could have produced, capped at the request's limit; this is a
safety figure for the cap and is never shown as a cost), the slot is freed, and the receipt is stored with
`cancelled: true`. A race whose stream nobody starts reading within 15 seconds is cancelled the same way.
