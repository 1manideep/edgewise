---
_id: "Ticket:IDN-71"
_label: "Ticket"
body: "Support has a workaround, but it takes them ten minutes each time."
created: "2026-09-14T03:07:00Z"
key: "IDN-71"
priority: "low"
status: "in review"
title: "Lockout timer ignores the lockout"
updated: "2026-11-13T00:35:00Z"
---

# IDN-71 Lockout timer ignores the lockout

Ticket in Accounts and sign-in (IDN). Status: in review. Priority: low. Assigned to qa-bot. Reported by silas. Created 2026-09-14, updated 2026-11-13.

Support has a workaround, but it takes them ten minutes each time.

## Links

- ASSIGNED_TO -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- BLOCKS <- [Ticket:IDN-166](IDN-166.md) Single sign-on shows the account email to strangers
- DECIDED_IN <- [Decision:D-529](../decisions/D-529.md) For the lockout timer, we turn it off for the largest accounts until it is fixed.
- FIXES <- [Commit:6bdd5919d8](../commits/6bdd5919d8.md) Add a test for the lockout timer (IDN-71, IDN-99)
