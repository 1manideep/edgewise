# Settings

One file, flags, and the environment, typed and checked. The code is `src/edgewise/settings.py`; the
design is spec section 15. Nothing here changes what Edgewise does today: with no file, no variables and
no flags, every existing option has the value its command uses now.

## Where a value comes from

```mermaid
flowchart LR
    D["built-in default"] --> F["settings file<br/>&lt;home&gt;/edgewise.toml"]
    F --> E["environment<br/>$EDGEWISE_..."]
    E --> G["flags<br/>--set key=value, --port, ..."]
    G --> B["bench runner<br/>(forced values)"]
    B --> V["the value in use,<br/>with its source kept"]
```

The later layer wins. `edgewise settings show` prints every value with the layer, and for the file the
line, that decided it:

```
tags.show_to_agents        off      default
badges.weight              0.7      settings file edgewise.toml:2
trace.enabled              off      environment $EDGEWISE_TRACE_ENABLED
tags.inline                on       flag --set
memory.enabled             off      forced by the bench
```

- **File.** `<home>/edgewise.toml`, TOML, `version = 1` (optional; a newer version is refused).
  A missing file is fine. `home` itself comes from `--home` or `$EDGEWISE_HOME` only, because the file
  lives inside it.
- **Environment.** `EDGEWISE_` plus the key in capitals with dots as underscores:
  `badges.weight` is `$EDGEWISE_BADGES_WEIGHT`. The two names the code already reads keep working:
  `$EDGEWISE_HOME`, `$EDGEWISE_MODEL_CACHE`, and `$BENCH_MODEL` (as well as `$EDGEWISE_BENCH_MODEL`). An
  empty variable counts as unset, as it does today. So an empty variable cannot clear a list that the
  settings file sets: the file's list stays. To clear it for one run, pass an empty flag
  (`--set serve.allowed_host=`); to clear it for good, set it to an empty list in the file. (A variable that
  holds only spaces is not empty: it applies, and for a list it gives the empty list.) A variable that is
  close to a setting's name but not one (a typo) is reported as a warning and ignored.
- **Flags.** `--set key=value` (repeatable) for any key, plus each command's own flags. Lists are comma
  separated (`--set serve.allowed_host=a.example.com,b.example.com`). `on`, `off`, `true`, `false`, `yes`,
  `no`, `1` and `0` all mean what they say for on/off keys; the file takes `true`/`false` or `"on"`/`"off"`.
- **Per agent.** `[agents.<name>]` in the file (or `--set agents.<name>.lens=q4`) holds that agent's `lens`
  and `memory`. The agent's own value beats the global one, except that the bench's forced
  `memory.enabled = off` beats everything.

```toml
version = 1

[badges]
weight = 0.7

[lifecycle]
as_of = 2026-12-01        # a date, or "now"

[agents.product]
lens = "decisions"
memory = false
```

## Strict on purpose

Every problem is listed at once, each naming the key, what is allowed, and the line:

```
edgewise.toml:6: trace.parents_per_level: must be a whole number from 1 to 32, got 99
edgewise.toml:9: tags.show_to_agent: unknown key (did you mean "tags.show_to_agents"?)
edgewise.toml:12: lifecycle.enabled: must be one of auto, on, off, got 'maybe'
```

Unknown keys and sections are refused (a typo in a security setting must never be silently ignored),
booleans are not numbers, numbers are not strings in the file, `nan` and `inf` are not numbers, strings
carry no control characters, and a list may not name the same entry twice.

**No secrets.** A key whose name looks like one (`secret`, `token`, `password`, `api_key`, `credential`,
`bearer`, `cookie`, `private_key`, and the like) and a value that looks like one (`sk-...`, `ghp_...`, a
JWT, a private-key header, a long opaque string) are refused, from the file, the environment, flags and
`settings set`. Keys and tokens stay where they are: the home's secret files and the provider's own
variable (`ANTHROPIC_API_KEY`, `PAWL_KEY`). This is a guard against a slip, not a scanner: it cannot know
every secret format.

## Widening needs the owner step

Each setting is marked **narrows**, **neutral**, or **widens** (some values of it widen). A value that
widens anyone's access never takes effect by accident:

```mermaid
flowchart TD
    A["a widening value"] --> B{"where does it come from?"}
    B -->|settings file| C{"does the file carry this home's<br/>acknowledgement for exactly this value?"}
    C -->|yes| OK["accepted"]
    C -->|no: hand-edited, pasted in,<br/>changed after the fact| NO["refused at load, naming the key<br/>and the command to run"]
    B -->|environment, flag, bench| D{"did this run pass --widen?"}
    D -->|yes| OK
    D -->|no| NO
```

- **In the file**, the owner step is `edgewise settings set KEY VALUE --widen`. There is no settings screen
  or route in the UI today, so the command is the only way to give the confirm. It writes the value and,
  under `[widened]`, a keyed hash of that key and value made with `<home>/settings.key` (32 random bytes, created on first use, mode 0600). A widened file copied
  from another home, edited by hand, or changed under an old acknowledgement fails to load until the owner
  applies it here. Passing `--widen` to some other command does not launder a value that is already in the
  file; re-applying that very value with `--widen` accepts it.
- **From the environment or a flag**, the owner step is `--widen` on that run. It is not remembered.
- **Narrowing needs nothing.** Moving to a value no wider than what the owner already approved, back to the
  default, or `unset`, applies at once.

What widens (spec section 15, plus two decisions):

| Setting | Widening value |
|---|---|
| `tags.show_to_agents` | `on` |
| `rules.folder_file` | `trusted` (spec). `ignore` is treated as widening here too: it drops a folder's own private and outdated lines. |
| `rules.deny_floor` | any list that leaves out `Personal`, `Finances` or `H1B` (lifting one) |
| `import.redact_private_links` | `off` |
| `agents.<name>.lens` | removing the lens (it would then see everything its region allows) |

`rules.deny_floor = "auto"` means the vault's own floor (`Personal`, `Finances`, `H1B` on the owner's vault,
none elsewhere); the check is conservative and does not know which vault it is, so a list that omits one of
the three always asks for `--widen`. `serve.host` and `serve.allowed_host` are neutral: they are existing
command options and keep working as they do today.

What this is not: the acknowledgement is a seal that only this home can verify, not a defence against
someone who can already read `<home>/settings.key`. It exists so that a settings change cannot widen
access through a pasted file, a script, a rules file, a note, an agent, or a slip, and so that every widening
is a deliberate, visible act.

## Changing the file

`change(updates, unset=[...], widen=False)` (library) and `edgewise settings set|unset` (CLI) validate
everything first, refuse the whole change if any part is bad or widening, then write atomically (temp file,
then rename, mode 0600). Writing rewrites the file in its standard form, so comments in it are not kept;
edit by hand if you want comments, then run `edgewise settings check`.

## Every setting

Kinds: neutral (does not change who sees what), narrows, **widens** (some values need the owner step).

| Key | Default | Allowed | Kind | Meaning |
|---|---|---|---|---|
| `home` | `(the working folder's .edgewise)` | a folder path | neutral | The state folder: grants, agents, receipts, this file. Set by --home or $EDGEWISE_HOME only; the settings file lives inside it. |
| `model_cache` | `(~/.cache/edgewise/fastembed)` | a folder path | neutral | Where the embedding model is cached. |
| `index.dir` | `(<home>/index)` | a folder path, or off | neutral | Where saved keyword postings go, for every home of the process; off saves none. Set by $EDGEWISE_INDEX_DIR only; unset, each home keeps its own in <home>/index. A fence, a lifted fence, a withdrawn note, a lifecycle mark, a rules apply, a region refresh or a sync swap deletes at once every saved file whose rows held an item it hides; a file a running search still maps is deleted when it lets go, and is never handed out again. |
| `index.max_mb` | `4096` | a whole number from 0 to 1,048,576 | neutral | The cap on one folder's saved keyword postings, in MB (4 GB); the least recently used go first. Set by $EDGEWISE_INDEX_MAX_MB only. |
| `text` | `relate` | relate, postings | neutral | Which engine reads keyword search: Relate's own full-text index, or Edgewise's postings. Set by $EDGEWISE_TEXT only; both give the same rows. With `postings`, saved postings are read and written as `index.dir` says; with `relate`, none are. Any other value stops the walker at open. |
| `bench.model` | `claude-sonnet-5-5` | a model id | neutral | The model the bench runs use. |
| `serve.host` | `127.0.0.1` | a host name or address | neutral | Address `edgewise serve --http` binds. |
| `serve.port` | `7480` | a whole number from 0 to 65,535 | neutral | Port `edgewise serve --http` binds. |
| `serve.allowed_host` | `(none)` | a list of a host name like edgewise.example.com or 192.168.1.20:7480 | neutral | Names the HTTP server answers to besides the loopback names. |
| `ui.host` | `127.0.0.1` | a host name or address | neutral | Address `edgewise ui` binds (loopback only; the command enforces it). |
| `ui.port` | `7470` | a whole number from 0 to 65,535 | neutral | Port `edgewise ui` binds. |
| `lifecycle.enabled` | `auto` | auto, on, off | neutral | Lifecycle marks: on when any fact exists (auto). |
| `lifecycle.note_marks` | `all` | all, descriptive, none | neutral | Which marks a note's front matter may set (ranking only). |
| `lifecycle.history_param` | `auto` | auto, on, off | neutral | Publish the `history` parameter (auto: when the store has facts). |
| `lifecycle.as_of` | `now` | now, or a date like 2026-12-01 | neutral | The date the lifecycle is read at (the bench sets the run's date). |
| `lifecycle.redirect_max_steps` | `16` | a whole number from 1 to 64 | neutral | Longest redirect chain followed. |
| `lifecycle.skipped_line` | `on` | on, off | neutral | Say in the brief when outdated items were skipped. |
| `lifecycle.date_format` | `Nov 3` | Nov 3, 2026-11-03 | neutral | How dates read in a brief. |
| `badges.weight` | `0.5` | a number from 0 to 1 | neutral | How much a badge counts in ranking. |
| `badges.show_in_brief` | `on` | on, off | neutral | Show badges in the brief. |
| `badges.words.truth` | `truth` | a short word or phrase | neutral | The word the brief uses for the truth badge. |
| `badges.words.verified` | `verified` | a short word or phrase | neutral | The word the brief uses for the verified badge. |
| `badges.words.draft` | `draft` | a short word or phrase | neutral | The word the brief uses for the draft badge. |
| `badges.words.decision` | `decision` | a short word or phrase | neutral | The word the brief uses for the decision badge. |
| `badges.words.outdated` | `outdated` | a short word or phrase | neutral | The word the brief uses for the outdated badge. |
| `tags.show_to_agents` | `off` | on, off | **widens** | Show tags to agents. |
| `tags.inline` | `off` | on, off | neutral | Write tags inline in the brief. |
| `aliases.same_as` | `on` | on, off | neutral | Treat `same_as` links as one item. |
| `pins.enabled` | `on` | on, off | neutral | Use pins. |
| `conflicts.enabled` | `on` | on, off | neutral | Show conflict flags. |
| `shortcuts.enabled` | `on` | on, off | neutral | Use shortcuts. |
| `shortcuts.max_fanout` | `64` | a whole number from 1 to 1,000 | neutral | Most links a shortcut may stand for at one step. |
| `shortcuts.max_steps` | `4` | a whole number from 2 to 4 | neutral | Longest shortcut, in steps. |
| `memory.enabled` | `on` | on, off | neutral | Path memory (the bench forces it off). |
| `memory.share` | `agent` | agent | neutral | Whose memory one agent learns from (agent only; region sharing is not offered). |
| `memory.weight` | `0.25` | a number from 0 to 1 | neutral | How much memory counts in ranking. |
| `memory.half_life_days` | `14` | a whole number from 1 to 365 | neutral | Days until a remembered path counts half. |
| `memory.max_items` | `512` | a whole number from 32 to 10,000 | neutral | Most paths remembered per agent. |
| `memory.promote` | `own` | own, propose, off | neutral | What happens to a path used again and again. |
| `memory.promote_uses` | `5` | a whole number from 2 to 100 | neutral | Uses before a path may be promoted. |
| `memory.promote_questions` | `3` | a whole number from 2 to 100 | neutral | Different questions before a path may be promoted. |
| `proposals.enabled` | `on` | on, off | neutral | Agent proposals (only on grants issued with --propose). |
| `proposals.per_question` | `10` | a whole number from 1 to 100 | neutral | Most proposals one question may carry. |
| `proposals.per_hour` | `30` | a whole number from 1 to 100 | neutral | Most proposals one agent may make in an hour. |
| `rules.folder_file` | `narrow` | narrow, ignore, trusted | **widens** | How a folder's own rules file counts: narrowing only, ignored, or trusted in full. `trusted` widens (spec); `ignore` also counts here: it drops a folder's narrowing lines. |
| `rules.deny_floor` | `auto` | auto, or a list of folder names | **widens** | Folders no rule may open: auto is Personal, Finances, H1B on the owner's vault, none elsewhere. Any list that leaves out Personal, Finances or H1B lifts that folder. |
| `import.front_matter_in_body` | `keep` | keep, strip | neutral | Keep a note's front matter in the stored body. |
| `import.redact_private_links` | `on` | on, off | **widens** | Hide links to private notes in visible notes. |
| `import.batch_ids` | `off` | on, off | neutral | Tag each imported item with its import batch. |
| `tiles.overlay_max` | `1000` | a whole number from 0 to 100,000 | neutral | Most items in the overlay beside the built tiles. |
| `trace.enabled` | `on` | on, off | neutral | Keep the question trace. |
| `trace.parents_per_level` | `8` | a whole number from 1 to 32 | neutral | Parents shown per level in the trace. |
| `agents.<name>.lens` | `none` | a lens name, or none | narrows | A lens that narrows what this agent is shown. |
| `agents.<name>.memory` | `on` | on, off | neutral | Path memory for this agent (overrides memory.enabled). |

`badges.words.*` are the five words the brief uses for the badges (the wording is Mani's pick, section 19
of the spec). The bench runner forces `memory.enabled = off`, and the run's date into `lifecycle.as_of`
(`settings.bench_forced(as_of)`).

`$EDGEWISE_PATH` picks how `path` searches. It is read when a walker opens and is not a setting: unset or `native`, Relate's own `ALL SHORTEST` wherever it gives the same path, and Edgewise's level-by-level search elsewhere; `levels`, the level-by-level search for every call. Any other value refuses the open ([docs/relate.md](relate.md#shortest-paths-inside-the-region)).

`$EDGEWISE_REGION` picks how a region is walked. It is read on each walk and is not a setting: unset or `native`, inside Relate in one statement (`ALL SHORTEST` where it gives the same members, otherwise a `reduce` over the levels), and Edgewise's level-by-level search past the caps or when a row fails a check; `levels`, the level-by-level search for every walk. Any other value refuses every region ([docs/relate.md](relate.md#regions-walked-by-relate-where-it-is-exact)).

## In code

```python
from edgewise import settings

s = settings.load(home=home, flags={"tags.inline": "on"})  # raises SettingsError / WideningRefused
s.get("badges.weight")  # 0.5
s.source("badges.weight")  # Source(layer="default")
s.for_agent("product").memory  # the agent's own switch, else the global one
settings.check(home=home)  # a report of every problem, never raises
settings.change({"badges.weight": "0.7"}, home=home)  # atomic write; widening needs widen=True
```
