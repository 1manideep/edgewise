---
_id: "Ticket:IDN-54"
_label: "Ticket"
body: "Only on the largest accounts. The role editor works for everyone else."
created: "2026-06-25T18:57:00Z"
key: "IDN-54"
priority: "high"
status: "open"
title: "Role editor loops back to the start"
updated: "2026-08-21T11:56:00Z"
---

# IDN-54 Role editor loops back to the start

Ticket in Accounts and sign-in (IDN). Status: open. Priority: high. Assigned to qa-bot. Reported by triage-bot. Created 2026-06-25, updated 2026-08-21.

Only on the largest accounts. The role editor works for everyone else.

## Links

- ASSIGNED_TO -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/role-editor-overview.md](../docs/role-editor-overview.md) How the role editor works
- REPORTED_BY -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- BLOCKS <- [Ticket:IDN-149](IDN-149.md) Audit log export times out at the end of the month
- BLOCKS <- [Ticket:IDN-213](IDN-213.md) Two-factor prompt signs the user out
- BLOCKS <- [Ticket:IDN-56](IDN-56.md) Single sign-on locks out the wrong user
- FIXES <- [Commit:ce15583edb](../commits/ce15583edb.md) Add a test for the role editor (IDN-54)
- RELATES_TO <- [Ticket:IDN-76](IDN-76.md) Login history fails on a slow network
