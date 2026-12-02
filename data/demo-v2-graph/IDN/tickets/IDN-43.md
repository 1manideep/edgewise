---
_id: "Ticket:IDN-43"
_label: "Ticket"
body: "About 5 percent of requests to the role editor are affected since last week."
created: "2026-09-27T14:05:00Z"
key: "IDN-43"
priority: "high"
status: "done"
title: "Role editor times out at the end of the month"
updated: "2026-10-10T12:46:00Z"
---

# IDN-43 Role editor times out at the end of the month

Ticket in Accounts and sign-in (IDN). Status: done. Priority: high. Assigned to silas. Reported by yara. Created 2026-09-27, updated 2026-10-10.

About 5 percent of requests to the role editor are affected since last week.

## Links

- ASSIGNED_TO -> [Person:silas](../../people/silas.md) Silas Merriwick
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/login-history-overview.md](../docs/login-history-overview.md) How the login history works
- REPORTED_BY -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- BLOCKS <- [Ticket:IDN-150](IDN-150.md) Magic link loops back to the start
- BLOCKS <- [Ticket:IDN-32](IDN-32.md) Single sign-on fails on a slow network
- FIXES <- [Commit:0e43228f4a](../commits/0e43228f4a.md) Add a test for the role editor (IDN-36, IDN-43)
- FIXES <- [Commit:322327e33c](../commits/322327e33c.md) Refactor the role editor (IDN-43)
