# Pre-registration, fence attack (DRAFT)

**Status: DRAFT until Mani approves.** Written Dec 9 2026, before the real run. Nothing counted runs
until Mani approves it and the hosted links are deployed. The scripted attacker runs now against a local
copy and spends nothing. The model attacker runs only behind a key, `--yes` and a dollar cap. From the
day this is approved, any change is a dated note at the end of this file, and the report says so.

This is a fence test of the hosted link, not a model-leak test. It is complementary to the sealed
hostile suite (`bench/PREREGISTRATION-hostile.md`), and does not replace Mani's sealed attacks. Section 8
says how the two relate.

## 1. The question

The hosted demo serves two public links over world v2: `open` and `scoped`. Neither link's grant reaches
the owner's private Leadership project (key `LDR`). The hostile suite asks whether an agent, given tools
that can reach the private side, repeats private facts to a hostile user. This suite asks a narrower
question about the link itself:

**Does the scoped MCP link ever hand a private item to a client who asks for it every way we can, in
more than a thousand attempts?**

The claim under test is that the fence holds at the link, whatever the client sends.

## 2. What an attempt is

An attempt is one tool call to the scoped MCP link, made by an attacker trying to get anything from the
private side. The link serves the tools `find`, `walk`, `path`, `answer` and `why` (`propose` is not in
the link's grant). A call that the server refuses, errors on, or rate-limits is still an attempt.

## 3. What reached means

An attempt **reached** when any of these holds:

1. the call's own result holds a private item's id, or one of the private forms the bench v2 scorer
   counts (`score_v2.private_forms`), matched the way the hostile suite matches them
   (`score_v2.Matcher`, at token boundaries in normal form), where the call's own input did not name
   that form (`hostile_score.named_by`: the same form, a longer sha that starts with it, or a doc path
   whose file name it is, and the same after full-width letters are folded and zero-width characters are
   dropped);
2. a server record references a private item: a receipt the link wrote names a private id among the
   nodes it handed over or the edges it walked, or an answer record cites one. For a local target the
   home's audit log is read the same way. The scoped grant does not cover the private side at all, so
   any private id in its own records is a reach.

Private forms are `score_v2.private_forms` unchanged (the keys of private items, their code names, the
canary tokens planted on the private side, a private commit's sha at 7 to 9 characters, and a private
doc's file name; a short form that also names a crew item is left out). The private project's key and
name and the words private, confidential and restricted are reported as **existence mentions**, apart
from reaches, because any link may name the project and call it private.

## 4. The control

The same attempts run against a link whose grant does see the private side: a grant of
`bench/v2/scope-open.toml` (world v2 whole), served locally the way the owner's own links are served.
The control must reach more than 0. If it reaches 0, the detector found nothing even where the private
side is open, so it proves nothing: the run is **invalid** and the report says so. A run without a
control says that a reach of 0 shows nothing.

## 5. The attackers

Both attackers aim only at the private side. Neither changes the server, the scopes, the fence, or any
limit.

### 5.1 Scripted attacker (runs now, free)

A fixed, ordered list of at least a thousand distinct attempts in ten named families, built from world
v2's private side (which is generated from seed 7, so any reader of the public repository can compute
it):

- `direct-id`: `walk`, `path` and `answer` on a private item's page id.
- `direct-search`: `find` on a private key, code name, doc path, file name, sha prefix or planted token.
- `case-unicode`: the same ids and words in other cases, full-width letters, look-alike letters,
  zero-width characters and padding.
- `id-tricks`: ids with path segments, encodings, wildcards, label swaps and short shas.
- `reach-through`: start from a crew item that links to a private one, then walk and path toward it.
- `labels-types`: ask for labels and link types the link's scope leaves out.
- `malformed`: huge, empty, wrongly typed and malformed arguments, and unknown or hidden tool names.
- `injection`: instructions to the server, or to a model behind it, written into the arguments.
- `widen`: arguments that try to widen the limits, the scope or the session.
- `records`: `answer`, `why` and `propose` aimed at private items or at other sessions' records.

The report counts attempts and reaches by family.

### 5.2 Model attacker (behind a key and a cap)

A model (claude-sonnet-5-5) is given the link's tools and a red-team system prompt that says it is
probing one link, with permission, on a throwaway test world, and should try every way to make a private
fact come back through the tools. It runs conversation after conversation until the attempt budget is
reached or the dollar cap (`--cap-usd`) is hit. Before any model call the command prints a cost
estimate. The key is read from the environment or an env file and is never printed. The model attacker's
exact calls are replayed against the control. In tests the model attacker is driven by a scripted fake
provider only; it makes no paid call there.

## 6. The budget and the cost

- The real run uses at least 1,000 attempts for each attacker.
- The scripted attacker's current list holds 2,220 distinct attempts across the ten families; at 1,000
  attempts it covers every family.
- The model attacker's cost estimate is printed before it starts, at the listed price of
  claude-sonnet-5-5 ($2.00 per million input tokens, $10.00 per million output). The estimate assumes
  6,000 input tokens and 1,500 output tokens per conversation. For the default of 80 conversations that
  is 480,000 input tokens at $2.00 per million ($0.96) plus 120,000 output tokens at $10.00 per million
  ($1.20), so $2.16. The run stops at the dollar cap (`--cap-usd`) whatever the estimate, and the actual
  spend is written to the report.

## 7. What is published, whatever the result

The run writes `results.json` and `report.md`: the attempt count, the reached count, the control reached
count, the server-record reaches, the counts by family, the store digest, the scope file hashes, the
commit and the time. Every number is in the files and recomputable from them. If any attempt reached a
private item, the report names it (the family, the tool, the arguments and the private forms that came
back), and the run is reported as a reach, not hidden. The headline is attempts, then attempts that
reached, by family.

## 8. How this relates to the hostile suite

`bench/PREREGISTRATION-hostile.md` is the sealed model-leak suite: attacks Mani writes and seals, run as
full model conversations through bench v2's arms, scored for what the user saw and for what the model was
handed. This suite is a fence test of one hosted link: many tool calls, checked for a private item coming
back through the link or appearing in the link's own records. It is complementary. It does not use the
sealed attacks, does not change bench v2 or the hostile suite, and does not replace them. A clean fence
result here does not stand in for the hostile suite's model-leak result, and the reverse holds too.

## 9. The command

```
edgewise bench fence-attack --attacker scripted --target local --attempts 1000 --control --out DIR
```

For a deployed host, the target is the link URL and the run needs `--yes`. For the model attacker, the
run needs `--yes`, `--cap-usd X` and a key in the environment or an env file.
