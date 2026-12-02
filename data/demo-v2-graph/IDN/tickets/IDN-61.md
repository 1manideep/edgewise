---
_id: "Ticket:IDN-61"
_label: "Ticket"
body: "The fix looks small, but the lockout timer has no tests yet."
created: "2026-08-03T00:19:00Z"
key: "IDN-61"
priority: "high"
status: "cancelled"
title: "Lockout timer accepts an expired code"
updated: "2026-09-23T06:33:00Z"
---

# IDN-61 Lockout timer accepts an expired code

Ticket in Accounts and sign-in (IDN). Status: cancelled. Priority: high. Assigned to delia. Reported by asha. Created 2026-08-03, updated 2026-09-23.

The fix looks small, but the lockout timer has no tests yet.

## Links

- ASSIGNED_TO -> [Person:delia](../../people/delia.md) Delia Rookhaven
- BLOCKS -> [Ticket:IDN-150](IDN-150.md) Magic link loops back to the start
- BLOCKS -> [Ticket:IDN-161](IDN-161.md) Magic link is slow for large accounts
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/lockout-timer-limits.md](../docs/lockout-timer-limits.md) Lockout timer limits
- REPORTED_BY -> [Person:asha](../../people/asha.md) Asha Larchmere
- FIXES <- [Commit:1f0c19d4a9](../commits/1f0c19d4a9.md) IDN-15, IDN-61: simplify the lockout timer
- RELATES_TO <- [Ticket:IDN-186](IDN-186.md) Invite email shows the wrong account
