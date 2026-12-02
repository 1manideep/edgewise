---
_id: "Ticket:IDN-15"
_label: "Ticket"
body: "About 29 percent of requests to the lockout timer are affected since last week."
created: "2026-07-26T10:56:00Z"
key: "IDN-15"
priority: "low"
status: "done"
title: "Lockout timer skips the second factor"
updated: "2026-09-18T20:29:00Z"
---

# IDN-15 Lockout timer skips the second factor

Ticket in Accounts and sign-in (IDN). Status: done. Priority: low. Assigned to triage-bot. Reported by triage-bot. Created 2026-07-26, updated 2026-09-18.

About 29 percent of requests to the lockout timer are affected since last week.

## Links

- ASSIGNED_TO -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- BLOCKS <- [Ticket:IDN-211](IDN-211.md) Account deletion times out at the end of the month
- DECIDED_IN <- [Decision:D-408](../decisions/D-408.md) For the lockout timer, we ship a small fix now and a full fix next month.
- DECIDED_IN <- [Decision:D-581](../decisions/D-581.md) For the lockout timer, we add a limit and show a clear message.
- FIXES <- [Commit:1f0c19d4a9](../commits/1f0c19d4a9.md) IDN-15, IDN-61: simplify the lockout timer
- FIXES <- [Commit:5723ae3fea](../commits/5723ae3fea.md) Simplify the lockout timer (IDN-15)
- FIXES <- [Commit:e14d69a3ac](../commits/e14d69a3ac.md) Add a test for the lockout timer (IDN-15, IDN-168)
