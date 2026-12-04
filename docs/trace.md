# The question trace

Edgewise emits one trace per tool call: the data behind a picture of how a question travelled through
the region. This page is the contract (spec section 12.3), the redaction rules, and the exact places the
engine calls the recorder. It describes data only; the visual is designed separately and builds on this.

The code is `src/edgewise/trace.py`; the tests are `tests/test_trace.py`, and three of them read this page
(the schema below equals the one in the code, every hook named here exists and every hook that exists is
named here, and the example is a valid trace).

```mermaid
flowchart LR
    W["walker call<br/>(find, walk, path, brief, answer, why)"] --> B["Tracer.begin<br/>recorder, or OFF"]
    B --> H["hooks in the engine<br/>append raw events"]
    H --> F["rec.finish(shown)"]
    F --> R{"redact<br/>members only, no free text,<br/>filter then cap"}
    R -- "dropped ids: count" --> A["receipt: REGION_GUARD alarm"]
    R --> T["Trace (frozen)"]
    T --> L["TraceLog<br/>last 64 per session"]
    L --> O["owner: GET /api/sessions/&lt;id&gt;/trace, /api/events"]
    L --> K["link view: own grant's sessions,<br/>times to the millisecond"]
```

## What a trace holds

One JSON object. Fields a call did not use are absent, not empty: with no lifecycle facts and no hierarchy,
the lifecycle fields (`life_digest`, `redirects`, `skipped_outdated`, `lens_masked`, `shortcuts`) and
`levels` are not there.

| Field | Meaning | Present when |
|---|---|---|
| `v` | schema version, `1` | always |
| `session`, `call` | the question's id and the call's 1-based number in it | always |
| `tool` | `brief`, `find`, `walk`, `path`, `why`, `answer`, `remember` or `propose` | always |
| `agent`, `region` | the grant's agent name and region id | always |
| `tile_set` | digest of the tile set that served the call, cut to 12 hex characters | the call read tiles |
| `life_digest` | digest of the region's lifecycle view, cut to 12 hex characters | a lifecycle hook ran |
| `ms` | milliseconds: `total`, and one entry for each stage `plan`, `parents`, `search`, `engine`, `fields`, `render` (0.0 for a stage not entered) | always |
| `levels` | each hierarchy level visited: `depth`, the parents `scored` as `[id, score]` (best first, at most `trace.parents_per_level`) and the ones `chosen`. Parent ids are `P:<n>`, region-local, or a natural group's own member id | a hierarchy ran |
| `anchors` | the items the question named, with `via`: `key`, `title`, `alias`, `search`, `pin` or `redirect` | the call had anchors |
| `redirects` | outdated items followed, `from` and `to`; `to` is `null` when there is no successor in view | a lifecycle hook ran |
| `skipped_outdated` | how many outdated members the call left out; `null` when the owner has switched the brief's skipped line off | a lifecycle hook ran |
| `lens_masked` | how many members the agent's lens left out | a lifecycle hook ran |
| `shortcuts` | shortcuts used: `name`, `from`, `to`, and the `via` middle ids they stand for | a lifecycle hook ran |
| `tiles` | tiles read: region-local `tile` number, `opened`, `bytes` | the call read tiles |
| `csr` | link `rows` read and their `bytes` (under decision C2 these are link tiles' rows) | the call read link rows |
| `memory_votes` | how many results path memory reordered | memory was on |
| `shown` | the item ids the call returned, in the order it returned them | always |

Caps: 8 parents per level (`trace.parents_per_level`, 1 to 32), 8 levels, 32 anchors, 32 redirects, 32
shortcuts with at most 4 middle ids, 64 tiles, 64 shown ids. Caps cut the list, never the count fields.

### Example

```json
{
  "v": 1,
  "session": "7f3a2c",
  "call": 3,
  "tool": "brief",
  "agent": "claude",
  "region": "claude@7a1b4d3bd36e",
  "tile_set": "9c1e5a07b3d2",
  "life_digest": "41d8e0f6a2bc",
  "ms": {"total": 18.2, "plan": 1.1, "parents": 0.9, "search": 0.0, "engine": 2.0, "fields": 0.0, "render": 0.3},
  "levels": [{"depth": 0, "scored": [["P:12", 0.031], ["P:4", 0.029]], "chosen": ["P:12"]}],
  "anchors": [{"id": "Doc:runbooks/export.md", "via": "redirect"}],
  "redirects": [
    {"from": "Doc:runbooks/export-v1.md", "to": "Doc:runbooks/export.md"},
    {"from": "Doc:specs/auth-v1.md", "to": null}
  ],
  "skipped_outdated": 3,
  "lens_masked": 0,
  "shortcuts": [{"name": "person-tickets", "from": "Person:ana", "to": "Ticket:QRY-12", "via": ["Project:QRY"]}],
  "tiles": [{"tile": 17, "opened": true, "bytes": 81920}],
  "csr": {"rows": 41, "bytes": 5248},
  "memory_votes": 2,
  "shown": ["Ticket:QRY-12", "Doc:runbooks/export.md"]
}
```

### Canonical JSON

`Trace.to_json()` writes keys in the order above, no spaces, ASCII only, no `NaN`. The same events give the
same bytes; with a fixed clock that includes `ms`. Scored parents are ordered by score, best first, ties by
id, so the engine's discovery order never shows. Anchors, redirects, shown ids and tiles keep the order the
engine produced them in (it is the order a visual would animate), first occurrence wins on a repeat.

## JSON Schema

Draft 2020-12. `trace.TRACE_SCHEMA` is this object.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://edgewise.dev/schemas/trace-v1.json",
  "title": "Edgewise question trace",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "v",
    "session",
    "call",
    "tool",
    "agent",
    "region",
    "ms"
  ],
  "properties": {
    "v": {
      "const": 1
    },
    "session": {
      "type": "string",
      "pattern": "^[0-9A-Za-z_-]{1,64}$"
    },
    "call": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000000
    },
    "tool": {
      "enum": [
        "brief",
        "find",
        "walk",
        "path",
        "why",
        "answer",
        "remember",
        "propose"
      ]
    },
    "agent": {
      "type": "string",
      "pattern": "^[\\w.@+:-]{1,64}$"
    },
    "region": {
      "type": "string",
      "pattern": "^[\\w.@+:-]{1,96}$"
    },
    "tile_set": {
      "type": "string",
      "pattern": "^[0-9a-f]{8,12}$"
    },
    "life_digest": {
      "type": "string",
      "pattern": "^[0-9a-f]{8,12}$"
    },
    "ms": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "total",
        "plan",
        "parents",
        "search",
        "engine",
        "fields",
        "render"
      ],
      "properties": {
        "total": {
          "type": "number",
          "minimum": 0
        },
        "plan": {
          "type": "number",
          "minimum": 0
        },
        "parents": {
          "type": "number",
          "minimum": 0
        },
        "search": {
          "type": "number",
          "minimum": 0
        },
        "engine": {
          "type": "number",
          "minimum": 0
        },
        "fields": {
          "type": "number",
          "minimum": 0
        },
        "render": {
          "type": "number",
          "minimum": 0
        }
      }
    },
    "levels": {
      "type": "array",
      "maxItems": 8,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "depth",
          "scored",
          "chosen"
        ],
        "properties": {
          "depth": {
            "type": "integer",
            "minimum": 0,
            "maximum": 7
          },
          "scored": {
            "type": "array",
            "maxItems": 32,
            "items": {
              "type": "array",
              "prefixItems": [
                {
                  "type": "string",
                  "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
                  "maxLength": 512
                },
                {
                  "type": "number"
                }
              ],
              "items": false,
              "minItems": 2,
              "maxItems": 2
            }
          },
          "chosen": {
            "type": "array",
            "maxItems": 32,
            "items": {
              "type": "string",
              "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
              "maxLength": 512
            }
          }
        }
      }
    },
    "anchors": {
      "type": "array",
      "maxItems": 32,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "id",
          "via"
        ],
        "properties": {
          "id": {
            "type": "string",
            "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
            "maxLength": 512
          },
          "via": {
            "enum": [
              "key",
              "title",
              "alias",
              "search",
              "pin",
              "redirect"
            ]
          }
        }
      }
    },
    "redirects": {
      "type": "array",
      "maxItems": 32,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "from",
          "to"
        ],
        "properties": {
          "from": {
            "type": "string",
            "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
            "maxLength": 512
          },
          "to": {
            "anyOf": [
              {
                "type": "string",
                "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
                "maxLength": 512
              },
              {
                "type": "null"
              }
            ]
          }
        }
      }
    },
    "skipped_outdated": {
      "anyOf": [
        {
          "type": "integer",
          "minimum": 0,
          "maximum": 1099511627776
        },
        {
          "type": "null"
        }
      ]
    },
    "lens_masked": {
      "type": "integer",
      "minimum": 0,
      "maximum": 1099511627776
    },
    "shortcuts": {
      "type": "array",
      "maxItems": 32,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "name",
          "from",
          "to",
          "via"
        ],
        "properties": {
          "name": {
            "type": "string",
            "pattern": "^[a-z0-9][a-z0-9_-]{0,47}$"
          },
          "from": {
            "type": "string",
            "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
            "maxLength": 512
          },
          "to": {
            "type": "string",
            "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
            "maxLength": 512
          },
          "via": {
            "type": "array",
            "maxItems": 4,
            "items": {
              "type": "string",
              "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
              "maxLength": 512
            }
          }
        }
      }
    },
    "tiles": {
      "type": "array",
      "maxItems": 64,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "tile",
          "opened",
          "bytes"
        ],
        "properties": {
          "tile": {
            "type": "integer",
            "minimum": 0,
            "maximum": 2147483647
          },
          "opened": {
            "type": "boolean"
          },
          "bytes": {
            "type": "integer",
            "minimum": 0,
            "maximum": 1099511627776
          }
        }
      }
    },
    "csr": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "rows",
        "bytes"
      ],
      "properties": {
        "rows": {
          "type": "integer",
          "minimum": 0,
          "maximum": 1099511627776
        },
        "bytes": {
          "type": "integer",
          "minimum": 0,
          "maximum": 1099511627776
        }
      }
    },
    "memory_votes": {
      "type": "integer",
      "minimum": 0,
      "maximum": 1099511627776
    },
    "shown": {
      "type": "array",
      "maxItems": 64,
      "items": {
        "type": "string",
        "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}:\\S.*$",
        "maxLength": 512
      }
    }
  }
}
```

## Redaction: a trace is a leak surface

A trace is shown to people: the owner, and the holder of a link for that link's own sessions. It must not
tell them anything they could not already read in the brief. Everything below is in `trace.redact`, the one
pass between the engine's events and anything that leaves the process. The recorder's hooks only append raw
events; raw events have no serializer; `Recorder.finish` is the only way out, and it runs `redact`.

1. **Every id is a member of the asker's region.** Each id is checked against the walker's member set (the
   same test as `Edgewise._member`, the second of the two region checks) and against the labels the scope
   shows. A failure drops the id. Nothing marks the gap: not a count, not a placeholder.
2. **A redirect into a hidden item is `to: null`**, byte for byte what the engine says when there is no
   successor, as the brief's "is outdated" line does. A redirect whose own `from` is hidden is dropped.
3. **Filter first, then cap.** Hidden ids cannot push a visible one out of a capped list or move it. A trace
   from a world with hidden items equals, byte for byte, the trace of the same call in a world where they
   never existed (a property test sprinkles hidden ids into every list and compares).
4. **A level, shortcut or list made only of hidden ids does not exist.** A level whose parents were all
   dropped is removed; a shortcut with any hidden end or middle is removed whole; `anchors` and `tiles` that
   end up empty are absent; the lifecycle fields appear because the engine called `rec.life(...)` or because
   a visible event survived, never because a hidden one was offered. (The property test found the cost of
   getting this wrong: an `anchors: []` that only a hidden anchor could cause says a hidden anchor existed.)
5. **Counts are over members only.** `skipped_outdated` and `lens_masked` are clamped to the region's size
   and, when the call passes ids (`rec.skipped_members`, `rec.lens_masked_members`), only members among
   them count, so a count is right by construction. When `lifecycle.skipped_line` is off the agent is not
   told the number, so `skipped_outdated` is `null`. All other counts (`csr`, `memory_votes`, bytes) are
   clamped too. No other count is rounded or withheld: the spec asks for none.
6. **No free text.** Strings are ids, labels from the scope, digests (hex only, cut to 12), and words from
   fixed lists (`tool`, `via`, stage names). A shortcut `name` must be a plain `[a-z0-9_-]` name, and, when
   the region declares its shortcut names, one of them. There is no field for a question, a rule, an alias,
   a pin or a tag, and a value that does not fit its field is dropped and counted as malformed, never copied.
7. **Parents are region-local.** `P:<n>` is accepted only for `n` below the region's parent count; a region
   with no hierarchy accepts no `P:` id (fail closed). A natural group's id is accepted only as a member.
8. **Ids are written as the agent saw them** (`visible.escape_id`), so an invisible character or `|` in an id
   shows as an escape, never raw.
9. **Timing is the call's own.** A link's view gets stage times to the nearest millisecond
   (`trace.to_dict("link")`); the owner gets tenths. This only removes detail. The residual timing channel
   between agents on one machine is the one in spec 13.5; a trace adds no new one, because it reports only
   the asker's own call.
10. **The drop count goes to the receipt, not the trace.** `rec.finish(...)` returns `Finished(trace,
    dropped, malformed, failed)`. The walker adds `dropped` to the call's `REGION_GUARD` alarm (the
    receipt), exactly as it does for its own second check. The trace shows no sign anything was dropped, so
    it cannot be used as an oracle for hidden items.
11. **Failing safe.** Hooks only append and cannot raise. `finish` cannot raise: a failure there returns
    `failed=True` and no trace, never an exception into the call. A full recorder keeps at most 1,024 events
    of one kind.

Never in a tool result and never in `audit.jsonl` (the receipt already holds the shown ids): nothing in
`trace.py` imports the audit or the receipt code, and a trace is built only after the result is rendered.

## Hook points

The engine calls a recorder, `rec`. When tracing is off it holds `trace.OFF`, whose hooks do nothing, so a
hook site is written once and costs a method call when off. One rule for every site:

> Build nothing for a hook unless `rec.on`. Pass values the engine already holds. Never pass question text.

Hook methods (all on `trace.Recorder`; `LiveRecorder` records them):

| Hook | Arguments | Tells the trace |
|---|---|---|
| `rec.bind(session, call)` | session id, 1-based call number | which call this is |
| `rec.stage(name)` | one of `plan`, `parents`, `search`, `engine`, `fields`, `render` | ends the stage running, begins `name`; visits to one name add up |
| `rec.tile_set(digest)` | the tile set's digest | `tile_set` |
| `rec.life(digest)` | the region's life digest (or None) | lifecycle is in force; `life_digest` |
| `rec.level(depth, scored, chosen)` | depth from 0; `(id, score)` pairs; ids | one hierarchy level |
| `rec.anchor(node_id, via)` | member id; a `via` word | one anchor |
| `rec.redirect(src, dst)` | outdated member id; its successor or `None` | one redirect followed |
| `rec.skipped(outdated)` | count of outdated members left out | `skipped_outdated` (adds up) |
| `rec.skipped_members(outdated_ids)` | ids; only members count | the same, safe by construction |
| `rec.lens_masked(n)` | count | `lens_masked` (adds up) |
| `rec.lens_masked_members(ids)` | ids; only members count | the same, safe by construction |
| `rec.shortcut(name, src, dst, via)` | pattern name, two ends, middle ids | one shortcut used |
| `rec.tile(tile, nbytes, opened=True)` | region-local tile number, bytes read | one tile read |
| `rec.csr(rows, nbytes)` | link rows read, bytes (adds up) | `csr` |
| `rec.memory_votes(n)` | results path memory reordered (adds up) | `memory_votes` |
| `rec.finish(shown)` | the ids the call returned, in order | ends the call; redacts; returns `Finished` |

Prefer the `_members` forms when the engine has the ids (the walker's masked set), and the count forms when
it only has a count it already computed over members.

### Lane E: `src/edgewise/walker.py`

Setup, once per walker, in `Edgewise.__init__` after `self._briefer = None`:

```python
from . import trace

self.tracer = trace.Tracer.from_settings(settings, skipped_line=life_settings.skipped_line)
self._trace_view = trace.RegionView(
    members=self.members, size=len(self.members), labels=frozenset(self.scope.labels)
)
self._rec: trace.Recorder = trace.OFF
```

`RegionView` holds references, not copies, so it is free to build. Lane F or J adds what only they know with
`dataclasses.replace(self._trace_view, parent_count=..., tile_count=..., shortcut_names=...)` when the
hierarchy, tile set or shortcut set is built or swapped in. A region without a hierarchy leaves
`parent_count` as `None`, which refuses every `P:` id.

Per call, in `Edgewise._run(tool, args, session, client, work)`:

```python
self._authorize(tool, args)
self._guard_drops = 0
rec = self._rec = self.tracer.begin(
    tool, agent=self.gate.grant.agent, region=self.region.id, view=self._trace_view
)
s = None
try:
    s = self._resolve(session, client)
    result = work(s)
except EdgewiseError as e:          # a refused call leaves no trace
    self._rec = trace.OFF
    self._receipt(tool, s, None, str(e))
    raise
...
rec.bind(s.id, len(s.steps))        # after work(s), before the receipt
done = rec.finish(s.steps[-1].nodes)
self._guard_drops += done.dropped   # the receipt's REGION_GUARD alarm
self._rec = trace.OFF
self._receipt(tool, s, s.steps[-1], None)
```

`finish` runs after the result is rendered and before the receipt, so the drop count reaches the receipt's
alarm and the trace never touches `audit.jsonl`. `self.tracer.log` is the `TraceLog` lane G2 reads.

Inside the tools, with `rec = self._rec`:

| Where | Calls |
|---|---|
| `Edgewise._search(question, labels, k)` (used by `find` and by `_top_hit`) | `rec.stage("search")` before, back to the stage that was running after (`plan` in a brief, `engine` in a find) |
| `Edgewise.find`, on the entry points it returns | `rec.anchor(id, "search")` for each, or `"key"` for an exact key |
| `Edgewise.walk(node, ...)` | `rec.stage("engine")`; `rec.anchor(node, "key")` |
| `Edgewise.path(a, b, ...)` | `rec.stage("engine")`; `rec.anchor(a, "key")`, `rec.anchor(b, "key")` |
| `Edgewise._field_values(ids)` | `rec.stage("fields")` before, `rec.stage("engine")` after |
| `Edgewise._brief(...)` | pass the recorder on: `self.briefer.brief(..., trace=self._rec)` |
| the lifecycle mask in `find`, `walk`, `path` (outdated and lens-masked members left out) | `rec.skipped_members(ids)`, `rec.lens_masked_members(ids)` |
| a redirect followed in any tool | `rec.redirect(src, successor_or_None)` (the successor is the chain's last member; `None` when the chain ends outside the view) |
| `Edgewise._brief`, `walk`, `path`, `find` when path memory reorders | `rec.memory_votes(n)` |

`answer` and `why` record no events; their trace is `tool`, times and `shown`.

### Lane F: `src/edgewise/brief.py`, `connect.py`

`Briefer.brief(...)` gains one keyword, `trace: Recorder = OFF`, and passes it on. No other signature
changes: put the recorder on the two things that already travel through the engine.

```python
# brief.py
from .trace import OFF, Recorder

class _Out:                      # add one field
    trace: Recorder = OFF

def plan(question, lex, g, *, ..., search=None, trace: Recorder = OFF) -> Plan: ...
def build(p, g, lex, *, fields, budget=BUDGET_CHARS, trace: Recorder = OFF) -> Brief: ...

class Briefer:
    def brief(self, question, *, keys=(), types=(), fields, search=None, budget=BUDGET_CHARS,
              trace: Recorder = OFF) -> Brief:
        trace.stage("plan")
        p = plan(question, self.lex, self.graph, ..., search=search, trace=trace)
        p.ends = self.ends
        return build(p, self.graph, self.lex, fields=fields, budget=budget, trace=trace)
```

| Function | Where | Calls |
|---|---|---|
| `plan` | the `search(...)` call at the end (`hit = search(...)`) | `trace.stage("search")` before it, `trace.stage("plan")` after |
| `plan` | each tuple appended to `found`: title loop, key-like loop, loose quoted loop, the `keys` argument; the lexicon's alias map (lane F) and pins (lane F) when they resolve a name | record how it was found in a local `via: dict[str, str]` (`"title"`, `"key"`, `"alias"`, `"pin"`); no hook call at these points |
| `plan` | just before `return Plan(...)` | `if trace.on:` `for a in picked: trace.anchor(a, via.get(a, "search" if guessed else "key"))` |
| `plan` / the redirect table lookup (lane F) | where an anchor that is outdated is replaced by its successor | `trace.redirect(old, new_or_None)`; when `new` is an anchor, `via[new] = "redirect"` |
| `build` | right after `out = _Out()` | `out.trace = trace`; `trace.stage("engine")` before the `if p.count:` dispatch |
| `_count` | around `fields(...)` | `out.trace.stage("fields")` before, `out.trace.stage("engine")` after |
| `_done` | first statement | `out.trace.stage("render")` |
| the mask (lane F, where outdated and lens-filtered members are removed from the walk) | once per brief | `trace.life(life_digest)`; `trace.skipped_members(outdated_member_ids)`; `trace.lens_masked_members(lens_member_ids)` |
| the shortcut apply in `_tell_chain` / `_one` / `_two` (lane F) | each shortcut that replaces steps in the brief | `trace.shortcut(pattern.name, start, end, middle_ids)` |
| the hierarchy search (another agent builds it) | before the parent pass | `trace.stage("parents")` |
| the hierarchy search | once per level, with `if trace.on:` around building the lists | `trace.level(depth, [(parent_id, score), ...], [chosen_ids])`; afterwards `trace.stage("plan")` |
| path-memory fusion (lane H's API, called from F) | where results are reordered | `trace.memory_votes(n)` |

`connect.py` takes no hook: it is the "engine" stage, timed from outside. Its result is already what the
brief shows, and `shown` carries the ids.

### Lane J (tiles) and the hierarchy

| Where | Calls |
|---|---|
| tile set open or swap, after the binding check passes | `trace.tile_set(digest)` and `dataclasses.replace(view, tile_count=n)` |
| each tile read (a region-local tile number, the bytes the engine knows it read) | `trace.tile(tile_no, nbytes, opened=...)` |
| each link-row read | `trace.csr(rows, nbytes)` |
| the parent index build | `dataclasses.replace(view, parent_count=n)` |

The recorder has to reach these through the same `trace` argument or a field on the object that already
travels (the open tile set holds `rec` for the call, set by `Edgewise._run`).

### Lane G2: routes

```python
traces = walker.tracer.log.traces(session_id)               # list[Trace], the last 64
owner_json = [t.to_dict("owner") for t in traces]
link_json = [t.to_dict("link") for t in traces if t.agent == grant.agent]   # and the session is the grant's
stop = walker.tracer.log.subscribe(lambda t: push_event(t.to_dict("owner")))   # /api/events
```

The owner sees every session. A link's view sees only its own grant's sessions, matched by agent, scope and
session as sessions already are, and always through `to_dict("link")`.

## Settings

| Option | Default | Read by |
|---|---|---|
| `trace.enabled` | `on` | `Tracer.from_settings`; off gives every call `trace.OFF` |
| `trace.parents_per_level` | 8 (1 to 32) | `Policy.parents_per_level` |
| `lifecycle.skipped_line` | `on` | `from_settings(..., skipped_line=...)`; off withholds `skipped_outdated` |

Both trace options are neutral: neither widens what an agent can read.

## Cost

Measured by `tests/test_trace.py::test_disabled_tracing_costs_nothing_measurable_and_enabled_tracing_stays_small`
(synthetic region of 3,000 items and about 9,000 links, the real `Briefer`, M2 laptop with other jobs running; measured):

| What | Measured |
|---|---|
| a brief on the synthetic region, tracing absent | 2.8 to 3.3 ms (varies with load) |
| the whole hook sequence (about 30 hooks) with tracing **off** | 0.83 microseconds, 0.03% of a brief |
| the same with tracing **on**, including `begin`, `finish` and redaction | 31 to 35 microseconds, 1.0 to 1.3% of a brief |
| interleaved on the real engine (absent, off, on, repeated; fastest of 12) | off and on both within the noise of the machine (readings between -8% and +1%) |

The tight claims are the two isolated costs, which hold run to run. The interleaved comparison cannot
resolve a 1% effect on a shared laptop (its noise is several percent, so it can read negative); the test
asserts only that neither off nor on is more than 15% slower, as a guard against something large.

The spec's target is under 2% of a brief's time with tracing on. The measured figure is for a brief of about
2.5 ms on a synthetic graph; the walker's own briefs read the store and take longer, so the share there is
lower. Off is a method call per hook: the whole sequence is under a microsecond.

## What a trace never does

- It never changes an output: hooks return nothing, and the brief with a recorder is byte-identical to one
  without (`test_a_traced_brief_is_byte_identical_to_an_untraced_one` checks the engine side; lanes E and F
  add the walker-level test with the real hooks in place).
- It never reads the store, and it never holds a question, a rule, an alias, a pin or a tag.
- It is never part of a tool result or a receipt.
