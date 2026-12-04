# Path memory

Module: `src/edgewise/pathmem.py`. Tests: `tests/test_pathmem.py`. Spec: sections 9, 11, 13 and 15 of the lifecycle features spec.

## What it is, in plain words

Each agent remembers, per region, which items its recent questions used, which chain patterns they walked and which tiles they read. It keeps ids and counts. It never keeps the question, nor a hash of it.

It buys two things:

- **Ranking.** Usual paths come first: a small vote in `find`, and the next tie-break in the brief.
- **Learned shortcuts.** A chain pattern used again and again becomes a shortcut for that agent, and a proposal the owner can adopt for everyone.

It does **not** buy speed. The tiles test found that prefetching gains nothing (a Relate connection belongs to the thread that opened it), so nothing is prefetched, and the README and demo must not say memory makes Edgewise faster.

```mermaid
flowchart LR
    Q[question answered] -->|record ids, patterns, tiles| M[(agent + region file)]
    M -->|vote| F[find: fourth fusion list]
    M -->|order, chain_key| B[brief: tie-break after badges]
    M -->|learned| S[shortcut builder: ~learned-xxxx]
    M -.->|owner only: proposals| O[edgewise proposals]
```

## What is stored

`<home>/pathmem/<agent>/<region id>.json`, mode 0600 in a 0700 folder, sealed by an HMAC under `derive_key(store secret)`. The HMAC covers the agent name and the region id, so a file copied to another agent or region fails it.

| Field | Content | Cap |
|---|---|---|
| `members_digest`, `life_digest` | what it was recorded against | |
| `items` | id to `[decayed count, last day]` | `memory.max_items` (default 512) |
| `patterns` | typed chain pattern to `[count, last day, question tokens]` | 32 |
| `tiles` | tile id to `[count, last day]` | 64 |

A pattern is written as in the rules file: `Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket`, 1 to 4 steps (`Pattern.parse`, `str`).

Questions are told apart only by an opaque token the caller supplies (the walker's question or session id, **never** anything derived from the question's text). The token is stored only after an HMAC under the memory key, cut to 12 hex digits, and only to count distinct questions per pattern (at most 100 per pattern).

The file is at most 4 MiB to read (a bigger file is reset), and in practice about 18 KB when full (measured: 512 items, 8 patterns).

### Decay

Each entry holds a count and the day it was last used. Its effective count today is `count * 0.5 ** (days / memory.half_life_days)` (default 14). Below 0.5 it drops. Recording adds 1 to the decayed count and sets the day to today. Days are whole calendar days; a clock that goes backwards is treated as age 0.

When a cap is exceeded the strongest entries stay; ties go to the more recent day, then to the ids the current record touched, then to the smaller id. The choice is exact and repeatable: the same history gives the same bytes.

## How the brief and `find` call it (for lane F; lane E for `find`)

Open one handle per walker or brief session. Opening reads the file once, creates nothing when there is no file, and writes only when it had to reset or drop something.

```python
from edgewise import pathmem

key = pathmem.derive_key(home.store_secret(store_id))          # once per store
mem = pathmem.PathMemory.open(
    home.root, agent, scope.region_id,
    key=key,
    members_digest=region.members_digest,
    live=pathmem.Alive(members, life.is_outdated),   # members: anything with `in` (RegionGraph.index, Walker.members)
    life_digest=life.life_digest,                    # "" when there is no lifecycle view
    known_tiles=tile_ids,                            # optional
    settings=pathmem.MemorySettings(**memory_options),   # from edgewise.toml; enabled=False returns NO_MEMORY
)
```

Where there is no memory (off, bench, a test), pass `pathmem.NO_MEMORY`. Every call below then returns the neutral answer, so today's ranking is byte-identical.

| Where | Call | Neutral answer (nothing remembered) |
|---|---|---|
| `find`, after `fused = self._fuse(...)` and before the exact hits are merged | `fused = mem.vote(fused)` | returns the very list it was given: `vote(f) is f` |
| brief, anchors that share a name | `ids = mem.order(ids)` | the same ids in the same order (stable sort on count) |
| brief, chains of equal rank, after the badge key | add `mem.chain_key(chain_ids, pattern)` to the sort key (smaller is more usual) | `0.0` |
| the shortcut builder (section 9) | `mem.learned(edge_ok=scope.edge_ok, shows=...)` | `[]` |
| after each `brief`, `find`, `walk`, `path` result | `mem.record(question_id, items=ids_returned, patterns=chains_walked, tiles=tiles_read, defer=True)` | does nothing |
| end of the question | `mem.flush()` | does nothing |
| the lifecycle log's head moved | `mem.sync(live=..., life_digest=...)` | does nothing |
| region refreshed | `mem.sync(members_digest=new)` (resets), and the owner side `clear_region` | |

Details that matter:

- **`vote` is a fourth fusion list, applied after fusion.** The remembered candidates, ordered by decayed count (ties by id), each add `memory.weight / (60 + rank)` to their fused score; the list is sorted again by score, ties by id. It only reorders: the same ids come back, no score goes down, and ids not remembered keep their score exactly. With the default weight 0.25 the largest bonus is `0.25 / 61`, about a quarter of a top-ranked vote: enough to settle a near tie, too small to lift a far-down candidate (a test holds this). It works the same whichever way `find` fused (COMBINE, Cypher or Python), because it acts on the fused `(id, score)` list.
- **`order` and `chain_key` are tie-breaks, not scores.** Put them last, after every existing key, so that with nothing remembered the sort is the old sort.
- **`record` takes ids the result returned.** Ids that are not live members of the region are dropped inside `record`, so a file is built from members only. Pass the underlying steps of a chain, not a `~shortcut` entry. `defer=True` updates the handle and leaves the write (about 2.5 ms for a full file, measured) to `flush()`; a process killed with records waiting loses only those.
- **`learned`** returns candidates only: patterns used in at least `memory.promote_uses` results (decayed, default 5) across at least `memory.promote_questions` questions (default 3), 2 to `shortcuts.max_steps` steps, walkable per `edge_ok`. Each has a stable name (`Learned.name`, `learned-1a2b3c4d`) to use as the shortcut type `~learned-1a2b3c4d`. The shortcut builder still applies section 9 in full: live members only, allowed steps only, the fan-out cap, brief only.

Owner side (the CLI and UI; never an agent tool):

```python
pathmem.proposals(home.root, region_id, key=key, members_digest=..., settings_of=..., edge_ok=...)
pathmem.clear_agent(home.root, agent)            # edgewise memory clear <agent>; also on revoke
pathmem.clear_region(home.root, region_id)       # region refresh or removal
pathmem.retain_regions(home.root, agent, held)   # grant change: drop regions no longer held
```

`memory.promote`: `own` (default) gives the agent its own learned shortcut and lists it in `proposals`; `propose` lists it in `proposals` only and changes nothing for the agent; `off` does neither. A proposal is inert until the owner writes it into the rules.

## When it is cleared

| Trigger | What happens |
|---|---|
| Region refresh (members digest changed) | the whole file resets, at open or at `sync(members_digest=...)` |
| Items go outdated or are replaced | at open and at each `sync`, entries of items that are not live are dropped; nothing moves to a successor; learned shortcuts through them cannot come back because the builder only builds over live members |
| Grant change or revoke | `retain_regions` / `clear_agent` remove the regions the agent no longer holds |
| Explicit | `PathMemory.clear()`, `clear_agent`, `clear_region` |
| Decay | entries under 0.5 drop |
| A file that fails its HMAC, is unreadable, has the wrong shape or the wrong owner, or is over 4 MiB | reset, never trusted |
| Bench runs | `memory.enabled = false` (the runner forces it); `open` then returns `NO_MEMORY` |

Turning memory off for an agent does not delete what it remembered; run `memory clear` for that.

## Isolation, and how each part is held

- **Per agent and region.** One file per pair. Nothing but `proposals` (owner side) reads another agent's file. Test: `test_nothing_one_agent_does_changes_another_agents_results` (hypothesis, G11): agent B's outputs and file bytes are identical whatever agent A records, clears or syncs.
- **Never an item outside the current region.** Every read checks the id against the live set at the moment of the call, so a region that shrank, a lifecycle change, or a hand-made file naming a foreign id says nothing about it. Test: `test_memory_never_names_an_item_outside_the_current_region` (hypothesis over shrinking regions and new digests) and `test_a_sealed_file_naming_a_foreign_item_says_nothing_about_it`.
- **Ids only.** A test scans the file for every word of the question used.
- **Planting.** An agent that repeats a path can only change its own learned shortcuts and add a proposal the owner must adopt.
- **No new timing channel.** Nothing is prefetched or cached across agents.

## Crash safety

Writes go through `durable.replace`: a temporary file in the same folder, flushed, renamed over the old one, folder flushed. A reader sees the old file or the new one. One lock file per agent folder serializes read-change-write across processes, so records from several processes all land. A writer killed mid-write leaves a stray temporary file; the next writer sweeps it. Tests kill a child process at three points of the write and with a hard kill at random moments, and run four processes recording at once.

A file error never stops a question: the handle keeps working in memory and keeps the message in `last_error`.

## Settings (spec section 15)

`MemorySettings` takes the `memory.*` options and `shortcuts.max_steps`, and refuses out-of-range values:

| Field | Default | Range |
|---|---|---|
| `enabled` | true | |
| `weight` | 0.25 | 0 to 1 |
| `half_life_days` | 14 | 1 to 365 |
| `max_items` | 512 | 32 to 10,000 |
| `promote` | `own` | `own`, `propose`, `off` |
| `promote_uses`, `promote_questions` | 5, 3 | 2 to 100 |
| `shortcut_max_steps` | 4 | 2 to 4 |

## Measured and not measured

Measured on this laptop (full file, 512 items): one record with the write about 2.5 ms median (4.8 ms worst of 100), open 1.0 ms, `vote` over 200 candidates 0.14 ms. Not measured: any effect of memory on answer quality; the bench keeps memory off, and warm runs are a separate set (spec 16.3).

## Decisions the spec left open

- A question is identified by a caller-made opaque token, stored as a keyed 12-digit digest, because "distinct questions" must be counted without storing the question or its keyed hash.
- `memory.promote = propose` means proposal only; `own` means own shortcut plus proposal.
- The vote lists only remembered candidates (counts of 0 get no vote), so that it only ever adds to remembered items.
- A pattern's decay keeps its question tokens until the pattern itself drops; promotion also needs the decayed use count, so stale tokens cannot promote alone.
