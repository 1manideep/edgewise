---
_id: "Ticket:IDN-2"
_label: "Ticket"
body: "The fix looks small, but the audit log export has no tests yet."
created: "2026-06-25T05:53:00Z"
key: "IDN-2"
priority: "medium"
status: "done"
title: "Audit log export expires too early"
updated: "2026-07-01T01:16:00Z"
---

# IDN-2 Audit log export expires too early

Ticket in Accounts and sign-in (IDN). Status: done. Priority: medium. Assigned to qa-bot. Reported by silas. Created 2026-06-25, updated 2026-07-01.

The fix looks small, but the audit log export has no tests yet.

## Links

- ASSIGNED_TO -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- BLOCKS -> [Ticket:IDN-151](IDN-151.md) Password reset shows stale data
- BLOCKS -> [Ticket:IDN-160](IDN-160.md) Sign in screen shows stale data
- BLOCKS -> [Ticket:IDN-166](IDN-166.md) Single sign-on shows the account email to strangers
- BLOCKS -> [Ticket:IDN-195](IDN-195.md) Invite email shows the account email to strangers
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- BLOCKS <- [Ticket:IDN-108](IDN-108.md) Magic link fails on a slow network
- DECIDED_IN <- [Decision:D-311](../decisions/D-311.md) For the audit log export, we measure it for a week before deciding.
- FIXES <- [Commit:50e24097d8](../commits/50e24097d8.md) IDN-2: speed up the audit log export
- FIXES <- [Commit:c9922a0b5a](../commits/c9922a0b5a.md) IDN-2: clean up the audit log export
