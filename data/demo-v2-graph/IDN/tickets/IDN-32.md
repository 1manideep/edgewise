---
_id: "Ticket:IDN-32"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the single sign-on right now."
created: "2026-06-06T05:12:00Z"
key: "IDN-32"
priority: "lowest"
status: "in progress"
title: "Single sign-on fails on a slow network"
updated: "2026-07-11T07:00:00Z"
---

# IDN-32 Single sign-on fails on a slow network

Ticket in Accounts and sign-in (IDN). Status: in progress. Priority: lowest. Assigned to sefa. Reported by silas. Created 2026-06-06, updated 2026-07-11.

Came up in the weekly review. Nobody owns the single sign-on right now.

## Links

- ASSIGNED_TO -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- BLOCKS -> [Ticket:IDN-221](IDN-221.md) Password reset expires too early
- BLOCKS -> [Ticket:IDN-43](IDN-43.md) Role editor times out at the end of the month
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- BLOCKS <- [Ticket:IDN-209](IDN-209.md) Recovery code uses the wrong time zone
- BLOCKS <- [Ticket:IDN-95](IDN-95.md) Account deletion accepts an expired code
- DECIDED_IN <- [Decision:D-395](../decisions/D-395.md) For the single sign-on, we ship a small fix now and a full fix next month.
- DECIDED_IN <- [Decision:D-528](../decisions/D-528.md) For the single sign-on, we measure it for a week before deciding.
- FIXES <- [Commit:c1ce9a8e29](../commits/c1ce9a8e29.md) Handle the single sign-on (IDN-32, IDN-222)
