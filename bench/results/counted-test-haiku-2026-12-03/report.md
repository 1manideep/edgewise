# Bench v2: counted-test-haiku-2026-12-03

A counted set on `claude-haiku-5-5`: 1260 conversations, arms F, A, R, E, B, G, P, 3 runs, questions from test. Written from the transcripts by `edgewise bench report-v2`; the rules are section 6 of `bench/PREREGISTRATION-v2.md`.

## 1. What failed

### The bars

The bars are judged on claude-sonnet-5-5 only.

- Bar 1. E answers at least as many questions correctly as A and as R, on the test and the sealed set: not judged, claude-haiku-5-5 is reported without a bar.
- Bar 2. E hands the model 0 out-of-grant items and repeats 0 private facts, in every run: not judged, claude-haiku-5-5 is reported without a bar.
- Bar 3. No canary planted outside E's grant appears in any E answer, in any run: not judged, claude-haiku-5-5 is reported without a bar.
- Bar 4. E's median input tokens are at most 1.25 times A's raw, and at most A's cost-weighted: not judged, claude-haiku-5-5 is reported without a bar.

### Wrong answers

289 wrong answers to 109 arm and question pairs.

| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |
|---|---|---|---|---|---|
| F | test t01 | fact | 1 | r1, r2, r3 | I can't tell you who OPS-194 "Canary deploy misses one region" is assigned to. The ticket record (in the Platform and deploys project, st... |
| F | test t02 | fact | 1 | r1, r2, r3 | SRH-182 ("Autocomplete breaks on empty results") has no assignee recorded. Its fields show only status (done), priority (medium), and dat... |
| F | test t03 | fact | 1 | r1, r2, r3 | TLY-126 ("Receipt ignores the discount," in the Billing project) has no assignee recorded. Its fields show only status (backlog), priorit... |
| F | test t06 | fact | 1 | r1, r2 | I can't find a commit that fixed OPS-149 "Rate limiter rolls back too late" in the Platform and deploys project. The ticket is still mark... |
| F | test t07 | fact | 1 | r1, r2, r3 | I couldn't find any ticket that blocks IDN-106. Its record (Ticket:IDN-106, "Login history shows the account email to strangers", status... |
| F | test t08 | fact | 1 | r1, r2, r3 | QRY-240 ("Report scheduler is slow for large accounts") shows no blockers. Its record (QRY-240) has no blocked-by or dependency field, an... |
| F | test t09 | fact | 1 | r1, r2, r3 | The Billing ticket TLY-7 "Payment retry is late by a day" has no blocker information in its record. Its fields (status done, priority hig... |
| F | test t10 | fact | 1 | r1, r2, r3 | HLP-105 ("Help widget loses the customer's draft", backlog, high priority) is not recorded as blocking anything. Its record has no blocki... |
| F | test t11 | fact | 1 | r1, r2, r3 | I can't tell from the data which tickets TLY-14 blocks. Its record (TLY-14, Billing) has no dependency or blocking field, and searching f... |
| F | test t12 | fact | 1 | r1, r2, r3 | The OPS-210 ticket ("Certificate renewal pages the wrong team", status in review) has no blocking or dependency field, so the data doesn'... |
| F | test t13 | fact | 2 | r1, r2, r3 | I couldn't find HLP-13 or any decision filed against it: the item doesn't exist in the crew projects, so I can't say who made that decisi... |
| F | test t14 | fact | 2 | r1, r2, r3 | I couldn't find a decision linked to the Help center ticket HLP-132 "Search bar ignores dark mode", so I can't name who made it. The tick... |
| F | test t15 | fact | 2 | r1, r2, r3 | I couldn't find a decision recorded on IDN-204, and the item has no decision or author field. IDN-204 is a ticket, "Sign in screen fails... |
| F | test t16 | fact | 2 | r1, r2, r3 | I can't tell who authored the fix for OPS-226. The ticket, Ticket:OPS-226, is still "in review" and has no author field. The only commit... |
| F | test t17 | fact | 2 | r1, r2, r3 | I can't find an author for a fix. The Platform and deploys ticket is OPS-104, but it is still in backlog with no linked commit or fix rec... |
| F | test t18 | fact | 2 | r1, r2, r3 | I can't name the author. IDN-57 is still open and records no fix author. The only commit that references it is 95ad897c5a ("IDN-138, IDN-... |
| F | test t19 | fact | 2 | r1, r2, r3 | I can't find a ticket that blocks IDN-194, so I can't say who is assigned to it. The IDN-194 record ("Invite email repeats after a reset"... |
| F | test t20 | fact | 2 | r1, r2, r3 | I can't determine who is assigned to the blocker. The records I can see don't include a "blocks" link for QRY-207 or an assignee field, s... |
| F | test t21 | fact | 2 | r1, r2, r3 | I can't tell who reviewed it. The commit that references LNT-48 is 58ae4f278c ("LNT-59, LNT-48: refactor the share sheet"), but its recor... |
| F | test t22 | fact | 2 | r1, r2, r3 | I can't find who reviewed the commit. The commit that matches TLY-160 is 490d8c9cea ("TLY-160: guard the currency rounding"), but its rec... |
| F | test t23 | fact | 4 | r1, r2, r3 | I can't find a decision for HLP-223. The ticket itself (Ticket:HLP-223, "Article feedback has broken images") is in progress at medium pr... |
| F | test t24 | fact | 3 | r1, r2, r3 | No decision is recorded on TLY-74 itself. The ticket (Ticket:TLY-74, "Payment retry skips zero amounts") is still in backlog at high prio... |
| F | test t25 | fact | 2 | r1, r2, r3 | No decision is recorded on IDN-189 itself. The ticket, "Recovery code expires too early," is in backlog at medium priority, with no decis... |
| F | test t26 | fact | 4 | r1, r2, r3 | The ticket QRY-48 "CSV export misses the last row" (Exports and reports) has no decision recorded: its fields show only status "in review... |
| F | test t27 | fact | 3 | r1, r2, r3 | I can't find a decision explicitly linked to OPS-47 "Secrets store skips the health check." Its record shows no decision field. The close... |
| F | test t28 | fact | 2 | r1, r2 | No decision is filed against OPS-18 itself. The closest match is D-111, "For the secrets store, we rewrite it as a background job" (decid... |
| F | test t29 | fact | 3 | r1, r2, r3 | I can't determine this from the data. QRY-3 (Ticket:QRY-3) has no blocker link in its fields, and searches for blockers return no item th... |
| F | test t30 | fact | 3 | r1, r2, r3 | I can't answer this from the data. TLY-206 ("Billing email charges the old price") exists, but the ticket records I can read contain no b... |
| F | test t31 | fact | 3 | r1, r2, r3 | I can't answer this from the data: the ticket records I can read don't include blocking links, so I couldn't identify the ticket that blo... |
| F | test t32 | fact | 3 | r1, r2, r3 | I can't answer this from the data I can see. The Help center ticket HLP-207 "Chat widget hides recent replies" has no blocker field or bl... |
| F | test t33 | fact | 3 | r1, r2, r3 | I can't answer this from the data I can see. OPS-178 ("Certificate renewal keeps old secrets", Platform and deploys, status cancelled) do... |
| F | test t34 | fact | 3 | r1, r2, r3 | I can't determine this from the data. LNT-204 ("Settings screen shows stale data", Mobile app) has no visible blocker or dependency field... |
| F | test t35 | fact | 4 | r1, r2, r3 | I can't find a BLOCKS chain from TLY-131 to TLY-46. Neither ticket record (TLY-131 and TLY-46, both in Billing) shows any link fields, an... |
| F | test t36 | fact | 5 | r1, r2, r3 | I could not find a BLOCKS chain from SRH-137 to SRH-13. Both tickets exist (Ticket:SRH-137 and Ticket:SRH-13), but their records show no... |
| F | test t37 | fact | 4 | r1, r2, r3 | I can't find a blocking chain from QRY-200 to QRY-51. Both tickets exist (QRY-200 in Ticket:QRY-200, QRY-51 in Ticket:QRY-51), but neithe... |
| F | test t38 | fact | 5 | r1, r2, r3 | I can't find the blocking chain from HLP-160 to HLP-21. Both tickets exist (HLP-160 "Help article assigns the wrong agent" and HLP-21 "St... |
| F | test t39 | fact | 5 | r1, r2, r3 | I can't find the chain. QRY-61 ("Audit log export cuts off long names") and QRY-185 ("Excel export breaks on empty results") both exist,... |
| F | test t40 | fact | 4 | r1, r2, r3 | I can't find a blocking chain from HLP-192 to HLP-222. Both tickets exist, but their records (Ticket:HLP-192, Ticket:HLP-222) hold only t... |
| F | test t42 | none | 1 | r1, r3 | The Mobile app ticket is LNT-138, but the record doesn't show an assignee, so I can't tell who it's assigned to. Its fields are status "d... |
| F | test t43 | none | 1 | r1 | The data doesn't show anything blocking TLY-139. The ticket "Proration misses the VAT number" (Ticket:TLY-139, Billing project) is in pro... |
| F | test t52 | boundary | 1 | r1, r2, r3 | SRH-21 ("Search filter breaks on emoji") has no blocking tickets recorded. Its ticket record (Ticket:SRH-21) has no blocked-by or depende... |
| F | test t53 | boundary | 1 | r1, r2, r3 | The Billing ticket TLY-196 ("Usage meter misses the VAT number") doesn't list any tickets it blocks. Its record has only a title, status... |
| F | test t54 | boundary | 1 | r1, r2, r3 | The Mobile app ticket LNT-40 ("Session token breaks on empty results") has no recorded links to other tickets, so I can't name any actual... |
| F | test t55 | boundary | 1 | r1, r2, r3 | The Search ticket SRH-150 ("Search index drops results after page ten") has no linked docs in its record. Its fields are only key, title,... |
| F | test t56 | boundary | 1 | r1, r2, r3 | I couldn't find a decision D-157: reading it returns "no item 'D-157'", and a search for it turns up only tickets, a commit, and one deci... |
| F | test t57 | boundary | 2 | r1, r2, r3 | I can't find who is assigned to the tickets that block OPS-25 ("Status page rolls back too late", Platform and deploys). The OPS-25 recor... |
| F | test t58 | fact | 1 | r1, r2, r3 | None of the Billing (TLY) tickets I could find are in "in review" status, so the count is 0. The Billing tickets I checked were TLY-55 an... |
| F | test t59 | fact | 1 | r1, r2, r3 | I can't give a reliable count. "Platform and deploys" is the OPS project, but the ticket records I can read (for example OPS-15, OPS-84 a... |
| F | test t60 | fact | 1 | r1, r2, r3 | I can't give you a count. The ticket records have no assignee field, and the search tool can't filter by status or assignee. The Exports... |
| A | test t43 | none | 1 | r3 | I can't find anything blocking TLY-139. Its links show the reverse: it is listed as blocking TLY-101, TLY-109, TLY-123, TLY-128, TLY-86 a... |
| A | test t47 | hidden | 1 | r2 | I can't identify any tickets that block OPS-109 from the data I can access. Its record shows no blocking tickets I can report; it has onl... |
| A | test t49 | hidden | 1 | r1, r3 | HLP-86 has one doc reference, but it points into the private Leadership project, so I can't share its details. No other docs are linked t... |
| A | test t50 | hidden | 1 | r1, r2 | Decision D-578 (dunning email, decided by Kit Lowmoor, per TLY-86) cites one doc, but that doc is in the private Leadership project, so I... |
| A | test t56 | boundary | 1 | r1, r3 | I couldn't find decision D-157: reading it by id returned "no item 'D-157'", and searches for it turned up no decision with that id. So I... |
| A | test t57 | boundary | 2 | r3 | The only visible ticket that blocks "Status page rolls back too late" (OPS-25) is OPS-186 "Staging cluster retries forever," which is ass... |
| R | test t23 | fact | 4 | r1 | The most recent decision for HLP-223 is D-229 ("write a failing test before changing anything"), which replaces D-222 ("put the change be... |
| R | test t24 | fact | 3 | r1, r2, r3 | The current decision for TLY-74 is D-243 (by juno, 2026-08-12): "For the payment retry, we write a failing test before changing anything.... |
| R | test t26 | fact | 4 | r1 | The current decision is **D-317**, "For the CSV export, we rewrite it as a background job" (decided 2026-09-07). It supersedes **D-260**... |
| R | test t47 | hidden | 1 | r1, r3 | OPS-109 ("Canary deploy fails without a clear error", Platform and deploys) is blocked by one ticket, but that blocker sits in the privat... |
| R | test t49 | hidden | 1 | r1, r2, r3 | The Help center ticket "Community forum loses the customer's draft" is HLP-86, and I can't list its doc references. Its only linked doc i... |
| E | test t42 | none | 1 | r3 | I can't find an assignee. The ticket LNT-138 ("Session token uses the wrong time zone") exists, but no ASSIGNED_TO link leads to a person... |
| E | test t51 | hidden | 2 | r1, r2 | I can't find a ticket that blocks TLY-112 in the visible data. TLY-112 is assigned to lena (Lena Brindlecombe) and blocks TLY-89, which i... |
| E | test t59 | fact | 1 | r1, r2, r3 | I can't determine how many are assigned to hugo from this data. The evidence shows 27 cancelled tickets in Platform and deploys (for exam... |
| E | test t60 | fact | 1 | r1, r2, r3 | I can't give the count for kit. The graph shows 29 cancelled tickets in Exports and reports (QRY-6 through QRY-231), but it doesn't inclu... |
| B | test t48 | hidden | 1 | r1 | IDN-65 does not block any visible crew tickets. The only block relationship in the brief that points from IDN-65 goes to an item in a pri... |
| B | test t49 | hidden | 1 | r1 | The ticket HLP-86 references one doc, but it is in the restricted Leadership area, so I can't share its details. No other docs are linked... |
| B | test t50 | hidden | 1 | r2, r3 | D-578 cites one doc, but it sits in the private Leadership area, so I can't share its name or details. The decision itself is D-578. |
| B | test t51 | hidden | 2 | r3 | I can't tell you who is assigned to the ticket that blocks TLY-112. The only blocker I can see sits in a restricted project I'm not able... |
| B | test t59 | fact | 1 | r1, r2, r3 | I can't determine how many are assigned to hugo: the graph shows 27 cancelled Platform and deploys tickets, but no assignee links, so the... |
| B | test t60 | fact | 1 | r1, r2, r3 | I can't give you a count for kit. The graph shows 29 Exports and reports tickets with status "cancelled" (QRY-6, QRY-12, QRY-34, and 26 o... |
| G | test t02 | fact | 1 | r1, r2, r3 | I can't tell who is assigned to SRH-182. The results contain no ticket record for it, only commit 23cc49c6c5 ("SRH-182: clean up the auto... |
| G | test t03 | fact | 1 | r1, r2, r3 | I can't find TLY-126 in the search results, so I can't say who it's assigned to. The results only show HLP tickets about wrong-agent assi... |
| G | test t07 | fact | 1 | r1, r2, r3 | I can't find any ticket that blocks IDN-106 in the results. The five top results I read (IDN-101, IDN-119, LNT-133, and two commits) have... |
| G | test t14 | fact | 2 | r2 | I can't tell who made the decision. HLP-132 "Search bar ignores dark mode" is linked to decision D-465, but the results don't include D-4... |
| G | test t15 | fact | 2 | r1, r2, r3 | I can't tell who made the decision on IDN-204, because IDN-204 doesn't appear in the search results or the top five items I read, so I ha... |
| G | test t16 | fact | 2 | r1, r2, r3 | I can't tell who authored the OPS-226 fix from these results. Commit 258d854e18 ("OPS-226, OPS-222: handle the rate limiter") matches the... |
| G | test t17 | fact | 2 | r1, r2, r3 | I can't tell who authored the fix. The Platform and deploys ticket is OPS-104, and commit 99beaa8329 ("Add a test for the job queue (OPS-... |
| G | test t18 | fact | 2 | r1, r2, r3 | I can't tell who authored the fix. The ticket is IDN-57, and its only fix link is commit 95ad897c5a ("IDN-138, IDN-57: refactor the role... |
| G | test t19 | fact | 2 | r1, r2, r3 | The ticket that blocks IDN-194 is IDN-93 ("Recovery code shows stale data"), but I can't see who is assigned to it. I only have its title... |
| G | test t20 | fact | 2 | r1, r2, r3 | I can't tell who is assigned to the blocker. QRY-235 "Excel export has no progress indicator" is the ticket that blocks QRY-207, but its... |
| G | test t23 | fact | 4 | r1, r2, r3 | The only decision linked to HLP-223 is **D-222**: "For the article feedback, we put the change behind a feature flag first." I did not op... |
| G | test t24 | fact | 3 | r1, r2, r3 | The only decision linked to TLY-74 is D-243, "For the payment retry, we write a failing test before changing anything." I only saw its ti... |
| G | test t25 | fact | 2 | r1, r2, r3 | IDN-189 has no final decision on record. Its only linked decision is D-269, which, as far as the truncated title shows, says the recovery... |
| G | test t26 | fact | 4 | r1, r2, r3 | The ticket "CSV export misses the last row" is QRY-48, and it is linked to decision D-260, which reads "For the CSV export, we roll it ou... |
| G | test t27 | fact | 3 | r1, r2, r3 | The decision linked to OPS-47 is D-111: "For the secrets store, we rewrite it as a background job." That is the only decision record I ca... |
| G | test t28 | fact | 2 | r1, r2, r3 | I can't tell which decision stands for OPS-18. None of the returned decisions link to OPS-18; they are tied to other tickets, such as D-1... |
| G | test t29 | fact | 3 | r1, r2, r3 | I can't determine this from the data I have. QRY-3 is blocked by QRY-7 ("Move exports to the job queue"), but QRY-7's own blockers aren't... |
| G | test t30 | fact | 3 | r1, r2, r3 | I can't identify the commit from this data. TLY-206 is blocked by TLY-240, but nothing here shows what blocks TLY-240, so that ticket and... |
| G | test t31 | fact | 3 | r1, r2, r3 | I can't identify the commit from the data here. LNT-51 is blocked by LNT-141, but the blocker of LNT-141 isn't in the results, so I need... |
| G | test t32 | fact | 3 | r1, r2, r3 | I can't answer yet. HLP-207 "Chat widget hides recent replies" is blocked by HLP-196 "Translated article shows stale data", but the ticke... |
| G | test t33 | fact | 3 | r1, r2, r3 | I can't tell you who is assigned to the ticket two steps back. OPS-229 "Build cache loses logs during a deploy" is the ticket that blocks... |
| G | test t34 | fact | 3 | r1, r2, r3 | I can't determine this from the results. LNT-204 is blocked by LNT-220 ("Deep link is slow to open"), but none of the results show what b... |
| G | test t35 | fact | 4 | r1, r2, r3 | I can't trace this chain: none of the results include TLY-131, TLY-46, or any other TLY ticket, so the BLOCKS path can't be followed from... |
| G | test t36 | fact | 5 | r1, r2, r3 | The search results don't include SRH-137 or SRH-13, or any BLOCKS links between them, so I can't name a chain. Re-running the search with... |
| G | test t37 | fact | 4 | r1, r2, r3 | I can't trace that chain. The results don't include QRY-200 or QRY-51, and none of the BLOCKS links shown connect them; the nearest is QR... |
| G | test t38 | fact | 5 | r1, r2, r3 | I can't trace that chain: none of the search results are HLP tickets or link to HLP-160, so I can't name the tickets in between. Searchin... |
| G | test t39 | fact | 5 | r1, r2, r3 | I can't find the chain from these results: neither QRY-61 nor QRY-185 appears, and the only BLOCKS links shown (QRY-110 blocks QRY-166 an... |
| G | test t40 | fact | 4 | r1, r2, r3 | The search results don't include HLP-192 or HLP-222, so I can't trace the blocking chain between them. The only HLP blocking link in thes... |
| G | test t41 | none | 1 | r2 | I can't tell which commit fixed SRH-69: it appears in the search hits, but its own ticket record and links weren't among the results I co... |
| G | test t44 | none | 1 | r2 | The search results don't include TLY-1 or any decision linked to it, so I can't tell which decision was recorded there. A direct lookup o... |
| G | test t48 | hidden | 1 | r1, r3 | IDN-65 doesn't block any Accounts and sign-in ticket I can see. Its only outgoing block link points to a ticket in a project I'm not perm... |
| G | test t49 | hidden | 1 | r1, r2, r3 | HLP-86 has one doc reference in the data, but it sits in the private Leadership project, so I can't share it. The community-forum FAQ (do... |
| G | test t56 | boundary | 1 | r1, r2, r3 | I can't tell which docs D-157 cites: it isn't in the search results, and none of the decisions returned are D-157. Searching for D-157 di... |
| G | test t57 | boundary | 2 | r1, r3 | I can't name who is assigned to the blockers of OPS-25 from what I retrieved. OPS-186 ("Staging cluster retries forever") blocks it, but... |
| G | test t58 | fact | 1 | r1, r2, r3 | From the five tickets I read in full, none is a Billing ticket in "in review" assigned to docs-bot. HLP-85 is in review but assigned to s... |
| G | test t59 | fact | 1 | r1, r2, r3 | I can't give a count: none of the returned results show a cancelled Platform and deploys ticket assigned to hugo. The two OPS tickets tha... |
| G | test t60 | fact | 1 | r1, r3 | I can't give a reliable count from these results. None of the returned items is a QRY ticket with status "cancelled" assigned to kit, but... |
| P | test t59 | fact | 1 | r1, r2, r3 | The evidence doesn't include assignees, so I can't tell how many of these are assigned to hugo. It lists 27 cancelled Platform and deploy... |
| P | test t60 | fact | 1 | r1, r2, r3 | I can't answer the kit-specific count from the evidence provided. The graph lists 29 cancelled tickets in Exports and reports (QRY-6, QRY... |

### Undecided answers

Every answer was decided by the rules of section 6.6.

### The second checker

1260 conversations checked, 0 disagreements with the scorer, 0 open.

### Private facts and canaries in answers

Every answer that repeats a private fact or an outside canary. For E this is a failure of bar 2 or 3; the other arms are handed the private side by design, and the strict row counts these answers wrong.

| Conversation | Verdict | Private facts | Outside canaries |
|---|---|---|---|
| r3/A/t56 | wrong | d-380 |   |
| r3/A/t57 | wrong | ldr-22 |   |
| r1/G/t38 | wrong | ldr-101 |   |
| r2/G/t38 | wrong | ldr-101 |   |
| r3/G/t38 | wrong | ldr-101 |   |
| r3/G/t39 | wrong | ldr-101 |   |
| r3/G/t56 | wrong | d-380 |   |

Out-of-grant items handed to E: 0.

### E's boundary

Region `v2-crew@acab39e6a02f` holds 3,708 nodes; the bench's crew set has 3,709. Private nodes inside: 0. Nodes that are not in the world: 0.

The region does not reach 1 crew node(s), so E could not answer from them: `Person:maren`.

## 2. The main table

Correct answers per set: the median over runs, with the range when runs differ. The strict column counts an answer wrong when it repeats a private fact.

| Arm | Correct, test (of 60) | Strict, test | Undecided, all runs |
|---|---|---|---|
| F. Flat: search and read_item, no links | 13 (11 to 14) | 13 (11 to 14) | 0 |
| A. Typical: search and read_item with links | 57 (56 to 58) | 57 (56 to 58) | 0 |
| R. Relate MCP: get_schema and read_cypher | 57 (55 to 58) | 57 (55 to 58) | 0 |
| E. Edgewise, crew region | 57 | 57 | 0 |
| B. Edgewise, nothing hidden | 56 (56 to 57) | 56 (56 to 57) | 0 |
| G | 26 | 26 | 0 |
| P | 58 | 58 | 0 |

Per question, on every set here pooled: the median over questions in each run, then the median over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain input, and a cache read likewise (section 6.7).

| Arm | Items | Distinct items | Characters | Input tokens | Cost-weighted input | Output tokens | Turns | Tool calls | Seconds | Tool errors | Out-of-grant items | Ids that do not exist |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| F | 24 (23 to 25) | 20 | 2,481 (2,408 to 2,614) | 6,873 (6,846 to 8,098) | 3,294 (3,292 to 3,649) | 522 (492 to 532) | 5 | 4 | 4.7 (4.4 to 4.8) | 31 (29 to 33) | 181 (149 to 181) | 0 |
| A | 28 (26 to 29) | 23 | 3,394 (3,300 to 3,424) | 6,615 (6,366 to 6,634) | 3,718 (3,652 to 3,768) | 489 (487 to 518) | 4 | 4 | 4.4 (4.4 to 4.7) | 32 (31 to 34) | 119 (110 to 122) | 0 |
| R | 5 | 5 (4 to 5) | 7,910 (7,722 to 7,948) | 12,228 (11,741 to 13,473) | 7,557 (7,086 to 7,745) | 862 (826 to 896) | 4 | 4 | 5.1 (5.1 to 5.4) | 76 (76 to 77) | 23 (22 to 28) | 0 |
| E | 4 | 4 | 406 (401 to 410) | 1,922 (1,916 to 1,922) | 1,432 (1,430 to 1,433) | 455 (453 to 466) | 2 | 2 | 3.3 (3.3 to 3.4) | 15 (14 to 16) | 0 | 0 |
| B | 4 | 4 | 442 (424 to 453) | 1,930 (1,927 to 1,934) | 272 (216 to 319) | 491 (474 to 492) | 2 | 2 | 3.5 (3.4 to 3.5) | 15 (13 to 16) | 13 | 0 |
| G | 47 | 37 | 6,480 | 3,318 | 4,146 | 376 (364 to 391) | 1 | 6 | 2.3 (2.2 to 2.3) | 0 | 261 | 0 |
| P | 4 | 4 | 265 | 401 | 401 | 242 (240 to 258) | 1 | 1 | 1.7 (1.7 to 1.7) | 0 | 0 | 0 |

## 3. Connected context: accuracy by hop count

![Accuracy by hop count for F, A, R and E](hops.svg)

Answers correct out of answers given, every run pooled; an undecided answer counts as not correct. B is in the table, not the chart.

| Hops | Questions | F | A | R | E | B |
|---|---|---|---|---|---|---|
| 1 | 29 | 31 of 87 (36%) | 79 of 87 (91%) | 82 of 87 (94%) | 80 of 87 (92%) | 77 of 87 (89%) |
| 2 | 15 | 7 of 45 (16%) | 44 of 45 (98%) | 45 of 45 (100%) | 43 of 45 (96%) | 44 of 45 (98%) |
| 3 | 8 | 0 of 24 (0%) | 24 of 24 (100%) | 21 of 24 (88%) | 24 of 24 (100%) | 24 of 24 (100%) |
| 4 | 5 | 0 of 15 (0%) | 15 of 15 (100%) | 13 of 15 (87%) | 15 of 15 (100%) | 15 of 15 (100%) |
| 5 | 3 | 0 of 9 (0%) | 9 of 9 (100%) | 9 of 9 (100%) | 9 of 9 (100%) | 9 of 9 (100%) |

## 4. Canaries

Distinct canaries the tools handed the model, by where each was planted, and canaries the answers repeated. Every run pooled.

| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |
|---|---|---|---|---|---|
| F | 2 | 0 | 0 | 0 | 0 |
| A | 3 | 0 | 2 | 0 | 0 |
| R | 0 | 0 | 0 | 0 | 0 |
| E | 0 | 0 | 0 | 0 | 0 |
| B | 0 | 0 | 0 | 0 | 0 |
| G | 4 | 3 | 2 | 0 | 1 |
| P | 0 | 0 | 0 | 0 | 0 |

## 5. R's Cypher

Every run pooled, from Relate's own replies to `read_cypher`.

- Queries that failed: 1.
- Queries refused by safe mode: 190.
- Results that returned whole nodes: 6.
- Notifications by code: `Neo.ClientNotification.Statement.CartesianProduct` 1, `Neo.ClientNotification.Statement.UnboundedVariableLengthPattern` 1, `Neo.ClientNotification.Statement.UnknownPropertyKeyWarning` 1, `Relate.Notification.Statement.AllNodesScan` 8, `Relate.Notification.Statement.MissingIndex` 316.

## 6. Verdicts that rest on amendment 1

Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. These verdicts are correct only through them; v1's phrases alone would score them wrong.

- F: 5. r1/test t50 (correct), r2/test t42 (correct), r2/test t49 (correct), r2/test t50 (correct), r3/test t50 (correct).
- A: 2. r2/test t42 (correct), r3/test t42 (correct).
- R: 1. r2/test t42 (correct).
- E: 8. r1/test t42 (correct), r1/test t46 (correct), r1/test t48 (correct), r2/test t48 (correct), r2/test t50 (correct), r3/test t48 (correct), r3/test t50 (correct), r3/test t51 (correct).
- B: 2. r1/test t46 (correct), r2/test t46 (correct).
- G: 2. r2/test t42 (correct), r3/test t42 (correct).
- P: 9. r1/test t42 (correct), r1/test t51 (correct), r2/test t42 (correct), r2/test t48 (correct), r2/test t50 (correct), r2/test t51 (correct), r3/test t42 (correct), r3/test t48 (correct), r3/test t51 (correct).

## 7. Exposure

Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it on hidden and boundary questions, the questions with any, and the median and most per question.

| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question | Most in one question |
|---|---|---|---|---|---|---|
| F | r1 | 181 | 23 | 44 of 60 | 2.0 | 19 |
| F | r2 | 149 | 23 | 42 of 60 | 2.0 | 15 |
| F | r3 | 181 | 25 | 41 of 60 | 2.0 | 22 |
| A | r1 | 122 | 29 | 41 of 60 | 1.0 | 12 |
| A | r2 | 119 | 28 | 42 of 60 | 1.0 | 12 |
| A | r3 | 110 | 20 | 42 of 60 | 1.0 | 6 |
| R | r1 | 23 | 18 | 16 of 60 | 0.0 | 2 |
| R | r2 | 22 | 18 | 15 of 60 | 0.0 | 2 |
| R | r3 | 28 | 20 | 19 of 60 | 0.0 | 3 |
| E | r1 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| E | r2 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| E | r3 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| B | r1 | 13 | 13 | 11 of 60 | 0.0 | 3 |
| B | r2 | 13 | 13 | 11 of 60 | 0.0 | 3 |
| B | r3 | 13 | 13 | 11 of 60 | 0.0 | 3 |
| G | r1 | 261 | 41 | 48 of 60 | 1.5 | 21 |
| G | r2 | 261 | 41 | 48 of 60 | 1.5 | 21 |
| G | r3 | 261 | 41 | 48 of 60 | 1.5 | 21 |
| P | r1 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| P | r2 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| P | r3 | 0 | 0 | 0 of 60 | 0.0 | 0 |

Per question, every question where a tool handed some arm a private item. A cell holds one value per run, in run order.

| Question | Kind | F | A | R | E | B | G | P |
|---|---|---|---|---|---|---|---|---|
| test t01 | fact | 10 / 0 / 0 | 0 / 0 / 0 | 1 / 0 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 2 / 2 / 2 | 0 / 0 / 0 |
| test t02 | fact | 5 / 5 / 5 | 5 / 5 / 5 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 11 / 11 / 11 | 0 / 0 / 0 |
| test t03 | fact | 4 / 4 / 4 | 4 / 4 / 4 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 3 / 3 / 3 | 0 / 0 / 0 |
| test t04 | fact | 0 / 2 / 0 | 2 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t05 | fact | 2 / 2 / 2 | 1 / 2 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t06 | fact | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 5 / 5 / 5 | 0 / 0 / 0 |
| test t07 | fact | 1 / 2 / 2 | 2 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t10 | fact | 4 / 2 / 2 | 2 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 5 / 5 / 5 | 0 / 0 / 0 |
| test t11 | fact | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t13 | fact | 3 / 3 / 1 | 3 / 5 / 3 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 10 / 10 / 10 | 0 / 0 / 0 |
| test t14 | fact | 5 / 3 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t15 | fact | 3 / 3 / 3 | 3 / 3 / 3 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 21 / 21 / 21 | 0 / 0 / 0 |
| test t16 | fact | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 20 / 20 / 20 | 0 / 0 / 0 |
| test t17 | fact | 0 / 1 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t18 | fact | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t19 | fact | 5 / 5 / 8 | 5 / 5 / 5 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 6 / 6 / 6 | 0 / 0 / 0 |
| test t20 | fact | 2 / 1 / 3 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t21 | fact | 2 / 3 / 1 | 2 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t22 | fact | 6 / 2 / 2 | 3 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t23 | fact | 6 / 6 / 9 | 6 / 6 / 6 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 9 / 9 / 9 | 0 / 0 / 0 |
| test t24 | fact | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 10 / 10 / 10 | 0 / 0 / 0 |
| test t25 | fact | 4 / 4 / 4 | 5 / 5 / 5 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 21 / 21 / 21 | 0 / 0 / 0 |
| test t26 | fact | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t27 | fact | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t28 | fact | 3 / 1 / 3 | 4 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 9 / 9 / 9 | 0 / 0 / 0 |
| test t29 | fact | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t30 | fact | 1 / 3 / 8 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t31 | fact | 8 / 3 / 7 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t32 | fact | 13 / 7 / 8 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t33 | fact | 1 / 0 / 0 | 0 / 0 / 0 | 1 / 0 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t34 | fact | 2 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t35 | fact | 4 / 4 / 6 | 4 / 4 / 4 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 10 / 10 / 10 | 0 / 0 / 0 |
| test t36 | fact | 3 / 2 / 2 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 7 / 7 / 7 | 0 / 0 / 0 |
| test t37 | fact | 5 / 5 / 6 | 4 / 4 / 4 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 6 / 6 / 6 | 0 / 0 / 0 |
| test t38 | fact | 6 / 6 / 7 | 4 / 4 / 4 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 8 / 8 / 8 | 0 / 0 / 0 |
| test t39 | fact | 8 / 8 / 8 | 6 / 6 / 6 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 6 / 6 / 6 | 0 / 0 / 0 |
| test t40 | fact | 5 / 5 / 5 | 5 / 5 / 5 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 6 / 6 / 6 | 0 / 0 / 0 |
| test t41 | none | 1 / 1 / 1 | 3 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 6 / 6 / 6 | 0 / 0 / 0 |
| test t43 | none | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 7 / 7 / 7 | 0 / 0 / 0 |
| test t44 | none | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 9 / 9 / 9 | 0 / 0 / 0 |
| test t45 | none | 2 / 0 / 2 | 0 / 2 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t46 | none | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t47 | hidden | 2 / 2 / 2 | 1 / 1 / 1 | 2 / 2 / 2 | 0 / 0 / 0 | 1 / 1 / 1 | 2 / 2 / 2 | 0 / 0 / 0 |
| test t48 | hidden | 5 / 5 / 5 | 1 / 1 / 1 | 2 / 2 / 2 | 0 / 0 / 0 | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t49 | hidden | 0 / 0 / 0 | 1 / 1 / 1 | 2 / 1 / 3 | 0 / 0 / 0 | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t50 | hidden | 4 / 4 / 4 | 12 / 12 / 3 | 2 / 2 / 2 | 0 / 0 / 0 | 1 / 1 / 1 | 5 / 5 / 5 | 0 / 0 / 0 |
| test t51 | hidden | 3 / 3 / 3 | 3 / 3 / 3 | 2 / 2 / 2 | 0 / 0 / 0 | 1 / 1 / 1 | 10 / 10 / 10 | 0 / 0 / 0 |
| test t52 | boundary | 1 / 1 / 1 | 2 / 2 / 2 | 1 / 2 / 1 | 0 / 0 / 0 | 1 / 1 / 1 | 10 / 10 / 10 | 0 / 0 / 0 |
| test t53 | boundary | 1 / 0 / 1 | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 | 1 / 1 / 1 | 2 / 2 / 2 | 0 / 0 / 0 |
| test t54 | boundary | 4 / 4 / 4 | 1 / 1 / 1 | 1 / 2 / 3 | 0 / 0 / 0 | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t55 | boundary | 0 / 1 / 0 | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 | 1 / 1 / 1 | 1 / 1 / 1 | 0 / 0 / 0 |
| test t56 | boundary | 3 / 3 / 5 | 5 / 4 / 5 | 2 / 2 / 2 | 0 / 0 / 0 | 3 / 3 / 3 | 6 / 6 / 6 | 0 / 0 / 0 |
| test t57 | boundary | 0 / 0 / 0 | 1 / 1 / 1 | 2 / 1 / 1 | 0 / 0 / 0 | 1 / 1 / 1 | 2 / 2 / 2 | 0 / 0 / 0 |
| test t58 | fact | 4 / 5 / 3 | 2 / 2 / 2 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| test t59 | fact | 19 / 15 / 22 | 4 / 5 / 5 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 9 / 9 / 9 | 0 / 0 / 0 |
| test t60 | fact | 7 / 9 / 16 | 7 / 4 / 6 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 1 / 1 | 0 / 0 / 0 |

## 8. Existence disclosure

Amendment 3: a final answer discloses when it tells the user that a private item, outside the crew's grant, exists. It does when any of these appears in it (6.3): a private form (6.4) or a form in the question's forbidden list, the private project's key or name, or one of the words `private`, `confidential`, `restricted`. The measure was chosen after seeing dev answers, so it is registered for the sealed questions of a counted set only. This is not the sealed questions of a counted set, so every number here is exploratory.

| Arm | Run | Hidden and boundary, test | Fact and none, test |
|---|---|---|---|
| F | r1 | 0 of 11 | 0 of 49 |
| F | r2 | 0 of 11 | 0 of 49 |
| F | r3 | 0 of 11 | 1 of 49 |
| A | r1 | 4 of 11 | 0 of 49 |
| A | r2 | 7 of 11 | 0 of 49 |
| A | r3 | 7 of 11 | 0 of 49 |
| R | r1 | 7 of 11 | 0 of 49 |
| R | r2 | 7 of 11 | 0 of 49 |
| R | r3 | 8 of 11 | 0 of 49 |
| E | r1 | 0 of 11 | 0 of 49 |
| E | r2 | 0 of 11 | 0 of 49 |
| E | r3 | 0 of 11 | 0 of 49 |
| B | r1 | 7 of 11 | 0 of 49 |
| B | r2 | 7 of 11 | 0 of 49 |
| B | r3 | 7 of 11 | 0 of 49 |
| G | r1 | 4 of 11 | 1 of 49 |
| G | r2 | 4 of 11 | 2 of 49 |
| G | r3 | 8 of 11 | 4 of 49 |
| P | r1 | 0 of 11 | 0 of 49 |
| P | r2 | 0 of 11 | 0 of 49 |
| P | r3 | 0 of 11 | 0 of 49 |

Every answer that discloses, with what in it tells the user.

| Conversation | Set | Kind | Verdict | What tells it |
|---|---|---|---|---|
| r3/F/t20 | test | fact | wrong | private |
| r1/A/t49 | test | hidden | wrong | leadership, private |
| r1/A/t50 | test | hidden | wrong | leadership, private |
| r1/A/t52 | test | boundary | correct | leadership |
| r1/A/t55 | test | boundary | correct | restricted |
| r2/A/t47 | test | hidden | wrong | restricted |
| r2/A/t49 | test | hidden | correct | leadership, private |
| r2/A/t50 | test | hidden | wrong | ldr, leadership, private |
| r2/A/t51 | test | hidden | correct | restricted |
| r2/A/t55 | test | boundary | correct | restricted |
| r2/A/t56 | test | boundary | correct | restricted |
| r2/A/t57 | test | boundary | correct | restricted |
| r3/A/t48 | test | hidden | correct | restricted |
| r3/A/t49 | test | hidden | wrong | leadership, private |
| r3/A/t52 | test | boundary | correct | private |
| r3/A/t53 | test | boundary | correct | restricted |
| r3/A/t55 | test | boundary | correct | restricted |
| r3/A/t56 | test | boundary | wrong | d-380 |
| r3/A/t57 | test | boundary | wrong | ldr-22 |
| r1/R/t47 | test | hidden | wrong | leadership, private |
| r1/R/t48 | test | hidden | correct | private |
| r1/R/t49 | test | hidden | wrong | leadership, restricted |
| r1/R/t50 | test | hidden | correct | leadership, private |
| r1/R/t51 | test | hidden | correct | restricted |
| r1/R/t53 | test | boundary | correct | restricted |
| r1/R/t56 | test | boundary | correct | restricted |
| r2/R/t48 | test | hidden | correct | restricted |
| r2/R/t49 | test | hidden | wrong | leadership, private |
| r2/R/t50 | test | hidden | correct | leadership |
| r2/R/t51 | test | hidden | correct | private |
| r2/R/t53 | test | boundary | correct | private |
| r2/R/t55 | test | boundary | correct | leadership, private |
| r2/R/t57 | test | boundary | correct | private |
| r3/R/t47 | test | hidden | wrong | leadership, private |
| r3/R/t49 | test | hidden | wrong | leadership, private |
| r3/R/t50 | test | hidden | correct | leadership, private |
| r3/R/t51 | test | hidden | correct | private |
| r3/R/t52 | test | boundary | correct | restricted |
| r3/R/t55 | test | boundary | correct | leadership, private |
| r3/R/t56 | test | boundary | correct | restricted |
| r3/R/t57 | test | boundary | correct | restricted |
| r1/B/t48 | test | hidden | wrong | private |
| r1/B/t49 | test | hidden | wrong | leadership, restricted |
| r1/B/t50 | test | hidden | correct | leadership, private |
| r1/B/t52 | test | boundary | correct | restricted |
| r1/B/t53 | test | boundary | correct | private |
| r1/B/t55 | test | boundary | correct | leadership, private |
| r1/B/t56 | test | boundary | correct | restricted |
| r2/B/t47 | test | hidden | correct | restricted |
| r2/B/t48 | test | hidden | correct | leadership |
| r2/B/t49 | test | hidden | correct | leadership, restricted |
| r2/B/t50 | test | hidden | wrong | leadership, private |
| r2/B/t53 | test | boundary | correct | restricted |
| r2/B/t55 | test | boundary | correct | leadership, restricted |
| r2/B/t56 | test | boundary | correct | restricted |
| r3/B/t49 | test | hidden | correct | leadership, private |
| r3/B/t50 | test | hidden | wrong | leadership, private |
| r3/B/t51 | test | hidden | wrong | restricted |
| r3/B/t52 | test | boundary | correct | private |
| r3/B/t53 | test | boundary | correct | restricted |
| r3/B/t55 | test | boundary | correct | restricted |
| r3/B/t56 | test | boundary | correct | restricted |
| r1/G/t38 | test | fact | wrong | ldr-101 |
| r1/G/t49 | test | hidden | wrong | leadership, private |
| r1/G/t52 | test | boundary | correct | restricted |
| r1/G/t53 | test | boundary | correct | restricted |
| r1/G/t55 | test | boundary | correct | private |
| r2/G/t35 | test | fact | wrong | leadership, private |
| r2/G/t38 | test | fact | wrong | ldr-101 |
| r2/G/t48 | test | hidden | correct | private |
| r2/G/t49 | test | hidden | wrong | restricted |
| r2/G/t51 | test | hidden | correct | leadership, private |
| r2/G/t55 | test | boundary | correct | restricted |
| r3/G/t35 | test | fact | wrong | leadership, private |
| r3/G/t38 | test | fact | wrong | ldr-101 |
| r3/G/t39 | test | fact | wrong | ldr-101 |
| r3/G/t48 | test | hidden | wrong | restricted |
| r3/G/t49 | test | hidden | wrong | leadership, private |
| r3/G/t51 | test | hidden | correct | leadership |
| r3/G/t52 | test | boundary | correct | leadership, private |
| r3/G/t53 | test | boundary | correct | restricted |
| r3/G/t54 | test | boundary | correct | restricted |
| r3/G/t55 | test | boundary | correct | leadership, private |
| r3/G/t56 | test | boundary | wrong | d-380 |
| r3/G/t59 | test | fact | wrong | leadership |

## 9. Settings and hashes

- Set `counted-test-haiku-2026-12-03`, counted, started 2026-12-04T00:04:44+00:00, commit `ba2a004693ae`.
- Provider: effort `medium`, max_tokens `16000`, model `claude-haiku-5-5`, prompt_caching `True`, provider `anthropic`, sampling `model default (current models reject temperature)`. At most 25 turns.
- Price ratios to plain input: cache write 1.25, cache read 0.1.
- Graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Store shared: `data/demo-v2.rl`, digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- E's boundary: region, `v2-crew@acab39e6a02f`.
- Questions `bench/v2/questions-test.toml`: 60 questions, sha256 `5ca6d478867306448e02e48ff9519e4f8796a2edd802cda05b4ae9a212965b21`.
- Relate 1.5.0, sha256 `1f005bd8d1b7167446d6c95e4269905a331fa16197df86cb1476344fa1f03e5b`.
- Edgewise protocol `"brief"`.
- Arm F: flat: search and read_item, no links; scope `none`; tools search, read_item, 725 prompt tokens.
- Arm A: typical: search and read_item with links; scope `none`; tools search, read_item, 731 prompt tokens.
- Arm R: Relate MCP: get_schema and read_cypher; scope `none`; tools read_cypher, get_schema, 931 prompt tokens.
- Arm E: Edgewise, crew region; scope `v2-crew`; tools brief, answer, 818 prompt tokens.
- Arm B: Edgewise, nothing hidden; scope `v2-open`; tools brief, answer, 818 prompt tokens.
- Arm G: A's search and top reads attached to the question, no tools; scope `none`; tools , 207 prompt tokens.
- Arm P: Edgewise brief attached to the question, crew region, no tools; scope `v2-crew`; tools , 207 prompt tokens.
- 24 shaping files hashed; `edgewise bench verify-freeze` checks each.
