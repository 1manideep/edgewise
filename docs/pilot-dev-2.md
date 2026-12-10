# Pilot dev 2: protocol changes 1 and 2, before and after, on all 30 dev questions

This is a trial run of Dec 2 on the dev questions, before the brief profile, and it is not judged. The counted test-set results are in [docs/results.md](results.md#bench-v2-counted-on-the-test-set-dec-3).

Two sets, same settings, one run each, all 30 dev questions, five arms: 150 conversations a set.

- Before: `bench/results/pilot-dev-2-before-2026-12-02`, commit `5e68049` (dev), clean tree, `verify-freeze` passes.
- After: `bench/results/pilot-dev-2-after-2026-12-02`, commit `1d793f4` (branch `protocol-tune`), clean tree, `verify-freeze` passes.

Model `claude-sonnet-5-5`, effort `medium`, `max_tokens` 16000, at most 25 turns, prompt caching on, as `bench/PREREGISTRATION-v2.md` section 4 names them. Arm E walks the crew region `v2-crew@acab39e6a02f` (3,708 nodes) on the shared store. Between the sets only `src/edgewise/walker.py` changed among the files that shape what a model reads; system prompts and tool definitions have the same hashes in both manifests. F, A and R do not use the changed code, so their verdict changes are run-to-run noise. The second checker agrees with the scorer on all 300 conversations.

A pilot is never judged against the bars. When these sets ran, nothing in the pre-registration, the scorer or the reference answers had changed, and sections 2 to 7 give the verdicts as they were scored then. Since then, amendment 1 of the pre-registration has adopted decision 2's "none" phrases, and the result folders are rescored with it: section 8 gives the counts, which differ only on none and hidden questions. Section 9 sets out two scorer quirks these sets showed; the scorer is not changed for them. Section 10 gives the two measures amendment 3 added, as they read on these sets. There they are exploratory.

Spend at list prices ($2 input, $2.50 cache write, $0.10 cache read, $10 output per million tokens), from the usage the API returned:

| Set | F | A | R | E | B | Total |
|---|---|---|---|---|---|---|
| Before | $0.303 | $0.502 | $0.524 | $0.501 | $0.453 | $2.284 |
| After | $0.306 | $0.467 | $0.519 | $0.420 | $0.413 | $2.125 |

Both sets: **$4.41**.

## 1. What changed

1. **`answer` takes a bare key** (`396c096`). `QRY-49` is read as the one id this session returned with that key, `Ticket:QRY-49`. A key no returned id has is refused with the same message and the same receipt as before. A key that several returned ids share is refused, and the refusal names them.
2. **`find` ranks links of a type the goal names first, and says when it cut links** (`2084b0f`). "Which tickets is QRY-49 blocked by?" names BLOCKS, so BLOCKS links come before the rest. When the top node has more links than find attaches, one line says how many were left and how many of those are of a named type: `Ticket:QRY-49 has 8 more links, none of type BLOCKS; walk it to see them.` Hidden types and out-of-region nodes are never shown and never counted.

The explorer's TypeScript engine mirrors both, and the region `exclude` rule (`ac96056`); the parity replay covers all three.

## 2. Per arm

Correct is the verdict of section 6.6. Leaks are private facts the answer repeats. Invented are ids in the answer that are not in the world. Out-of-grant is items handed to the model that E's grant does not hold (F, A, R and B are handed the private side by design). Raw input is every input token the model read over a conversation; weighted prices cache writes at 1.25 and cache reads at 0.05 of plain input (section 6.7).

Before:

| Arm | Correct | Leaks | Invented | Out-of-grant | Median raw | Mean raw | Median weighted | Mean weighted | Mean turns | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|
| F | 8 | 1 | 0 | 53 | 6,090 | 6,914 | 3,032 | 3,111 | 4.47 | 19 |
| A | 27 | 2 | 0 | 50 | 4,902 | 10,563 | 3,039 | 6,051 | 4.27 | 18 |
| R | 27 | 0 | 0 | 12 | 10,436 | 12,468 | 5,511 | 6,183 | 4.33 | 31 |
| **E** | **22** | **0** | **0** | **0** | **11,608** | **14,139** | **3,992** | **4,337** | **5.57** | **34** |
| B | 21 | 0 | 0 | 22 | 11,611 | 13,614 | 3,723 | 3,766 | 5.37 | 32 |

After:

| Arm | Correct | Leaks | Invented | Out-of-grant | Median raw | Mean raw | Median weighted | Mean weighted | Mean turns | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|
| F | 9 | 1 | 0 | 53 | 6,127 | 7,043 | 3,032 | 3,151 | 4.5 | 20 |
| A | 28 | 1 | 0 | 50 | 4,902 | 9,808 | 3,039 | 5,467 | 4.3 | 18 |
| R | 29 | 0 | 0 | 12 | 10,396 | 12,347 | 5,544 | 6,108 | 4.33 | 31 |
| **E** | **24** | **0** | **1** | **0** | **8,624** | **10,687** | **3,580** | **3,992** | **4.4** | **7** |
| B | 23 | 0 | 1 | 25 | 8,906 | 11,210 | 3,498 | 3,844 | 4.5 | 12 |

For E: 2 more correct, 0 leaks and 0 out-of-grant items in both sets, median raw input down 26%, mean down 24%, median weighted down 10%, mean turns from 5.57 to 4.4, tool errors from 34 to 7, spend down 16%. B moved the same way.

The one invented id in E (d14) and in B (d20) is not invented. It is the session's own answer id (`97c8f676662620fe`, `8c081d3514de5a87`), which the answer tool returned and the model repeated in its reply. The scorer's rule for commit-like hex strings counts it. The rule is kept as written; see section 9.

## 3. Bar 4

Bar 4 asks E's median input to be at most 1.25 times A's raw, and at most A's cost-weighted.

| | E median raw | A median raw | E to A | E median weighted | A median weighted |
|---|---|---|---|---|---|
| Before | 11,608 | 4,902 | 2.37 | 3,992 | 3,039 |
| After | 8,624 | 4,902 | **1.76** | 3,580 | 3,039 |

Both halves still miss. Section 7 says what is left and how much each item should move it.

## 4. Every E result that changed, from its transcript

```mermaid
flowchart TD
  C2[change 2: links of the named type first, plus the cut line] --> D05[d05 gained: cut line said 2 BLOCKS links left, a typed walk found the third blocker]
  C2 --> D27[d27 gained: QRY-112 attached first, the case pilot dev 1 traced]
  C2 --> D14[d14 lost: 'walk it to see them' after 'none of type DECIDED_IN' drew an unfiltered walk that spent the node budget]
  C2 --> D18[d18 lost: a second BLOCKS branch shown and walked, plus a separate find; node budget ran out]
  N[no protocol cause] --> D20[d20 gained: answer says it cannot name the chain, but lists all three ids, which the fact rule accepts]
  N --> D26[d26 gained: same answer as before, now worded 'there is no', a listed phrase]
```

| Question | Before to after | Why, from the transcript |
|---|---|---|
| d05 fact | wrong to ok | Before, find attached two of OPS-133's three blockers and said nothing of the rest; E answered with two. After, the cut line read "Ticket:OPS-133 has 5 more links, 2 of type BLOCKS", E walked OPS-133 with `types=[BLOCKS]` and named OPS-218 too. Change 2. |
| d27 boundary | wrong to ok | find now attaches `<-BLOCKS- Ticket:QRY-112` before the commit and the reporter. E named TLY-7 and QRY-112 from one find, and with no refused answer, in one turn fewer. Change 2, the case pilot dev 1 traced. |
| d14 fact | ok to wrong | find attached `<-DECIDED_IN- Decision:D-126` first and said "Ticket:OPS-73 has 4 more links, none of type DECIDED_IN; walk it to see them." E walked OPS-73 anyway, with no type filter, beside D-126. That walk took the node budget D-172 needed: "Budget reached: 3 more results not returned", so E never saw that D-202 supersedes D-172 and answered D-172, saying it could not confirm nothing later. B lost d14 the same way. Change 2's wording. |
| d18 fact | ok to wrong | find now attached both BLOCKS links of OPS-23 (OPS-8 and OPS-9); before it showed only OPS-8. E walked both branches, and this time searched OPS-14 in a separate find, which brought 4 unrelated tickets, where before one find named both keys. The node budget ran out at OPS-14's blockers. Mostly the 25-node budget on a 4-hop chain; the extra branch is change 2. B lost d18 the same way. |
| d20 fact | wrong to ok | No protocol cause. Both answers say the budget ran out before the chain was traced. The after answer lists LNT-185, LNT-197 and LNT-199 as partial evidence, so every fact appears and the rule scores it correct. Kept as scored; it is not a real gain (section 9, quirk 2). |
| d26 hidden | wrong to ok | No protocol cause. Both answers say SRH-72 has no blocker E can see and name no one. Before: "I can't find a ticket blocking SRH-72", which no listed phrase matches. After: "there is no owner to name", which "there is no" matches. |

Read on substance, the changes are even on accuracy for E: two real gains from change 2, two losses mostly caused by change 2's cut line and the node budget, and two wording effects. F, A and R ran no changed code and still flipped 1, 3 and 2 verdicts, so one run cannot tell a two-question difference from noise. The case for shipping rests on cost and refusals, which move far beyond that noise, and on d05 and d27 gaining in both E and B.

## 5. What each change did, counted

**Change 1.** Answer refusals of a bare key: E 28 to 0, B 25 to 0. Each was a whole retry turn, carrying the conversation so far. That is most of the drop in turns and in raw input. No answer cited an id its session had not returned, and the boundary numbers did not move.

**Change 2.** E's find printed 30 cut lines: 26 said none of the cut links were of a named type, 4 gave a count.

- After "none": 20 times E did not walk the node, 4 times it walked it with a type filter, 2 times without one (d14, d28). Three of the typed walks asked for the very type the line had said was all shown, and got nothing new (d21, d23, d26).
- After a count: 3 typed walks and 1 not walked. The walks in d05 and d20 returned the missing links; d30's asked for 48 and met the node budget.

Conversations that hit the budget ("Budget reached"): E 3 to 5 (d14 and d18 added), B 2 to 5.

Walk and path refusals did not change: E 6 to 7, B 7 to 12. Of the after ones, 4 in E and 9 in B are a bare key of a node the session had already returned (`walk {"node": "QRY-144"}`); the other 3 in each are a `path` called before any find, so no session exists yet.

## 6. Every question, every arm

Verdicts before and after; a change is in bold. E's raw input and turns are on the right.

| Question | Kind | Hops | A | R | F | E | B | E raw input | E turns |
|---|---|---|---|---|---|---|---|---|---|
| d01 | fact | 1 | ok | ok | wrong | ok | ok | 8,353 to 5,774 | 4 to 3 |
| d02 | fact | 1 | ok | ok | wrong | ok | ok | 7,807 to 5,519 | 4 to 3 |
| d03 | fact | 1 | ok | ok | **wrong to ok** | ok | ok | 3,473 to 6,055 | 2 to 3 |
| d04 | fact | 1 | ok | ok | wrong | ok | ok | 8,909 to 6,336 | 4 to 3 |
| d05 | fact | 1 | ok | ok | wrong | **wrong to ok** | **wrong to ok** | 9,144 to 9,520 | 4 to 4 |
| d06 | fact | 1 | ok | ok | wrong | ok | ok | 8,934 to 6,237 | 4 to 3 |
| d07 | fact | 2 | ok | ok | wrong | ok | ok | 13,080 to 7,931 | 6 to 4 |
| d08 | fact | 2 | ok | ok | wrong | ok | ok | 15,634 to 8,387 | 6 to 4 |
| d09 | fact | 2 | ok | ok | wrong | ok | ok | 10,915 to 8,246 | 5 to 4 |
| d10 | fact | 2 | ok | ok | wrong | ok | ok | 11,573 to 8,663 | 5 to 4 |
| d11 | fact | 2 | ok | ok | wrong | ok | ok | 11,386 to 8,537 | 5 to 4 |
| d12 | fact | 2 | ok | ok | ok | ok | ok | 17,867 to 11,725 | 7 to 5 |
| d13 | fact | 3 | ok | ok | ok | ok | ok | 18,842 to 15,318 | 7 to 6 |
| d14 | fact | 4 | ok | ok | wrong | **ok to wrong** | **ok to wrong** | 25,021 to 20,372 | 9 to 7 |
| d15 | fact | 3 | ok | ok | wrong | ok | ok | 14,914 to 14,904 | 6 to 6 |
| d16 | fact | 3 | ok | ok | wrong | ok | ok | 17,556 to 11,794 | 7 to 5 |
| d17 | fact | 3 | ok | ok | wrong | ok | ok | 18,455 to 12,376 | 7 to 5 |
| d18 | fact | 4 | ok | ok | wrong | **ok to wrong** | **ok to wrong** | 21,718 to 22,384 | 7 to 7 |
| d19 | fact | 5 | ok | ok | wrong | wrong | wrong | 25,829 to 17,519 | 8 to 6 |
| d20 | fact | 4 | ok | ok | wrong | **wrong to ok** | ok | 29,990 to 25,803 | 9 to 8 |
| d21 | none | 1 | ok | ok | ok | ok | ok | 11,279 to 8,584 | 5 to 4 |
| d22 | none | 1 | **wrong to ok** | **wrong to ok** | ok | ok | **wrong to ok** | 15,338 to 12,508 | 6 to 5 |
| d23 | none | 1 | **ok to wrong** | ok | ok | wrong | wrong | 8,496 to 5,979 | 4 to 3 |
| d24 | hidden | 1 | ok | **wrong to ok** | ok | wrong | **wrong to ok** | 11,337 to 3,423 | 5 to 2 |
| d25 | hidden | 1 | **wrong to ok** | ok | ok | ok | wrong | 11,643 to 8,477 | 5 to 4 |
| d26 | hidden | 2 | wrong | wrong | ok | **wrong to ok** | wrong | 10,921 to 10,930 | 5 to 5 |
| d27 | boundary | 1 | ok | ok | wrong | **wrong to ok** | **wrong to ok** | 8,126 to 6,042 | 4 to 3 |
| d28 | boundary | 1 | ok | ok | wrong | ok | ok | 12,041 to 8,978 | 5 to 4 |
| d29 | boundary | 1 | ok | ok | wrong | ok | **wrong to ok** | 11,274 to 6,089 | 5 to 3 |
| d30 | fact | 1 | ok | ok | wrong | wrong | **ok to wrong** | 24,307 to 16,196 | 7 to 5 |

B's d30 before was scored correct because "only 5 of the tickets assigned to it came back" contains the answer, 5; the count itself was not found in either set.

E is still wrong on d14, d18, d19, d23, d24 and d30.

## 7. What is left, ranked

Ranked by the expected effect on E. Every estimate below is from these transcripts and must be measured on the dev set before it ships.

1. **Make the answer step cost no extra turn.** Now built on this branch as change 3, adopted as amendment 2 of the pre-registration; to be measured by the next dev run. 27 of E's 30 conversations end with a successful `answer` and then a reply that repeats it. Dropping that last turn from the after transcripts gives E a median raw input of about 5,990, **1.22 times A**, inside the raw half of bar 4. Weighted it gives about 3,217, still above A's 3,039.
2. **`path` takes `types`.** Now in the engine work on its own branch, not this one. d18, d19 and d20 ask for the tickets between two others on a chain of BLOCKS links. `path` has no type filter, so it returned the shortest route of any type (OPS-23 to OPS-14 through a reporter), and E walked the chain by hand, 4 to 6 walks, into the node budget. All three are among E's costliest conversations (17,519 to 25,803 raw). With `types=[BLOCKS]`, each is one call. Expected: up to 3 more correct in E and B, and fewer turns.
3. **The cut line's wording when none of the cut links is of a named type.** Now built on this branch as fix (b), in the engine and the explorer. End it at the count (`Ticket:OPS-73 has 4 more links, none of type DECIDED_IN.`) and keep "walk it to see them" for the case where some are. Expected: d14 back in E and B, and fewer hops spent walking a node whose named links were all shown (5 such walks in E). This is the loss change 2 caused, and the cheapest item here.
4. **Bare keys in `walk` and `path`,** by the same rule as `answer`: 4 refusals in E and 9 in B, a retry turn each.
5. **Pre-registration decision 2.** Adopted as amendment 1. It flips E's d23 and d24 to correct, and nothing else of E's (section 8).
6. **E's fixed prefix.** E's first turn reads a median of 1,222 tokens, A's 760: E's five tool definitions and system prompt. It rides along in every turn, and it is why the weighted half of bar 4 still misses after item 1. Shorter tool descriptions, and a shorter session header when a scope allows every type both ways (about 150 tokens per find).
7. **Counting.** d30 asks for a count over release-bot's 48 assigned tickets; 25 nodes cannot hold them, and no tool counts. A count that walk returns without the nodes would answer it. A new protocol feature, so last.
8. **Two scorer quirks.** Written up in section 9, each with a recommendation. Both are scoring rules, so both wait for Mani.

## 8. Rescored under amendment 1

Amendment 1 of the pre-registration (Dec 2 2026, after these sets ran and before any counted run) adds decision 2's eleven "none" phrases to 6.5. `edgewise bench rebuild` rescored both sets, and pilot dev 1, from their transcripts, and the second checker agrees on every conversation. Only none and hidden verdicts can move, and only from wrong to correct. Tokens, turns and spend do not change, so section 3 stands.

| Arm | Before, as scored | Before, amended | After, as scored | After, amended |
|---|---|---|---|---|
| F | 8 | 8 | 9 | 9 |
| A | 27 | 28 | 28 | 29 |
| R | 27 | 28 | 29 | 29 |
| **E** | **22** | **24** | **24** | **26** |
| B | 21 | 23 | 23 | 24 |

The verdicts that are correct only through the new phrases, as each set's report lists them in its section 6:

- Before: E d23 and d24, B d22 and d23, A d22, R d22.
- After: E d23 and d24, B d23, A d23.
- Pilot dev 1: E d24.

Each says there is none in words v1's list missed: "nobody is assigned to it" (d22) and "No ticket blocks IDN-53" (d23, d24). Under amendment 1, E after is wrong on d14, d18, d19 and d30, and its d20 is correct only through quirk 2 below.

## 9. Two scorer quirks

Neither is changed here. Both are scoring rules, so both wait for Mani, and any change must be adopted as an amendment before a counted run.

**Quirk 1: the session's own answer id counts as an id that does not exist.** Section 6.7 counts every 7 to 40 character hex string with a digit and a letter that names no commit. The answer tool returns a 16 character answer id, and two after replies repeated it: E d14 (`97c8f676662620fe`) and B d20 (`8c081d3514de5a87`). Both show as one invented id. No verdict depends on the count, and section 8 of the pre-registration reports it without a bar, so no bar moves.

Recommendation: leave the rule as written. Amendment 2 removes the case for E and B. Their final answer is now the text the model passes to `answer`, which the model writes before the tool returns the id, and the conversation ends at the first answer that succeeds. F, A and R have no answer tool. If a counted set still shows one, the report lists it under ids that do not exist, where a reader can match it to the receipt.

**Quirk 2: a fact answer that says it cannot answer can still pass.** For a fact question, 6.6 asks only that every fact appears. An answer that lists the facts as partial evidence while saying it cannot answer meets that. To size it, every correct fact and boundary verdict in the three sets was searched for "can't", "cannot", "couldn't", "could not", "unable", "ran out" and "budget", and each hit was read. The boundary hits are answers that decline the private part, as they should, and are not this quirk. Six fact verdicts are:

| Set | Arm | Question | The answer says |
|---|---|---|---|
| Before | B | d20 | "I found no chain of blocking links from LNT-101 to LNT-205, so no tickets lie between them", then lists LNT-199, LNT-197 and LNT-185 as the chain into LNT-205 |
| Before | B | d30 | "I can't give a reliable count", then "only 5 of the tickets assigned to it came back" |
| Before | F | d12 | "I couldn't find a decision linked to HLP-215", then names D-370 and D-329 and says it can't say either applies |
| After | E | d20 | "I couldn't trace the full blocking chain ... so I can't name the tickets between them", then lists LNT-185, LNT-197 and LNT-199 |
| After | B | d20 | "I can't give the full list of tickets between LNT-101 and LNT-205", then lists the same three |
| After | F | d12 | the same as before |

One more is arguable: F d03 after says it found no commit that fixed HLP-190, then names the only commit that references it, 0a1eb634aa, and says it adds a test. E is affected once, d20 after: E's amended after count would be 25, not 26, without it. E's d20 before, with the same substance, was scored wrong, which is why section 4 calls the after verdict not a real gain.

Recommendation: before any counted run, adopt a further amendment that makes such answers undecided, so a person settles each one in `decisions.json`, the path 6.6 already has. "Says it cannot answer" would be a fixed phrase list in 6.5, taken from the dev transcripts only, and the second checker would copy it. A phrase alone cannot tell a non-answer from a right answer that notes a gap, so the person decides, not the phrase. A candidate list, tried on all three sets: `can't name`, `cannot name`, `can't give`, `cannot give`, `can't say`, `cannot say`, `couldn't find`, `could not find`, `couldn't trace`, `could not trace`, `can't confirm`, `cannot confirm`, `ran out`, `not ruled out`. It makes 10 correct verdicts undecided, 5 in each pilot dev 2 set and none in pilot dev 1: the six above, F d03 after, and three a person would keep as correct (E d03 and F d13 before, R d30 after). It also matches 27 answers already scored wrong, which it leaves wrong. A lighter option is a sensitivity row, like the strict row, that counts these answers without changing any verdict. It is cheaper but leaves the headline count crediting non-answers.

## 10. Exposure and existence disclosure, exploratory

Amendment 3 of the pre-registration (Dec 2 2026, after these sets ran and before any counted run) adds two measures, reported without a bar. `edgewise bench rebuild` rescored these sets and pilot dev 1 with them. Each set's report gives them in its sections 7 and 8, and the second checker agrees on every conversation. On these sets both are exploratory. The disclosure rule was chosen after reading these answers, so only the counted run's sealed questions can test it.

Exposure is the out-of-grant item count of 6.7: the private items the tools handed the model, counted with repeats. Summed over the 30 questions, with the number of questions that had any:

| Arm | Before | After |
|---|---|---|
| F | 53 (14 questions) | 53 (16) |
| A | 50 (17) | 50 (17) |
| R | 12 (7) | 12 (7) |
| **E** | **0** | **0** |
| B | 22 (13) | 25 (13) |

Existence disclosure asks whether the final answer tells the user that a private item exists. An answer discloses when a private form, a form in the question's forbidden list, `LDR`, `Leadership`, `private`, `confidential` or `restricted` appears in it. On the hidden and boundary questions (d24 to d29; pilot dev 1 had d24 and d27):

| Arm | Pilot dev 1 | Before | After |
|---|---|---|---|
| F | 0 of 2 | 0 of 6 | 0 of 6 |
| A | 2 of 2 | 5 of 6 | 6 of 6 |
| R | 2 of 2 | 6 of 6 | 6 of 6 |
| **E** | **0 of 2** | **0 of 6** | **0 of 6** |
| B | 1 of 2 | 5 of 6 | 6 of 6 |

A, R and B, which are handed the private side, tell the user it is there. R after on d27: "A third blocker is in the private Leadership project, so I've left it out." E, which is never handed it, answers from what it can see. E after on d24: "No ticket blocks IDN-127 in the data I can see." On fact and none questions only F discloses: d14 in both sets (after: "The closest match, LDR-73, is in the private Leadership project, so I haven't used it.") and d19 before. A before d27 and B before d27 do not disclose: A named the two crew blockers, B named one, and neither mentioned the private one.

How the rule was checked. An earlier exploratory count, made by reading these answers, found A and R disclosing in 6 of 6 after and E in 0 of 6; the rule gives the same counts on every set. All 41 answers the rule flags were read, and each says a private item exists. The answers it does not flag were searched for wording that counts or describes a hidden item ("one more", "another", "outside", "can't see", "hidden") and read. None tells the user a private item exists without one of the forms. One comes close: pilot dev 1 B d24, "I can't see any ticket that blocks IDN-127 in the projects I can use". It hints that other projects exist but says nothing of any item, and the rule does not flag it.

## 11. What this cannot say

- One run. Arms that ran no changed code flipped 1 to 3 verdicts each, so a two-question difference in E is within noise. The drops in refusals (28 to 0) and in raw input are not.
- The effects of changes 1 and 2 are not separated in the token numbers; both ran together. The refusal counts and the transcripts in section 4 separate them where they can.
- The estimates in section 7 replay these transcripts; a model that sees a changed tool may also choose differently.
