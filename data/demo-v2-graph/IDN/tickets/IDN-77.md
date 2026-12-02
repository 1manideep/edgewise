---
_id: "Ticket:IDN-77"
_label: "Ticket"
body: "Only on the largest accounts. The login history works for everyone else."
created: "2026-11-18T11:36:00Z"
key: "IDN-77"
priority: "highest"
status: "done"
title: "Login history times out at the end of the month"
updated: "2026-11-21T13:57:00Z"
---

# IDN-77 Login history times out at the end of the month

Ticket in Accounts and sign-in (IDN). Status: done. Priority: highest. Assigned to yara. Reported by sefa. Created 2026-11-18, updated 2026-11-21.

Only on the largest accounts. The login history works for everyone else.

## Links

- ASSIGNED_TO -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- BLOCKS -> [Ticket:IDN-225](IDN-225.md) Lockout timer fails on a slow network
- BLOCKS -> [Ticket:IDN-39](IDN-39.md) Profile page ignores the lockout
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- DECIDED_IN <- [Decision:D-571](../decisions/D-571.md) For the login history, we ship a small fix now and a full fix next month.
- FIXES <- [Commit:49b5fdde79](../commits/49b5fdde79.md) Guard the login history (IDN-223, IDN-77)
- FIXES <- [Commit:95d3833591](../commits/95d3833591.md) Fix the login history (IDN-77)
