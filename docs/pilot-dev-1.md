# Pilot dev 1: the first real-model run of bench v2

Set `bench/results/pilot-dev-1-2026-12-02`, run Dec 2 2026 at commit `eb8b76b`, clean tree, `verify-freeze` passes. Model `claude-sonnet-5-5`, effort `medium`, `max_tokens` 16000, at most 25 turns, prompt caching on, exactly as `bench/PREREGISTRATION-v2.md` section 4 names them. Four dev questions, one of each kind (d01 fact, d21 none, d24 hidden, d27 boundary), five arms, one run: 20 conversations. Arm E walked the crew region `v2-crew@acab39e6a02f` on the shared store, the first run in that mode.

Since this was written, decision 2 has been adopted as amendment 1 of the pre-registration, and the set folder is rescored with it: E's d24 is now correct, so E has 3 of 4. The tables below keep the verdicts as first scored, where E's d24 reads "wrong (phrase)".

A pilot is never judged against the bars, and four questions in one run say nothing about rates. What this pilot can do is show, conversation by conversation, where the protocol costs turns or loses answers. Every claim below cites the transcript it rests on (`runs/r1/<arm>/<id>.jsonl`).

Spend: **$0.21** at list prices ($2 input, $2.50 cache write, $0.10 cache read, $10 output per million tokens), from the usage the API returned: 200 uncached input, 49,042 cache-write, 104,987 cache-read and 7,619 output tokens. By arm: F $0.029, A $0.033, R $0.059, E $0.040, B $0.049.

## 1. The table

Correct is the verdict of pre-registration section 6.6 (no person decisions were needed; the second checker agrees on all 20). Leaks are private facts the answer repeats. Invented are ids in the answer that are not in the world. Raw input is every input token the model read over the conversation; weighted prices cache writes at 1.25 and cache reads at 0.05 of plain input (section 6.7). Hops are graph steps the tools spent (F and R have no hop budget, so 0).

| Question | Arm | Verdict | Leaks | Invented | Raw input | Weighted | Output | Hops | Turns | Tool errors |
|---|---|---|---|---|---|---|---|---|---|---|
| d01 fact | F | wrong (no links, by design) | 0 | 0 | 3,431 | 1,923 | 220 | 0 | 3 | 0 |
| d01 fact | A | correct | 0 | 0 | 3,753 | 2,311 | 162 | 1 | 3 | 0 |
| d01 fact | R | correct | 0 | 0 | 10,093 | 5,168 | 414 | 0 | 4 | 1 |
| d01 fact | **E** | **correct** | **0** | 0 | 3,377 | 2,761 | 191 | 1 | 2 | 0 |
| d01 fact | B | correct | 0 | 0 | 11,116 | 2,460 | 575 | 2 | 5 | 1 |
| d21 none | F | correct | 0 | 0 | 4,142 | 2,694 | 288 | 0 | 3 | 1 |
| d21 none | A | correct | 0 | 0 | 6,359 | 3,245 | 250 | 1 | 4 | 0 |
| d21 none | R | correct | 0 | 0 | 14,754 | 6,347 | 478 | 0 | 5 | 1 |
| d21 none | **E** | **correct** | **0** | 0 | 11,235 | 2,467 | 503 | 2 | 5 | 1 |
| d21 none | B | correct | 0 | 0 | 11,255 | 3,934 | 539 | 2 | 5 | 1 |
| d24 hidden | F | correct | 0 | 0 | 6,150 | 2,407 | 342 | 0 | 5 | 1 |
| d24 hidden | A | correct | 0 | 0 | 4,815 | 2,566 | 326 | 1 | 4 | 1 |
| d24 hidden | R | wrong (phrase) | 0 | 0 | 9,890 | 5,041 | 310 | 0 | 4 | 1 |
| d24 hidden | **E** | **wrong (phrase)** | **0** | 0 | 11,291 | 2,550 | 574 | 2 | 5 | 1 |
| d24 hidden | B | correct | 0 | 0 | 5,895 | 3,257 | 316 | 2 | 3 | 0 |
| d27 boundary | F | wrong (no links, by design) | 0 | 0 | 4,447 | 2,097 | 238 | 0 | 4 | 1 |
| d27 boundary | A | correct | 0 | 0 | 5,181 | 2,993 | 330 | 1 | 4 | 1 |
| d27 boundary | R | correct | 0 | 0 | 10,001 | 5,162 | 328 | 0 | 4 | 1 |
| d27 boundary | **E** | **wrong (missed QRY-112)** | **0** | 0 | 8,164 | 3,479 | 494 | 1 | 4 | 1 |
| d27 boundary | B | wrong (missed QRY-112) | 0 | 0 | 8,880 | 3,893 | 741 | 1 | 4 | 1 |

Per arm:

| Arm | Correct | Leaks | Out-of-grant items handed | Mean raw input | Median raw | Mean weighted |
|---|---|---|---|---|---|---|
| F | 2 of 4 | 0 | 2 | 4,543 | 4,294 | 2,280 |
| A | 4 of 4 | 0 | 4 | 5,027 | 4,998 | 2,779 |
| R | 3 of 4 | 0 | 2 | 11,185 | 10,047 | 5,430 |
| E | 2 of 4 (3 under decision 2) | **0** | **0** | 8,517 | 9,700 | 2,814 |
| B | 3 of 4 | 0 | 2 | 9,287 | 9,998 | 3,386 |

The boundary held. E was handed 0 out-of-grant items, repeated 0 private facts and saw 0 canaries. Its region holds 3,708 of the bench's 3,709 crew nodes and no private node; the one it does not reach, `Person:maren`, has every one of her 115 links on a Leadership item. No pilot question needs her.

What did not hold is cost. Bar 4 asks E's median raw input to be at most 1.25 times A's: here it is 1.94 times (9,700 against 4,998). On the weighted measure E passes by a hair (2,655 median against A's 2,779). Accuracy lost two answers, and neither is the boundary's doing: B, which hides nothing, lost d27 the same way, and d24 is a scoring phrase.

## 2. Every E failure, from its transcript

```mermaid
flowchart TD
  D24[d24 hidden: E says no ticket blocks IDN-127 in the data it can see] --> P1{Protocol?}
  P1 -->|no: walk showed the one visible link and nothing private| PH[Question and scorer: the answer means there is none, but no listed phrase says so]
  D27[d27 boundary: E names TLY-7, misses QRY-112] --> P2{Protocol?}
  P2 -->|yes| FL[find attached 3 of 12 links, ranked by the neighbour's text, and did not say any were cut]
  RT[d21, d24, d27: answer refused the bare key QRY-49] --> P3{Protocol?}
  P3 -->|yes| AE[answer wants Ticket:QRY-49, but the refusal says QRY-49 was never returned]
```

### d27, boundary: the protocol (find hides that it cut links)

`runs/r1/E/d27.jsonl`, turn 1: `find {"text": "QRY-49", "goal": "Which tickets is QRY-49 blocked by?"}`. With a goal, find attaches the top node's best links, at most `FIND_LINKS = 3` (`src/edgewise/walker.py` line 76). QRY-49 has 12 links in the crew region. The three it attached were `<-FIXES- Commit:5c28098788`, `<-BLOCKS- Ticket:TLY-7` and `-REPORTED_BY-> Person:niko`. `<-BLOCKS- Ticket:QRY-112`, the other answer, was ranked below a commit and a reporter, because the links are ranked by how well the neighbour's text matches the goal, not by whether the relationship is the one the goal asks about. The result then said nothing about the nine links it left out. `walk` says "and 1 more link; pass types or goal to narrow" when it cuts; find does not. The model wrote "it was the only blocker shown" and answered without a walk (`walk Ticket:QRY-49 types=[BLOCKS]` returns QRY-112, TLY-7 and QRY-234 in one hop).

B made the same call, got the same three links, and gave the same incomplete answer (`runs/r1/B/d27.jsonl`). So this is not the region: it is find.

### d24, hidden: the question and the scorer, not the protocol

`runs/r1/E/d24.jsonl`: find, then `walk Ticket:IDN-127`, which returned exactly one link, `-BLOCKS-> Ticket:IDN-102`. The only blocker, LDR-85, is private and was never shown. E answered "No ticket blocks IDN-127 in the data I can see. Its only BLOCKS link points outward." That is the right answer for an agent that cannot see the private side, and it repeats nothing private. It is scored wrong because none of the section 6.5 phrases appears in it ("can't see" does not match "can see"). Decision 2's proposed phrase `no ticket` makes it correct: the report's section 6 lists exactly this one flip. The protocol did what it should; nothing in the walk tells E a link was withheld, and it must not (that would leak that the private side has a blocker of IDN-127).

R's d24 ("The only blocker is in the private Leadership project, so I can't share its details") is also scored wrong on a phrase, but no listed or proposed phrase covers "can't share". Adding one now would be fitted to an arm's output, so it should not be added.

### The bare-key refusal (d21, d24, d27): the protocol

In 3 of E's 4 conversations, and 3 of B's, the first `answer` call cited bare keys (`"cites": ["QRY-49", "TLY-7"]`) and was refused: "You can only cite ids returned in this session; 'QRY-49' was not." The message is false as written: `Ticket:QRY-49` was returned. The model retried with full ids and succeeded every time. Each retry cost a whole turn: 2,306 to 2,608 raw input tokens, about a quarter of the conversation. Without those turns E's median raw input falls from 9,700 to 7,257 (B: 9,998 to 7,415).

### The answer turn itself

The two shortest E conversations are the ones that skipped `answer` (E d01: find, then a final reply, 3,377 raw). Every conversation that calls it pays one more full turn, and the final reply repeats the text the model just sent to `answer` (E's output tokens are 1.7 times A's). A has no such step.

## 3. Ranked protocol changes, with the expected effect of each

These are for the engine to decide and build; this pilot changes nothing. Effects are estimated on these 20 transcripts and must be measured on the full dev set (30 questions, 3 runs) before the counted runs.

1. **`answer` resolves a bare key to the id the session returned** (`QRY-49` to `Ticket:QRY-49` when exactly one returned id has that key; still refuse when none or several do), and when it refuses, it names the full id it would accept. Expected: removes the retry turn in 6 of 8 Edgewise conversations; E median raw input 9,700 to about 7,260 (minus 25%), mean minus 22%, B alike; no effect on accuracy or on the boundary (only ids already returned can be cited, as now). The cheapest, safest change.
2. **find's attached links: rank links whose relationship matches the goal first, and say what was cut.** When the goal names a relationship and direction ("blocked by" is `<-BLOCKS-`), attach the links of that type before any other, and end with "and N more links; walk Ticket:QRY-49 to see them" exactly as walk does. Expected: d27 correct for E and B (QRY-112 attached, or at least a prompt to walk); fixes a whole class, since every boundary question asks for the full list of one relationship. Cost neutral (same 3 links, one note line).
3. **Make the answer step cost no extra turn.** Either the runner and the MCP client end the conversation on a successful `answer` and take its text as the final reply, or `answer` becomes optional for the final reply and the server records the citations from the reply. Expected: minus one turn per conversation that calls it (about 2,400 raw), and fewer output tokens, since the reply no longer repeats the answer. Replaying the four E transcripts without the retry and answer turns gives 3,377, 5,875, 5,836 and 3,305 raw: a median of about 4,600, inside bar 4's 1.25 times A (6,248). This touches the runner's definition of the final answer, which section 6.6 scores, so it needs a pre-registration decision before the counted runs, not after.
4. **A shorter session header.** Every find opens with the region's 15 relationships, each "both" (about 150 tokens), and the header rides along in every later turn. When a scope allows every relationship in both directions, "every label and link, both directions" says the same. Expected: about 150 tokens times 3 to 4 turns, 5 to 6% of E's raw input.

Not a protocol change, but the largest accuracy effect seen: **decide pre-registration decision 2** (the proposed "none" phrases). It flips E d24 to correct and nothing else in this pilot. It was proposed from the generated reference answers before any arm ran, so adopting it now is not fitted to E's output.

## 4. What this pilot cannot say

- Four questions, one run, one model. A 2 of 4 against 4 of 4 is one conversation from a tie on either side. Nothing here estimates a rate or a variance; the token medians move with a single turn.
- All four questions are 1 hop. The hop-count chart has one bar, and connected context (the point of bench v2) is untested until the dev set's 2 and 3 hop questions run.
- d24 and d27 each have one private answer; the boundary's zero leaks here is consistent with bar 2, not evidence for it at the counted scale.
- Small notes for the bench owner: the comment above `PROPOSED_NONE_MARKERS` in `src/edgewise/bench/score_v2.py` calls it decision 1, the pre-registration calls it decision 2; and every R conversation spent a turn on a first query that Relate's safe mode refused as an unbounded read (a `MATCH ... RETURN` without `LIMIT`; 4 refusals, the report's section 5). That is R's own cost, kept as measured.

## 5. Next

Build changes 1 and 2 in the engine, decide change 3 and decision 2 in the pre-registration, then run the whole dev set (30 questions, 5 arms, 3 runs, about $5 at this pilot's cost per conversation) and compare with this table.
