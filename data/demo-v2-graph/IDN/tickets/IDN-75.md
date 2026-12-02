---
_id: "Ticket:IDN-75"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the session token."
created: "2026-04-20T02:40:00Z"
key: "IDN-75"
priority: "low"
status: "done"
title: "Session token ignores the lockout"
updated: "2026-06-04T11:48:00Z"
---

# IDN-75 Session token ignores the lockout

Ticket in Accounts and sign-in (IDN). Status: done. Priority: low. Assigned to sefa. Reported by ines. Created 2026-04-20, updated 2026-06-04.

Happens only for some accounts. Logs show nothing unusual around the session token.

## Links

- ASSIGNED_TO -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- RELATES_TO -> [Ticket:IDN-136](IDN-136.md) Login history signs the user out
- REPORTED_BY -> [Person:ines](../../people/ines.md) Ines Fallowmere
- DECIDED_IN <- [Decision:D-141](../decisions/D-141.md) For the session token, we ship a small fix now and a full fix next month.
- DECIDED_IN <- [Decision:D-414](../decisions/D-414.md) For the session token, we remove the option instead of fixing it.
- RELATES_TO <- [Ticket:IDN-70](IDN-70.md) API keys page loops back to the start
