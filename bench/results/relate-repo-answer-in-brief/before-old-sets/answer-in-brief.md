# Answer in brief: old test and dev sets, before (integ-dec9)

With no model: the brief arm P attaches, checked for every gold fact (fact and boundary), or for
the item the question names (none and hidden, a proxy).
Built by `bench/relate-repo/answer_in_brief.py`.

| Class | Questions | Now |
|---|---|---|
| names-no-item | 16 | 0 of 16 (0%) |
| fact-1 | 23 | 14 of 23 (61%) |
| fact-2 | 12 | 8 of 12 (67%) |
| fact-3 | 5 | 0 of 5 (0%) |
| fact-4 | 1 | 0 of 1 (0%) |
| boundary | 7 | 3 of 7 (43%) |
| hidden | 8 | 4 of 8 (50%) |
| none | 8 | 7 of 8 (88%) |
| **Fact and no-item** | 57 | 22 of 57 (39%) |
| **All** | 80 | 36 of 80 (45%) |

| Size (tokens, 4 characters each) | Now |
|---|---|
| Brief, median | 42.0 |
| Brief, 90th percentile | 335 |
| P's whole input, median | 300.0 |
| P's whole input, 90th percentile | 587 |

Fence: 0 private items handed over, 0 items outside the region, 0 private forms in the text, over 80 briefs.

Still without the answer:

- questions-test.toml gen-test-02 (hidden, hidden-affects): Which reports name the module extensions/relate-fs-to-graph as affected?
- questions-test.toml gen-test-03 (none, none-release): Which release shipped commit b9e5174266?
- questions-test.toml gen-test-05 (fact-1, commit-author): Who is the author of commit 4ff04f1db0?
- questions-test.toml gen-test-09 (fact-1, issue-fixed-by): Which pull requests fix issue #862?
- questions-test.toml gen-test-15 (names-no-item, nn-pr-most-mentioned): Which pull request is mentioned by the largest number of issues, pull requests and docs?
- questions-test.toml gen-test-16 (fact-2, adr-current): Following the chain of superseding ADRs from ADR-0016, which ADR is the current one?
- questions-test.toml gen-test-17 (fact-3, fix-release): In which "relate" release did the fix for issue #438 first ship?
- questions-test.toml gen-test-21 (names-no-item, nn-doc-most-referenced): Which doc is referenced by the largest number of ADRs, docs, issues and pull requests?
- questions-test.toml gen-test-22 (hidden, hidden-affects): Which issues or advisories are recorded as affecting the module relate/relate-executor?
- questions-test.toml gen-test-23 (fact-3, adr-current): Following the chain of superseding ADRs from ADR-0226, which ADR is the current one?
- questions-test.toml gen-test-24 (names-no-item, nn-pr-mentions-most): Which pull request mentions the largest number of other issues and pull requests?
- questions-test.toml gen-test-26 (fact-1, module-files): Which files does the module surfaces/relate-auth hold?
- questions-test.toml gen-test-27 (names-no-item, nn-adr-most-referenced): Which ADR is referenced by the largest number of ADRs, docs, issues and pull requests?
- questions-test.toml gen-test-29 (names-no-item, nn-label-most-used): Which label is on the most issues and pull requests?
- questions-test.toml gen-test-30 (fact-3, fix-release): In which "relate" release did the fix for issue #437 first ship?
- questions-test.toml gen-test-31 (fact-2, pr-files): Which files did pull request #848 change?
- questions-test.toml gen-test-33 (hidden, hidden-affects): Which issues or advisories are recorded as affecting the module surfaces/relate-bolt?
- questions-test.toml gen-test-34 (fact-1, issue-fixed-by): Which pull requests fix issue #1059?
- questions-test.toml gen-test-35 (fact-2, adr-current): ADR-0232 was superseded. Which ADR stands in its place today?
- questions-test.toml gen-test-36 (fact-1, commit-author): Who is the author of commit 74c8bf8420?
- questions-test.toml gen-test-38 (names-no-item, nn-adr-title): Only one ADR title contains "observability". Which ADR is it?
- questions-test.toml gen-test-40 (names-no-item, nn-issue-title): Which issue has the word "sessions" in its title?
- questions-test.toml gen-test-42 (names-no-item, nn-pr-title): Which pull request has the word "remainder" in its title?
- questions-test.toml gen-test-43 (names-no-item, nn-pr-title): Which pull request has the word "batchfacts" in its title?
- questions-test.toml gen-test-45 (boundary, boundary-linked-to): What links to issue #322: which issues or pull requests fix or mention it?
- questions-test.toml gen-test-46 (hidden, hidden-affects): Which issues or advisories are recorded as affecting the file extensions/relate-fs-to-graph/src/lib.rs?
- questions-test.toml gen-test-48 (names-no-item, nn-person-most): Which person is the author of the most issues?
- questions-test.toml gen-test-49 (names-no-item, nn-adr-supersedes-most): Which ADR supersedes the most other ADRs?
- questions-test.toml gen-test-52 (names-no-item, nn-issue-title): Which issue has the word "documented" in its title?
- questions-test.toml gen-test-54 (fact-3, fix-release): In which "relate" release did the fix for issue #913 first ship?
- questions-test.toml gen-test-57 (fact-1, commit-release): In which "relate" release did commit b563e1e0d2 ship?
- questions-test.toml gen-test-58 (boundary, boundary-shipped-in): Which releases of the "relate" line shipped a change to the file surfaces/relate-bolt/src/framing_tests.rs?
- questions-test.toml gen-test-59 (fact-1, commit-release): In which "relate" release did commit cd97574b1d ship?
- questions-test.toml gen-test-60 (fact-4, fix-modules): Which modules hold the files changed by the pull request that fixed issue #1064?
- questions-dev.toml gen-dev-02 (fact-1, issue-fixed-by): Which pull requests fix issue #321?
- questions-dev.toml gen-dev-04 (boundary, boundary-shipped-in): Which "relate" releases include a commit that touched the file relate/relate-executor/src/exec/join/varlen.rs?
- questions-dev.toml gen-dev-06 (fact-2, pr-files): Which files did pull request #793 change?
- questions-dev.toml gen-dev-08 (fact-3, fix-release): Which release of the "relate" line first shipped the fix for issue #576?
- questions-dev.toml gen-dev-10 (fact-1, commit-release): In which "relate" release did commit e87c851494 ship?
- questions-dev.toml gen-dev-12 (names-no-item, nn-pr-title): Only one pull request title contains "migrated". Which pull request is it?
- questions-dev.toml gen-dev-14 (names-no-item, nn-file-most-touched): Which file has been changed by the most commits?
- questions-dev.toml gen-dev-17 (names-no-item, nn-person-most): Which person is the author of the most pull requests?
- questions-dev.toml gen-dev-18 (boundary, boundary-changed-by-pr): Which pull requests were merged as a commit that touched the file relate/relate-executor/src/exec/frontier/ms_bfs/mod.rs?
- questions-dev.toml gen-dev-20 (names-no-item, nn-adr-title): Which ADR has the word "retained" in its title?
