---
_id: "Ticket:TLY-38"
_label: "Ticket"
body: "Support has a workaround, but it takes them ten minutes each time."
created: "2026-08-28T13:16:00Z"
key: "TLY-38"
priority: "medium"
status: "in progress"
title: "Dunning email is wrong for annual plans"
updated: "2026-09-22T17:09:00Z"
---

# TLY-38 Dunning email is wrong for annual plans

Ticket in Billing (TLY). Status: in progress. Priority: medium. Assigned to dario. Reported by research-bot. Created 2026-08-28, updated 2026-09-22.

Support has a workaround, but it takes them ten minutes each time.

## Links

- ASSIGNED_TO -> [Person:dario](../../people/dario.md) Dario Underhay
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/dunning-email-runbook.md](../docs/dunning-email-runbook.md) Dunning email runbook
- RELATES_TO -> [Ticket:TLY-183](TLY-183.md) Payout report skips zero amounts
- REPORTED_BY -> [Person:research-bot](../../people/research-bot.md) Research Bot
- DECIDED_IN <- [Decision:D-342](../decisions/D-342.md) For the dunning email, we keep the current behavior and document it.
- DECIDED_IN <- [Decision:D-445](../decisions/D-445.md) For the dunning email, we roll it out to ten percent of accounts first.
- FIXES <- [Commit:0aca233aeb](../commits/0aca233aeb.md) Guard dunning email handling (TLY-38)
- RELATES_TO <- [Ticket:TLY-128](TLY-128.md) Refund fails on a slow network
