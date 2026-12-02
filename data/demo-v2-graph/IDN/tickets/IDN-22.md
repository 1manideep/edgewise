---
_id: "Ticket:IDN-22"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the single sign-on."
created: "2026-10-25T15:37:00Z"
key: "IDN-22"
priority: "highest"
status: "in review"
title: "Single sign-on loops back to the start"
updated: "2026-11-11T02:26:00Z"
---

# IDN-22 Single sign-on loops back to the start

Ticket in Accounts and sign-in (IDN). Status: in review. Priority: highest. Assigned to qa-bot. Reported by silas. Created 2026-10-25, updated 2026-11-11.

Happens only for some accounts. Logs show nothing unusual around the single sign-on.

## Links

- ASSIGNED_TO -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- BLOCKS -> [Ticket:IDN-143](IDN-143.md) Invite email uses the wrong time zone
- BLOCKS -> [Ticket:IDN-235](IDN-235.md) Role editor uses the wrong time zone
- BLOCKS -> [Ticket:IDN-97](IDN-97.md) Login history uses the wrong time zone
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- BLOCKS <- [Ticket:IDN-199](IDN-199.md) Profile page breaks on empty results
- DECIDED_IN <- [Decision:D-461](../decisions/D-461.md) For the single sign-on, we add a limit and show a clear message.
- FIXES <- [Commit:07f3add597](../commits/07f3add597.md) Add a test for the single sign-on (IDN-22)
- FIXES <- [Commit:6e946bda5d](../commits/6e946bda5d.md) Add a test for the single sign-on (IDN-22)
- FIXES <- [Commit:8dcdd1bfe0](../commits/8dcdd1bfe0.md) Add a test for the single sign-on (IDN-22, IDN-139)
- FIXES <- [Commit:c87759a46b](../commits/c87759a46b.md) Clean up single sign-on handling (IDN-22)
