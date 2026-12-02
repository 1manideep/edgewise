---
_id: "Ticket:IDN-3"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the login history right now."
created: "2026-06-01T12:42:00Z"
key: "IDN-3"
priority: "lowest"
status: "in review"
title: "Login history loops back to the start"
updated: "2026-07-10T08:29:00Z"
---

# IDN-3 Login history loops back to the start

Ticket in Accounts and sign-in (IDN). Status: in review. Priority: lowest. Assigned to triage-bot. Reported by yara. Created 2026-06-01, updated 2026-07-10.

Came up in the weekly review. Nobody owns the login history right now.

## Links

- ASSIGNED_TO -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- BLOCKS -> [Ticket:IDN-126](IDN-126.md) Invite email loops back to the start
- BLOCKS -> [Ticket:IDN-158](IDN-158.md) Magic link shows the account email to strangers
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/magic-link-runbook.md](../docs/magic-link-runbook.md) Magic link runbook
- REPORTED_BY -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- BLOCKS <- [Ticket:IDN-11](IDN-11.md) Account deletion fails on a slow network
- BLOCKS <- [Ticket:IDN-222](IDN-222.md) Single sign-on fails for long email addresses
- BLOCKS <- [Ticket:IDN-235](IDN-235.md) Role editor uses the wrong time zone
- FIXES <- [Commit:3d225d2f0e](../commits/3d225d2f0e.md) Guard login history handling (IDN-3)
- FIXES <- [Commit:cd6e1f1399](../commits/cd6e1f1399.md) Refactor the login history (IDN-196, IDN-3)
- RELATES_TO <- [Ticket:IDN-93](IDN-93.md) Recovery code shows stale data
