---
_id: "Ticket:IDN-79"
_label: "Ticket"
body: "About 13 percent of requests to the session token are affected since last week."
created: "2026-06-06T16:37:00Z"
key: "IDN-79"
priority: "lowest"
status: "in review"
title: "Session token shows the wrong account"
updated: "2026-07-27T11:08:00Z"
---

# IDN-79 Session token shows the wrong account

Ticket in Accounts and sign-in (IDN). Status: in review. Priority: lowest. Assigned to delia. Reported by yara. Created 2026-06-06, updated 2026-07-27.

About 13 percent of requests to the session token are affected since last week.

## Links

- ASSIGNED_TO -> [Person:delia](../../people/delia.md) Delia Rookhaven
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/audit-log-export-debugging.md](../docs/audit-log-export-debugging.md) Debugging the audit log export
- REPORTED_BY -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- DECIDED_IN <- [Decision:D-171](../decisions/D-171.md) For the session token, we remove the option instead of fixing it.
- FIXES <- [Commit:347a93c2e8](../commits/347a93c2e8.md) Add a test for the session token (IDN-79, IDN-220)
- FIXES <- [Commit:eb5bc9fc8f](../commits/eb5bc9fc8f.md) Retry the session token (IDN-79)
