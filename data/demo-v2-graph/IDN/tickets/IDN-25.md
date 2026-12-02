---
_id: "Ticket:IDN-25"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the password reset."
created: "2026-06-12T21:54:00Z"
key: "IDN-25"
priority: "medium"
status: "cancelled"
title: "Password reset fails on a slow network"
updated: "2026-07-12T01:54:00Z"
---

# IDN-25 Password reset fails on a slow network

Ticket in Accounts and sign-in (IDN). Status: cancelled. Priority: medium. Assigned to yara. Reported by ines. Created 2026-06-12, updated 2026-07-12.

Happens only for some accounts. Logs show nothing unusual around the password reset.

## Links

- ASSIGNED_TO -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- BLOCKS -> [Ticket:TLY-41](../../TLY/tickets/TLY-41.md) Plan change page shows the wrong currency
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/password-reset-overview.md](../docs/password-reset-overview.md) How the password reset works
- RELATES_TO -> [Ticket:IDN-143](IDN-143.md) Invite email uses the wrong time zone
- REPORTED_BY -> [Person:ines](../../people/ines.md) Ines Fallowmere
- FIXES <- [Commit:25bc8075bb](../commits/25bc8075bb.md) Add a test for the password reset (IDN-35, IDN-25)
