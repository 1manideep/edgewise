# Auto-sync: a notes folder kept live in Edgewise

`edgewise.sync` watches a folder of markdown notes and keeps one `.rl` store equal to it. Two seconds after
the last change it rebuilds the store in the background and swaps it in. An agent that asks a question
gets the answer from the notes as they are now, under the same grant it had before.

```
python -m edgewise.sync ~/Notes --store ~/.edgewise-private/notes.rl --exclude Personal --exclude Finances
```

The sync only reads the folder. It never writes, renames or locks a note.

## What happens to a change

```mermaid
flowchart LR
  F[Notes folder, read only] -->|poll every 0.5 s| W[Snapshot: path, size, mtime]
  W -->|vanished, or moved into an excluded folder| WL[Signed withdrawn list in the home: at once]
  W -->|nothing moved for 2 s| B[Background rebuild]
  B --> R[Read changed notes, embed only new or changed text]
  R --> S[Next store in a hidden staged file, same store id]
  S --> G[Regions of every grant's scope, same rule so same region id]
  G --> V[Read it back: graph digest and every region digest]
  V --> M[os.replace: the atomic swap]
  M --> H[Head file, SYNC receipt in the audit chain]
  M --> WL2[Withdrawn entries cleared]
```

1. **Watch.** A poller takes a snapshot of every included note: path, size and modification time. A change
   is whatever differs between two snapshots, so a save by temporary file and rename, an iCloud update, a
   `git checkout` of a hundred files and a burst of a thousand edits all look the same.
2. **Debounce.** Every poll that sees the snapshot move restarts a 2 second wait. When the folder has been
   still for 2 seconds, one batch runs. A thousand changes in a burst are one batch.
3. **Rebuild in the background.** A worker thread reads only the notes whose size or time moved (the rest
   are kept parsed in memory), builds the whole next store in a hidden file beside the served one
   (`.<name>.sync-<id>.rl`), and keeps looking at the folder meanwhile. Edits that land during a rebuild
   are caught by the next batch: each note's stat is taken before it is read, so the next snapshot differs.
4. **Check.** The staged store is reopened read-only, its graph digest must equal the digest of the notes
   it was built from, and every region it holds must check against its own members digest. Otherwise the
   batch fails and nothing is swapped.
5. **Swap.** The staged file is flushed and moved over the served one with `os.replace`, then the folder is
   flushed. Readers that have the old file open keep reading it; the next open gets the new one.
6. **Receipt.** One `SYNC` entry goes into the home's audit chain (below), and the head file moves.

A walker that is already open keeps serving the snapshot it opened, consistent and unchanged. A walker that
opens after the swap sees the new notes. To follow a running sync, call `read_head(home, store_id)` and
reopen when its `seq` moves (the same idea as `memory.head`).

## What it promises

| Promise | How it is kept |
|---|---|
| Readers never see a half state. | The next store is built in a different file and moved over with one rename. A test reads the store in a loop across swaps and checks every read is a whole store. |
| A crash mid-rebuild leaves the old store serving. | Nothing but the hidden staged file is written before the swap. Tests kill the rebuild with SIGKILL after the data is written, after the regions, and after the check: the served store is byte for byte what it was, and the next start deletes the leftovers and finishes. |
| Grants keep working. | A grant binds the store id and a region id (`<scope id>@<rule digest>`). The rebuild keeps the store id and writes the region of every scope held by a grant in the home on this store (and every scope named with `--scope`) from the same rule, so the id is unchanged and only its members move. A grant whose region cannot be rebuilt fails closed with the usual "no region" message. |
| Removals do not wait. | See the withdrawn list. |
| Additions fail closed. | A new note is in nobody's region until the swap writes the regions again. |
| Excluded folders are never opened. | The scan does not enter an excluded folder, so nothing in it is listed, stat-ed, hashed, read or embedded. Only the count of entries skipped at its parent is kept. Neither the folder's name nor anything in it reaches the log. |
| One batch, one receipt, even through a crash. | If the process dies between the swap and the receipt, the next start finds a store newer than the chain and appends a receipt marked `RECOVERED`. |
| Only one sync per store. | A lease file in the home (`flock`); a second sync refuses to start. |

## The withdrawn list

A rebuild takes seconds, and a note that was deleted (or moved into a private folder) must not be readable
in that time. So the moment the watcher sees a stored note gone from the included folder, which is the next
poll and not the swap, it writes the note's node id to `<home>/sync/<store id>.withdrawn`, signed with an
HMAC under the store secret (the same kind of key that signs `audit.head`). The swap removes the node and
clears the entry.

```python
from edgewise.sync import read_withdrawn

hidden = read_withdrawn(home, store_id)  # frozenset of node ids, e.g. {"Doc:diary/2026-12-01.md"}
```

`read_withdrawn` raises `SyncError` for a list that is there but does not check out. A reader must treat
that as "refuse the call", never as "nothing withdrawn".

Every reader honours the list, through one function. `region.visible_members(store, home, region)` is a stored
region's members less every item a fence keeps out of that region (`region.fences_for`: every fenced item but
those of a fence the region's own `[region.select] private` line lifts) and every note on this list. The
walker takes the same two sets out of its members when it opens a region and on every call, and a tile server
is handed the same two (`tiles_life.kept_out(store, home, scope)`). The UI's link views (the graph, a node,
the schema counts, the access path, receipts and session answers), the owner's explanations and `edgewise
export` call `visible_members`, so a note withdrawn at 10:00 is gone from a link's view and from the next
export at 10:00, with no rebuild. A list that does not verify makes a link's view cover nothing and stops an
export with a message that names no note. The UI drops what it kept when the list's bytes change
(`region.withdrawn_mark`), so a running server sees a new list at once.

### Known limit: a withdrawn note is not a wall

A fence is a wall: `region.compute` never steps on a fenced item, so a node the rule reaches only through one
is no member, and a member's depth counts its fewest steps around it ([rules.md](rules.md)). A withdrawn note
is not a wall. It is hidden after the walk: the stored region, its depths and its members digest were worked
out with the note in place, and every reader takes the note out of what that region holds. So from the poll
that withdraws a note to the swap that removes it and writes the regions again, a member the rule reaches
only through that note is still served, and a member whose every shortest path runs through it keeps its
stored depth. The note itself is served by no reader.

How often that happens was measured: no test and no world has such a member.

- Tests: 22 tests read a withdrawn list, and in 15 of them a stored walk region holds a withdrawn note.
  Walking each of those rules again with the withdrawn notes as walls cuts no member and moves no depth.
- World v2 (seed 7): in the five walk scopes that hold notes, walling one at a time each note a step could
  leave from (every note short of the rule's depth, 585 in all) cuts no member and moves no depth.

Why it is not built. Making withdrawn notes walls would make every region computation read the signed list
(`region.compute`, the check `open_region` runs, issuing a grant) and refuse when the list does not verify,
where today only the readers read it. And each withdrawal would change the stored region and its members
digest, so a poll would have to write regions, which today only the swap does, into a store every server
opens read-only. The swap already writes every region from the same rule without the note, a rebuild
(seconds) after the poll, so the gap ends there.

### An old answer keeps its text

A session answer is a sealed record of what the agent was told, saved with its text in `<home>/answers/`
(`walker.py` calls `provenance.save`). Withdrawing a note does not rewrite it, so an old answer keeps its
text even if a note it cites is later withdrawn. The session view hides a cite, node or edge that is no longer
in the link's region, but it shows the stored text as it was given (`ui_api.py`, `session`).

## Folder rules (the hook)

Which notes are kept out, and what a kept note is joined to, is decided by a `FolderRules` object. Today's
behaviour is `DefaultRules(exclude=[...])`: every note is a `Doc` joined to nothing, except the folders
named in `exclude`. Lane B's rule grammar fills this interface:

```python
class FolderRules(Protocol):
    @property
    def digest(self) -> str: ...
    def excludes(self, rel_path: str) -> bool: ...
    def place(self, rel_path: str, front_matter: Mapping[str, str]) -> Placement: ...
    def anchors(self) -> Iterable[tuple[str, Mapping[str, Any]]]: ...


@dataclass(frozen=True)
class Placement:
    include: bool = True  # False: read, then dropped; nothing links to it
    edges: tuple[tuple[str, str], ...] = ()  # ("IN_PROJECT", "Project:team"): the note joins that region
```

- `digest` changes whenever the rules change. A new digest forces a full rebuild (reason `rules`), because
  a note's placement may have moved. It is recorded in the store and in every receipt.
- `excludes(rel_path)` is asked from the path alone, for each folder before it is listed and each note
  before it is read. A folder it refuses is not entered. It must be pure.
- `place(rel_path, front_matter)` runs once per note that was read. A rule that looks at front matter
  (`private: yes`) returns `Placement(include=False)`; a rule that maps a folder to a project returns an
  edge. **Private, shared and which region are all expressed as edges**, because that is how Edgewise
  decides who sees a node: a region is what a scope reaches from its start nodes through allowed
  relationships. A note joined to `Project:team` is in the `team` region; a note joined to nothing is in
  no start-node region.
- `anchors()` returns the nodes the edges point at (a `Project` per shared folder). They are written in
  every build. The relationship types must be ones the schema allows from a `Doc` (`IN_PROJECT`,
  `REFERENCES` in the default schema), or the batch fails and the served store stays as it was.

A rule that keeps a note out by front matter takes effect at the swap, not at the next poll, because the
poller never opens a note. Put a folder boundary in `excludes` for anything that must not wait.

## Receipts

Each batch appends one entry to `<home>/audit.jsonl`, written by the same `SharedAuditSink` that
`share add` uses: `tool_name` `sync`, `decision` `SYNC`, resource `edgewise://<store id>`, delegation chain
`human:<owner>`. Its `args_digest` holds this JSON (text is never in it):

| Field | Meaning |
|---|---|
| `seq` | The batch number, also kept in the store (`EwSync` node) and in `<home>/sync/<store id>.head`. |
| `reason` | `start`, `changes`, `rules`, `scopes`, `forced`, or `recovered`. |
| `added`, `changed`, `removed` | `{n, ids, sha256}`: the count, the first 500 node ids, and the digest of all of them. |
| `withdrawn`, `renamed`, `renamed_n` | How many removals were on the withdrawn list first; pairs of (old id, new id) whose title and text did not change. |
| `store_before`, `store_after` | Graph digest (`sha256:` of the canonical JSON, the same digest `demo` and `export` use) before and after. |
| `regions` | Each region id with its members digest before and after. |
| `grants_changed` | The grants (token id, agent, region) whose region's members moved. |
| `excluded`, `skipped`, `embedded` | Entries a folder rule kept out (counted, never opened); links, oversize files and non-UTF-8 notes; texts the model embedded. |
| `rules` | The rules digest. |

`edgewise audit verify` passes with these entries in the chain. The first receipt creates the store's
secret in the home if there is none, because the chain's signed head is signed under store secrets.
`last_receipt_seq(home, store_id)` reads the highest sequence back.

## Notes and ids

- A note is a `Doc` with `path` (relative, with `/`), `title` (first `# ` heading, else the file name) and
  `body` (the text), read exactly as `edgewise import markdown` reads a plain file; a test checks that the
  synced store and an import of the same folder give the same graph. `[[name]]` and a Markdown link to
  another `.md` file become `REFERENCES`. The importer's special mode for Edgewise mirror files is not used: a
  mirror file is a plain note here, and a mirror index is skipped.
- A rename or a move is a removal and an addition (the id is the path); the receipt pairs them when the
  title and text are unchanged. Front-matter `id:` as a stable id is not supported: `Doc` has no property
  to hold the path next to a custom key, so it needs a schema change first.
- Skipped without a question: names that start with a dot (`.obsidian`, `.git`, `.trash`, swap files),
  anything that is not `.md`, symbolic links (a link could point out of the folder), notes over 8 MB and
  notes that are not UTF-8 (counted in `skipped`). An iCloud placeholder (`.Name.md.icloud`) means the note
  was moved off the disk, not deleted: it stays as it was.

## Embeddings

A `CachingEmbedder` keyed by the hash of the text means a rebuild embeds only new or changed text, and
every other note gets back exactly the vector it had (the model's output moves a little with the batch it
is in, so recomputing would change scores for nothing). After a restart the cache is filled from the
served store's own vectors. The model takes about 12 s to load, so the sync is meant to stay running.

## Choosing a poller

No file-watch library is installed in the venv (no `watchdog`, no `watchfiles`, no FSEvents binding), and
nothing was added. The poller is a snapshot of size and nanosecond mtime per note. It has no events to
lose, handles temp-file-and-rename saves, iCloud and bulk checkouts the same way, and keeps the excluded
folders out by not listing them. Cost is one `scandir` pass per poll; `--poll` sets the interval. A native
watcher would only replace `scan_folder`.

## Library

```python
from edgewise.sync import Syncer

with Syncer("~/Notes", "~/.edgewise-private/notes.rl", home=home, exclude=["Personal"]) as sync:
    sync.wait_idle()  # block until the store matches the folder
    sync.status()  # {"busy", "pending", "withdrawn", "builds", "seq", "error", ...}
```

Options: `schema`, `embedder`, `rules`, `scopes`, `debounce` (2.0), `poll_interval` (0.5), `background`
(False runs nothing by itself: `tick()` and `sync_now()` work in the caller's thread), `clock`,
`on_phase(name, info)` (`scanned`, `parsed`, `written`, `staged`, `verified`, `swapped`), `on_batch(result)`
(the hook for UI events: each `SyncResult` carries the added, changed and removed node ids and the grants
that moved), `adopt`.

A synced store is replaced as a whole, so it must be one made from a notes folder. A store that holds other
nodes (tickets, people) is refused unless `adopt=True` / `--adopt`.

## Not in this version

- A walker that follows `read_head` and reopens by itself.
- Per-node "changed since you last looked" marks (needs a property in the schema).
- An in-place writer on a directory store (design S2). Each swap rebuilds the whole store: about 10 s at
  10,000 notes, plus embedding of what changed.
