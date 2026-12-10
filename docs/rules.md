# The rules file

One small file says what Edgewise imports, who sees what, and which items are outdated, preferred or
renamed. You write one line per decision. You never mark ten thousand notes by hand, and you undo a decision
by deleting its line.

```rules
# Everything below is one line each, and any line can go.
exclude folder ".obsidian/**"
private folder "Leadership/**"
agent claude sees folder "Work/**" except folder "Work/Clients/**"
outdated folder "archive/2024/**"
badge truth id Doc:runbooks/export.md
```

This guide covers the language: what each line means and how to write it. `edgewise rules check`, `preview`
and `apply` (which run the file) are covered where they are mentioned; this page is about the file itself.

- [Where the file lives](#where-the-file-lives)
- [The rules of writing it](#the-rules-of-writing-it)
- [Selectors: how a line says which items](#selectors-how-a-line-says-which-items)
- [Statements, with an example for each](#statements-with-an-example-for-each)
- [Safety: what the file refuses to do quietly](#safety-what-the-file-refuses-to-do-quietly)
- [Checking your file](#checking-your-file)
- [Reference](#reference)
- [Using the parser from code](#using-the-parser-from-code)

## Where the file lives

| File | Whose | What it may do |
|---|---|---|
| `<home>/rules/<store id>.rules` | yours | everything |
| `edgewise.rules` at the root of an imported folder | the folder's | narrowing lines take effect; the rest wait for you |

The folder's own file travels with the folder, so a team's habits come along when you import it. Anyone who can
write into a folder can write that file, so it is never allowed to widen on its own. A line there that
**takes access or rank away** (`exclude`, `private`, `outdated`, `redirect`, `expires`, `badge draft`,
`badge decision`, `tag`, `alias`, `same`, `conflict`) works at once. A line that could **give access or raise
rank** (`agent ... sees`, `limits`, `lens`, `memory`, `keep`, `badge truth`, `badge verified`, `unbadge`, `untag`,
`pin`, `kind`, `shortcut`) is listed by `rules preview` as waiting. It works only after you adopt it with
`edgewise rules adopt`, which copies it into your file and records that you did.

A rules file is never shown to an agent, exported or served. It may name things a region hides (`private folder
"Leadership/**"` names the folder), so it stays in your home.

## The rules of writing it

- **One statement per line.** A line holds one statement, a comment, or nothing.
- **`#` starts a comment**, to the end of the line. A `#` inside a quoted string is just text.
- **Keywords are lower case.** Names such as `Doc` or `IN_PROJECT` are written exactly as your schema spells them.
- **There is no `or`.** Two lines with the same head are a union: two `lens q4 ...` lines make one lens, and two
  `agent claude sees ...` lines add up. That keeps every line readable on its own and every receipt exact.
- **Lines run top to bottom.** Where two lines disagree about one item, the later line wins. A selector can use
  tags and badges that earlier lines set, never later ones, so there are no loops.
- **Dates are `YYYY-MM-DD`, in UTC.** A date that is not on the calendar (`2026-02-30`) is an error.
- **Strings are in double quotes.** Inside one, write `\"` for a quote and `\\` for a backslash. Nothing else
  follows a backslash. Paths use `/`.
- **Ids are `Label:key`**, like `Doc:runbooks/export.md`, or a bare key that names exactly one item. If a key has
  a space or a `#`, put the whole id in quotes: `id "Doc:Work/Q4 plan.md"`.
- **Spacing does not matter.** Extra spaces and tabs are ignored. The canonical form (single spaces, double
  quotes, one line out for every line in) keeps every line where it is, so line numbers in errors and receipts
  never move.
- **Hidden characters are refused**: zero-width characters, direction overrides and (outside quotes)
  non-breaking spaces. They
  could make a line read one way and mean another, so the checker names the character and its column.

## Selectors: how a line says which items

Most statements end in a **selector expression**: one selector, or several joined by `and` and `and not`.

```rules
outdated label Doc and updated before 2025-01-01
outdated where status = "closed" and tag migrated
agent claude sees label Doc and not tag secret
```

`and` keeps only items that match both sides. `and not` removes the items that match the next selector. The
first selector can never be negated (start with `all` if you need a base: `all and not tag secret`).

| Selector | Matches | Example |
|---|---|---|
| `all` | every item | `agent claude sees all` |
| `folder "glob"` | notes whose path matches; `*` stays inside one folder, `**` crosses folders; case-sensitive, `/` separators | `folder "Work/**"` |
| `tag t` | items with tag `t` or `t/...` (so `tag area` also matches `area/q4`) | `tag area/q4` |
| `project KEY` | items linked to that project | `project LDR` |
| `label L` | items of that label | `label Ticket` |
| `badge b` | items whose badge is `b` (`truth`, `verified`, `draft`, `decision`) | `badge truth` |
| `id X` | one item | `id Doc:runbooks/export.md` |
| `ids from "file"` | the ids listed one per line in a file under `<home>/rules/` | `ids from "stale.txt"` |
| `import BATCH` | everything one import run wrote (the importer prints the batch id) | `import 2026-11-30T09-12-44Z` |
| `date ...`, `created ...`, `updated ...`, `decided ...` | items whose date is in a range | `updated before 2025-01-01` |
| `where prop op value` | items whose property compares true | `where status = "closed"` |

Dates take three forms: `before DATE`, `after DATE`, and `from DATE to DATE` (both ends included).

```rules
outdated created before 2024-01-01
outdated updated from 2025-01-01 to 2025-06-30
```

A selector can name items by project, by a list in a file, or by the import that wrote them:

```rules
private project LDR
outdated ids from "stale.txt"
outdated import 2026-11-30T09-12-44Z
keep id "Doc:Work/Q4 plan.md"
```

`where` compares a property with a value. The operators are `=`, `!=`, `<`, `<=`, `>`, `>=`, `contains` (a
case-insensitive whole-word match in text) and `in` (the value is one of a list). Values are a quoted string, a
number or a date, and a list is `["a", "b"]`. Put a space on each side of the operator.

```rules
outdated where status in ["closed", "wontfix"]
keep where points >= 8
outdated where body contains "deprecated"
```

A folder pattern without a `*` matches only an item with exactly that path. `private folder "Leadership"` hides
nothing inside the folder; you want `"Leadership/**"`. The checker warns about it.

**A rule only sees what the region sees.** Each agent's region evaluates a line over the properties, links and
members it can see. `where body contains "layoff"` matches nothing in a region that hides `body`, and
`project LDR` matches nothing where that project is not a member, so a rule can never leak what a region hides.
`rules check` tells you where a line does nothing for that reason.

## Statements, with an example for each

### Import: what enters the store

**`exclude selector [floor]`**: matching files are never opened, hashed or stored. Only a count is logged.

```rules
exclude folder ".obsidian/**"
```

A `floor` line is a deny floor. Nothing removes it except `edgewise rules apply --lift "<folder>"`, one folder
at a time, so a slip in the file cannot open a folder you meant to keep closed.

```rules
exclude folder "Personal/**" floor
exclude folder "Finances/**" floor
```

**`private selector`**: the items are imported and you see them, but every agent's region leaves them out. A
public link refuses to show one.

```rules
private folder "Leadership/**"
private tag confidential
```

**`kind selector is Label`**: files the matching notes under that label instead of `Doc`. The label must exist
in your schema.

```rules
kind folder "decisions/**" is Decision
```

### Access: which agent sees what

**`agent NAME sees [private] expression [except expression]`**: gives an agent a region. Lines for one agent add
up. `except` subtracts. Writing `private` lets the agent see what a `private` line with the same selector would
hide.

```rules
agent claude sees folder "Work/**" except folder "Work/Clients/**"
agent claude-code sees label Ticket
agent claude-code sees label Commit
agent claude sees private folder "Leadership/**"
```

**`agent NAME limits ...`**: sets the agent's budget for a question. The limits are `hops`, `items`, `chars`
and `per-call`, in any order, each at most once. Without a line, an agent gets 8 hops, 25 items, 12,000
characters and 10 per call.

```rules
agent claude limits hops 8 items 25 chars 12000 per-call 10
```

### Lifecycle: what is old, what replaced it, what expires

**`outdated expression [replaced-by ID] [on DATE]`**: marks items outdated, and optionally names what replaced
them and from when. This is the ten-thousand-note case in one line, with nothing marked by hand:

```rules
outdated import 2026-11-30T09-12-44Z
outdated folder "archive/2024/**"
outdated label Doc and updated before 2025-01-01
outdated folder "runbooks/v1/**" replaced-by Doc:runbooks/export.md on 2026-11-03
```

**`redirect ID to ID [on DATE]`**: one item is replaced by another. Redirects chain: if `v1` goes to `v2` and
`v2` goes to `v3`, a question that lands on `v1` ends at `v3`. A loop is an error.

```rules
redirect Doc:specs/auth-v1.md to Doc:specs/auth-v2.md on 2026-10-12
redirect Doc:specs/auth-v2.md to Doc:specs/auth-v3.md on 2026-11-20
```

**`redirect along TYPE`**: for every stored link `a -TYPE-> b`, `b` is replaced by `a`.

```rules
redirect along SUPERSEDES
```

**`expires expression on DATE`**: from that day the items count as outdated.

```rules
expires tag q3-plan on 2026-10-01
```

**`keep expression`**: the rescue. Items it matches are live, whatever the `outdated` and `expires` lines
**above** it say. Lines run in order and the last matching line wins, so put `keep` below the lines it rescues
from. Giving `outdated` and `keep` the same selector is reported: the earlier line could never do anything.

```rules
keep id Doc:archive/2024/postmortem-index.md
```

### Badges and tags

**`badge NAME expression`** and **`unbadge NAME expression`**: `truth` is the source of truth for its topic,
`verified` was checked by a person, `draft` is not settled (it ranks below its peers), and `decision` marks a
decision written as a note. `truth`, `verified` and `draft` are one field, so an item has one of them.

```rules
badge truth id Doc:runbooks/export.md
badge draft folder "drafts/**"
badge decision folder "adr/**"
unbadge draft id Doc:drafts/ready.md
```

**`tag TAG expression`** and **`untag TAG expression`**: free lower-case labels, with `/` for nesting
(`area/q4`). They drive other lines (`tag q4` as a selector) and are not shown to agents.

```rules
tag customer-facing folder "help-center/**"
untag customer-facing id Doc:help-center/internal.md
```

### Names

**`alias "Name" is ID`**: a question that says "Bob" finds `Person:rchen`. An exact key beats a title, which
beats an alias.

```rules
alias "Bob" is Person:rchen
```

**`same ID as ID`**: one thing stored twice. In a region that sees both, the first is folded into the second.

```rules
same Person:robert.chen as Person:rchen
```

### Views

**`pin ID for "topic words"`**: when a question contains every topic word, the brief leads with this item. Use
`"tag:q4"` to pin by tag. One pin applies per brief, the most specific first.

```rules
pin Doc:runbooks/export.md for "csv export"
pin Doc:planning/q4.md for "tag:area/q4"
```

**`lens NAME expression`**: a named filter. Lines with one name are a union. Give it to an agent with
`agent NAME lens NAME`. A lens is a filter, not a lock: scopes bound access, a lens only narrows what an
agent is shown.

```rules
lens decisions label Decision
lens decisions badge decision
lens q4 date from 2026-10-01 to 2026-12-31
agent claude lens decisions
```

**`agent NAME memory on|off`**: whether an agent's path memory is kept.

```rules
agent gemini memory off
```

**`conflict ID and ID`**: two items that disagree. The brief shows the pair when it mentions either, while both
are live. Resolve one by outdating a side.

```rules
conflict Doc:pricing/eu.md and Doc:pricing/global.md
```

### Shortcuts

**`shortcut NAME Label step...`**: a path the brief may walk in one line. A step is `-TYPE->` to follow a link
out or `<-TYPE-` to follow one in, then the label it reaches.

```rules
shortcut person-tickets Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket
```

## Safety: what the file refuses to do quietly

**`all` needs a promise.** `outdated all`, `private all`, `exclude all` and `expires all` reach every item and
are hard to undo, so each is an error unless the line ends with `# yes, all`:

```rules
outdated all  # yes, all
```

**Widening needs your step.** Narrowing (hiding, excluding, outdating) applies at once. Anything that gives an
agent more is refused until you apply with `--widen` after reading the per-region counts in `rules preview`:
a new or broader `sees` line, a removed `private` or `exclude` line, a removed tag that a rule denies by, a
raised limit. Removing a `floor` line is refused even with `--widen`; use `--lift` for that folder.

The checker's test for "broader" is deliberately simple. A `sees` line counts as no broader only when it still
requires every selector of an existing line for that agent, still subtracts everything that line subtracts,
and does not add `private`. Anything else is called widening, so you may be asked to confirm a line that is
narrower in effect, never the other way round.

**Folder files wait.** Lines of a folder's own `edgewise.rules` that could give access or raise rank are
reported as `held` and do nothing until adopted (see [above](#where-the-file-lives)).

**Selectors cannot leave the vault.** `folder "/etc/**"`, `folder "../x"`, backslashes and `ids from "../x"` are
errors.

**Undo is deleting the line.** Apply again and the items fall back to whatever the next source says. History
keeps both applies.

## How a line is evaluated

Access lines (`private`, `agent ... sees`) are the owner's policy, so they run over the whole store as you see
it. Everything else (lifecycle, badges, tags, names, views, shortcuts) runs **once per region**, over that
region's members and only the labels, links and properties its scope shows. Hidden data never shapes what an
agent sees: not the items it gets, not how many, not an error, and not how long the answer takes.

```rules
outdated where body contains "deprecated"
outdated project LDR
redirect along SUPERSEDES
```

In a region whose scope hides `Ticket.body`, the first line matches nothing there. In a region without
`Project:LDR`, the second matches nothing. The third follows only `SUPERSEDES` links whose two ends are both in
the region and whose type the scope shows. Each line still works fully in the regions that show what it reads.

What the selectors read, exactly:

- **Names in two spellings are one name.** A folder glob, a key, an id, a project key and a quoted value are
  compared in the composed Unicode form (NFC) on both sides. `folder "Work/café/**"` matches a note whose path
  macOS stored decomposed. `contains` also folds case and compatibility forms and compares whole words, so
  `contains "export job"` matches "Export-job queue" and not "exporter".
- **Globs** match the stored key, case-sensitive, with `/` as the separator. `*` stays inside one folder, `?`
  is one character, `**` is any number of whole folders, and a pattern ending in `/` means everything below
  it. Brackets are ordinary characters. A pattern is matched in time linear in the path, however many stars
  it holds.
- **`date`** is the first date the region shows in the order `updated`, `decided_at`, `at`, `created`. A date
  the scope hides is skipped, never read. `before` and `after` are strict; `from ... to ...` includes both ends.
- **`project KEY`** reads `IN_PROJECT` links the region shows to `Project:KEY`, which must be a member.
- **A bare key** (`id ATL-1`) must name exactly one member. If it names none or two, the line matches nothing
  in that region, and only members are counted, so the answer is the same whatever is hidden.
- **`tag` and `badge`** read the tags and badges in force, including those set by lines above, never below.

```rules
tag migrated folder "Archive/**"
outdated tag migrated and created before 2026-01-01
badge draft tag migrated
```

The lines run in order: folder files first, then the home file. A line in a folder's own file runs only when it
narrows (`outdated`, redirects, `expires`, `private`, `exclude`, the `draft` and `decision` badges, tags,
aliases, `same`, conflicts). The rest wait until you adopt them.

Every line becomes facts about members, tagged with the rules digest and its line number, and the resolver
ranks them as usual: your own marks outrank the file, the file outranks notes. A fact about an item outside the
region, or one that is not well formed, is dropped before it can count. If the text in force stops parsing (a
newer parser, a damaged file), no view is computed until you apply again: the walker fails closed, it never
guesses.

## From `sees` lines to scope files

Each agent's `sees` and `limits` lines compile into an ordinary scope file, `<home>/scopes/rules/AGENT.toml`,
plus one key, `[region.select]`. The same text always compiles to the same bytes.

```rules
agent claude sees folder "Work/**" except folder "Work/Clients/**"
agent claude sees label Ticket and project ATL except folder "Work/Clients/**"
agent claude limits hops 6 chars 9000
```

compiles to:

```toml
id = "claude"
description = "Compiled from rules lines 1 to 3. Do not edit; edit the rules file."
labels = ["Ticket", "Doc"]

[relationships]
BLOCKS = "both"
RELATES_TO = "both"
DUPLICATES = "both"
REFERENCES = "both"

[limits]
max_hops_per_session = 6
max_items_per_session = 25
max_chars_per_session = 9000
max_items_per_call = 10

[region.select]
any = ['folder "Work/**"', 'label Ticket and project ATL']
except = ['folder "Work/Clients/**"']
```

- **Labels** are the ones the lines can match: a `label`, `id`, `folder` or `project` term confines a line, and a
  line with none of them allows every label. **Relationships** are every link type between two allowed labels,
  both ways. **Limits** start from 8 hops, 25 items, 12,000 characters and 10 per call, and each `limits` line
  overrides them in order.
- **Members** are the items of the allowed labels that match an `any` line and no `except`, minus every fence the
  region does not lift (below).
  An `except` that every line shares is written once; otherwise each line keeps its own.
- **`private` lines become fences.** A fence is a wall in every region, hand-written scopes too, unless an
  `agent ... sees private` line names the same selector (that line's selector goes in the scope's
  `private = [...]` list). A fenced item is never a member and never a step: a region with a start walks
  as if the item were absent, so what it reaches only through a fenced item stays out too, and a depth
  counts the steps around it. A fence only ever takes members away. A lift is per region and means one thing
  to every reader of that region: the stored region, the walker, the tiles, a link's view, the owner's view
  and an export all show a lifted item for it, and every other region on the same store keeps the wall
  (`region.fences_for`, tested in `tests/test_lifted_fences.py`). Two places are stricter on purpose: the
  owner's view shows a region whose scope it no longer knows without any lift (no lift is trusted without
  its scope), and a public link is refused if it would show any fenced item, lifted or not
  (`hosted.check_public`).

```rules
private folder "Leadership/**"
agent claude sees label Doc
agent product sees private folder "Leadership/**"
```

Here `claude` sees no note under `Leadership/`, and `product` sees exactly those notes.

**What `sees` cannot say.** A selector picks items by what they are, not by what they link to. A hand-written
scope that starts at projects and walks `FIXES` to commits, or `CITES` to docs, has no `sees` equivalent. On
the demo store, `gemini` and `contractor` (a project and its docs) compile to identical members. For `claude-code`
and the other walking scopes, the rules file matches the projects and their `IN_PROJECT` items exactly, and the
items reached through other links stay with the hand-written scope. Keep those scopes as files; they keep
working.

## Preview, apply, adopt (and undo, which has no command yet)

```mermaid
flowchart LR
    E[edit the file] --> P["rules preview<br/>(writes nothing)"]
    P --> W{widens?}
    W -- no --> A["rules apply"]
    W -- yes --> C["read the diff,<br/>rules apply --widen"]
    A --> R["region refresh<br/>(when fences or scopes changed)"]
    C --> R
```

- **Preview** evaluates the new text against the text in force and writes nothing. For each region it lists the
  items newly outdated, those back to live, and badge changes. For each agent it gives the members gained and
  lost. It also lists the lines that widen and the lines that do nothing in some region, with the reason:

```text
rules 3f9a1c2b7d40: 2 lines added, 0 removed
  claude-code@af1dd51c2eda: 63 newly outdated, 0 back to live, 0 badge changes, 0 decision changes
  widens: home line 3: this line lets `reviewer` see more than before
  line 1 does nothing in region qa@af1dd51c2eda: it uses Ticket.body, which this region hides.
```

- **Apply** records the text through the lifecycle log as one owner `RULES` entry. Its receipt carries the counts
  per region, never the text. Fences are written first, then the scope files. Lifecycle lines take effect at the
  walker's next call; access changes take effect at `edgewise region refresh`. Applying the text already in
  force records nothing.
- **Widening needs your explicit step.** A text that widens is refused without `--widen`, and the refusal carries
  the preview. Widening includes a new or broader `sees` line, a removed `private`, `exclude` or deny-tag line,
  a raised limit, and an adopted folder line. Whatever the syntax says, any agent gaining even one item counts
  as widening, and so does a fenced item that would be released.
- **Undo** exists as a function, `lifecycle.compile.undo`, and has no command, route or UI step yet: nothing
  but code calls it. It applies the text that was in force before the last apply, as a new entry, so history
  keeps both. Undoing a narrowing line widens, so it needs `widen=True` like any other widening. Today, to go
  back, put the old text in your file (or delete the line) and run `rules apply` again.
- **Adopt** copies a folder file's held lines into your home file, under `# adopted from folder:PATH`. The
  folder's own file is left as it is. Adopting widens by definition, so you apply the result with `--widen`
  after reading its preview.

## Checking your file

`edgewise rules check` reads the file and writes nothing. Every problem names the line, the column, what is
wrong and how to fix it:

```text
error: line 1, column 10: `folderr` is not a selector. Fix: did you mean `folder`? the selectors are: all, folder "glob", ...
error: line 2, column 10: `outdated all` would reach every item in the store, and a slip here is hard to undo. Fix: if you mean it, end the line with `# yes, all`; otherwise name a folder, tag or label
error: line 3, column 5: the tag `Q4` has capital letters. Fix: write it as `q4`
error: line 5, column 1: the redirect lines form a loop: Doc:a -> Doc:b -> Doc:a. Fix: break the loop: an item cannot end up replaced by itself
error: line 7, column 1: this line conflicts with line 6: `keep` and `outdated` on the same items: the later line wins, so the earlier one does nothing. Fix: keep the one you mean and delete the other
error: line 8, column 24: 2026-02-30 is not a real calendar date. Fix: check the month (01-12) and the day of that month
error: line 9, column 25: `closed` is not a value: values are quoted strings, numbers or dates. Fix: put text in quotes: "closed"
warning: line 11, column 9: "Leadership" has no `*`, so it matches only an item with exactly that path. Fix: to match everything inside the folder write "Leadership/**"
```

There are three levels. An **error** stops `rules apply`. A **warning** lets it through, because the line is
probably not doing what you meant. A **held** line is in a folder's own file and waits for you.

What it catches, with the store's schema and your home's names when it has them:

| Problem | Example |
|---|---|
| a word that is not a statement, selector, badge, limit or operator | `outdated folderr "a"` |
| a name the schema does not have (label, link type, property) | `label Docs`, `redirect along SUPERSEDE`, `where titel = "x"` |
| a value that does not fit the property | `where points = "3"`, `where title > 3` |
| a tag no item has, or one set below the line that uses it | `tag migratd` |
| an agent or lens that does not exist | `agent claud sees all`, `agent claude lens decisons` |
| dates that are not real, or a range that runs backwards | `2026-02-30`, `from 2026-12-01 to 2026-01-01` |
| a line repeated, or two lines that contradict each other | `badge truth X` and `badge draft X`; `tag a X` and `untag a X` |
| an item replaced by itself, or a loop of redirects or `same` lines | `redirect A to B`, `redirect B to A` |
| `all` without `# yes, all` | `private all` |
| a path that leaves the vault | `folder "../x"` |
| a limit outside what a scope accepts | `hops 5000` |
| a shortcut step the schema's links do not allow | `Person <-MEMBER_OF- Project` |
| a line that widens without `--widen`, or a floor line removed without `--lift` | a new `agent claude sees all` |

## Reference

**Names.** Agent, lens and shortcut names are lower case: a letter, then letters, digits and `-` (at most 64
characters). Tags are lower case: a letter, then letters, digits, `/`, `_` and `-` (at most 128). Labels, link
types and properties are as your schema spells them: letters, digits and `_`, starting with a letter.

**Limits.** A file may hold up to 100,000 lines of up to 8,192 characters, and 4,000,000 characters in all. A
quoted string holds up to 4,096 characters, an id up to 1,024. The checker stops listing after 200 problems and
says how many more there are, so a broken file costs a screen, not a scroll.

**Statements at a glance.**

```text
exclude SEL [floor]            private SEL                   kind SEL is Label
agent A sees [private] EXPR [except EXPR]                    agent A limits (hops|items|chars|per-call) N ...
outdated EXPR [replaced-by ID] [on DATE]                     redirect ID to ID [on DATE]
redirect along TYPE            expires EXPR on DATE          keep EXPR
badge B EXPR                   unbadge B EXPR                tag T EXPR            untag T EXPR
alias "Name" is ID             same ID as ID
pin ID for "words"             lens NAME EXPR                agent A lens NAME     agent A memory on|off
conflict ID and ID             shortcut NAME Label (-TYPE-> Label | <-TYPE- Label)...
```

`SEL` is one selector, `EXPR` is `SEL {and [not] SEL}`.

**Two things the grammar adds to what you would guess.** An id or project key may be written in quotes when it
holds a space or a `#`. A shortcut step may be spaced (`- MEMBER_OF ->`). Neither changes any line that
worked before.

## Using the parser from code

```python
from edgewise.lifecycle import rules

program = rules.parse(text)  # raises RulesError listing every problem
result = rules.parse_partial(text)  # keeps the good lines, lists the problems
checked = rules.check(program, rules.CheckOptions(schema=schema, known_tags=tags, previous=in_force))
for d in checked.diagnostics:  # severity, code, line, col, end_col, message, fix
    print(d)
text = rules.format_program(program)  # canonical text, one output line per input line
rules.widening(in_force, program)  # what applying this file would widen
```

The syntax tree is made of frozen dataclasses. Every node has a `span` (line, column, end column) that is left
out of equality, so `parse(a) == parse(b)` asks whether two files mean the same. `select(expr, region)` is the
set algebra of a selector expression over whatever object answers `match(selector)`.

The part that applies the rules:

```python
from edgewise.lifecycle import compile, rules, select

facts = rules.evaluate(applied, region, facts_by_member, as_of)  # the resolver calls this per region
scopes = compile.compile_scopes(files, schema)  # agent -> CompiledRules (.text is the file)
members = compile.members_for(store, files, "claude", facts=compile.owner_facts(store, home))
pv = compile.preview(store, home, files, scopes=stored_scopes)  # writes nothing; pv.report() for people
done = compile.apply(store, home, files, widen=False)  # raises compile.Widens(preview) on widening
compile.undo(store, home, widen=True)  # back to the text before the last apply
files = compile.adopt(files, "folder:Work")  # held folder lines into the home file
```
