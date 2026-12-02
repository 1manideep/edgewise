---
_id: "Ticket:IDN-47"
_label: "Ticket"
body: "Low impact, but it confuses people every time it happens."
created: "2026-11-02T21:42:00Z"
key: "IDN-47"
priority: "lowest"
status: "in review"
title: "API keys page uses the wrong time zone"
updated: "2026-11-15T20:42:00Z"
---

# IDN-47 API keys page uses the wrong time zone

Ticket in Accounts and sign-in (IDN). Status: in review. Priority: lowest. Not assigned. Reported by silas. Created 2026-11-02, updated 2026-11-15.

Low impact, but it confuses people every time it happens.

## Links

- BLOCKS -> [Ticket:IDN-197](IDN-197.md) Recovery code signs the user out
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/api-keys-page-debugging.md](../docs/api-keys-page-debugging.md) Debugging the API keys page
- REPORTED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- BLOCKS <- [Ticket:IDN-110](IDN-110.md) Profile page loops back to the start
- BLOCKS <- [Ticket:IDN-220](IDN-220.md) Session token repeats after a reset
- DECIDED_IN <- [Decision:D-560](../decisions/D-560.md) For the API keys page, we rewrite it as a background job.
- FIXES <- [Commit:38113fef4a](../commits/38113fef4a.md) Retry API keys page handling (IDN-47)
- FIXES <- [Commit:a773aebb7a](../commits/a773aebb7a.md) IDN-47: retry the API keys page
- RELATES_TO <- [Ticket:IDN-149](IDN-149.md) Audit log export times out at the end of the month
