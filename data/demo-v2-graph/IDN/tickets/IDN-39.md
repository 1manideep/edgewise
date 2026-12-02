---
_id: "Ticket:IDN-39"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the profile page right now."
created: "2026-03-20T00:52:00Z"
key: "IDN-39"
priority: "medium"
status: "done"
title: "Profile page ignores the lockout"
updated: "2026-03-31T04:04:00Z"
---

# IDN-39 Profile page ignores the lockout

Ticket in Accounts and sign-in (IDN). Status: done. Priority: medium. Assigned to delia. Reported by yara. Created 2026-03-20, updated 2026-03-31.

Came up in the weekly review. Nobody owns the profile page right now.

## Links

- ASSIGNED_TO -> [Person:delia](../../people/delia.md) Delia Rookhaven
- BLOCKS -> [Ticket:IDN-84](IDN-84.md) Two-factor prompt locks out the wrong user
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- BLOCKS <- [Ticket:IDN-160](IDN-160.md) Sign in screen shows stale data
- BLOCKS <- [Ticket:IDN-6](IDN-6.md) Invite email expires too early
- BLOCKS <- [Ticket:IDN-77](IDN-77.md) Login history times out at the end of the month
- DECIDED_IN <- [Decision:D-189](../decisions/D-189.md) For the profile page, we measure it for a week before deciding.
- FIXES <- [Commit:8c5c38656e](../commits/8c5c38656e.md) Log profile page handling (IDN-39)
- FIXES <- [Commit:e1724669a4](../commits/e1724669a4.md) IDN-39, IDN-146: speed up the profile page
- RELATES_TO <- [Ticket:IDN-134](IDN-134.md) Invite email breaks on empty results
