<!-- bench-v2-top:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct, of 60 | Input tokens per question, median | Input tokens, worst question | Seconds per question, median | Private items handed to the model, per run |
|---|---|---|---|---|---|
| **P. Edgewise brief attached, no tools** | **56** | **401** | **752** | **1.8** | **0, 0, 0** |
| **E. Edgewise `brief` tool** | **55** (55 to 57) | **1,916** | **4,562** | **3.8** | **0, 0, 0** |
| A. Search and read tools | 51 (49 to 53) | 5,547 | 110,815 | 5.5 | 103, 102, 104 |
| R. Relate's own MCP server | 55 (54 to 58) | 10,370 | 40,091 | 5.7 | 17, 16, 16 |

<!-- bench-v2-top:end -->

<!-- bench-v2:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct (of 60) | Input tokens per question | Cost-weighted input | Tool calls | Seconds | Private items handed to the model, per run |
|---|---|---|---|---|---|---|
| F. Search and read, no links | 12 (12 to 13) | 6,539 (6,322 to 6,608) | 2,977 | 4 | 5.9 | 125 (118 to 130) |
| A. Search and read, every field and link | 51 (49 to 53) | 5,547 (5,176 to 5,547) | 3,077 | 3 | 5.5 | 103 (102 to 104) |
| R. Relate's own MCP server | 55 (54 to 58) | 10,370 (10,362 to 10,376) | 5,540 | 3 | 5.7 | 16 (16 to 17) |
| **E. Edgewise `brief` tool, crew region** | **55 (55 to 57)** | **1,916 (1,911 to 1,916)** | **1,388** | **2** | **3.8** | **0** |
| B. Edgewise `brief` tool, nothing hidden | 56 (53 to 56) | 1,921 (1,921 to 1,926) | 134 | 2 | 3.8 | 13 (13 to 14) |
| G. A's search and reads attached, no tools | 23 (22 to 23) | 3,318 | 4,146 | 6 | 2.1 | 261 |
| **P. Edgewise brief attached, no tools** | **56** | **401** | **401** | **1** | **1.8** | **0** |

<!-- bench-v2:end -->

<!-- bench-v2-hops:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Hops | Questions | F | A | R | E | B |
|---|---|---|---|---|---|---|
| 1 | 29 | 31 of 87 (36%) | 69 of 87 (79%) | 79 of 87 (91%) | 74 of 87 (85%) | 75 of 87 (86%) |
| 2 | 15 | 6 of 45 (13%) | 39 of 45 (87%) | 41 of 45 (91%) | 45 of 45 (100%) | 42 of 45 (93%) |
| 3 | 8 | 0 of 24 (0%) | 24 of 24 (100%) | 24 of 24 (100%) | 24 of 24 (100%) | 24 of 24 (100%) |
| 4 | 5 | 0 of 15 (0%) | 12 of 15 (80%) | 14 of 15 (93%) | 15 of 15 (100%) | 15 of 15 (100%) |
| 5 | 3 | 0 of 9 (0%) | 9 of 9 (100%) | 9 of 9 (100%) | 9 of 9 (100%) | 9 of 9 (100%) |

<!-- bench-v2-hops:end -->

<!-- bench-v2-haiku:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-haiku-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Arm | Correct (of 60) | Input tokens per question | Seconds | Private items handed to the model, per run |
|---|---|---|---|---|
| A. Search and read, every field and link | 57 (56 to 58) | 6,615 (6,366 to 6,634) | 4.4 | 119 (110 to 122) |
| R. Relate's own MCP server | 57 (55 to 58) | 12,228 (11,741 to 13,473) | 5.1 | 23 (22 to 28) |
| **E. Edgewise `brief` tool, crew region** | **57** | **1,922 (1,916 to 1,922)** | **3.3** | **0** |
| **P. Edgewise brief attached, no tools** | **58** | **401** | **1.7** | **0** |

<!-- bench-v2-haiku:end -->

<!-- bench-v2-notes:start -->
<!-- Written by `edgewise bench report-v2 --update-readme` from bench/results/counted-test-notes-2026-12-03/metrics-v2.json. Do not edit by hand. -->

| Per question | P | E | N |
|---|---|---|---|
| Correct (of 60) | 57 | 56 (56 to 57) | 57 (57 to 58) |
| Seconds, median | 1.8 | 3.8 | 5.1 |
| Input tokens, median | 401 | 1,916 | 6,934 |
| Input tokens, mean | 403 | 2,021 | 12,180 |
| Input tokens, largest | 752 | 4,554 | 127,082 |

<!-- bench-v2-notes:end -->
