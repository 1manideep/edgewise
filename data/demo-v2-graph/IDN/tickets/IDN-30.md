---
_id: "Ticket:IDN-30"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the lockout timer."
created: "2026-08-24T22:55:00Z"
key: "IDN-30"
priority: "medium"
status: "open"
title: "Lockout timer breaks on empty results"
updated: "2026-09-30T12:08:00Z"
---

# IDN-30 Lockout timer breaks on empty results

Ticket in Accounts and sign-in (IDN). Status: open. Priority: medium. Assigned to silas. Reported by ines. Created 2026-08-24, updated 2026-09-30.

Happens only for some accounts. Logs show nothing unusual around the lockout timer.

## Links

- ASSIGNED_TO -> [Person:silas](../../people/silas.md) Silas Merriwick
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/lockout-timer-overview.md](../docs/lockout-timer-overview.md) How the lockout timer works
- REPORTED_BY -> [Person:ines](../../people/ines.md) Ines Fallowmere
- BLOCKS <- [Ticket:IDN-101](IDN-101.md) Session token locks out the wrong user
- BLOCKS <- [Ticket:IDN-240](IDN-240.md) Login history repeats after a reset
- BLOCKS <- [Ticket:IDN-84](IDN-84.md) Two-factor prompt locks out the wrong user
- FIXES <- [Commit:45036f630d](../commits/45036f630d.md) Add a test for the lockout timer (IDN-30)
- FIXES <- [Commit:cb0c9d0189](../commits/cb0c9d0189.md) Add a test for the lockout timer (IDN-30)
- FIXES <- [Commit:e99bb1cb1c](../commits/e99bb1cb1c.md) Handle the lockout timer (IDN-30)
- RELATES_TO <- [Ticket:IDN-162](IDN-162.md) Invite email shows stale data
