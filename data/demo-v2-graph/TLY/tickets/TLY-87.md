---
_id: "Ticket:TLY-87"
_label: "Ticket"
body: "Low impact, but it confuses people every time it happens."
created: "2026-07-03T00:36:00Z"
key: "TLY-87"
priority: "high"
status: "done"
title: "Refund times out at the end of the month"
updated: "2026-08-14T07:34:00Z"
---

# TLY-87 Refund times out at the end of the month

Ticket in Billing (TLY). Status: done. Priority: high. Assigned to research-bot. Reported by kit. Created 2026-07-03, updated 2026-08-14.

Low impact, but it confuses people every time it happens.

## Links

- ASSIGNED_TO -> [Person:research-bot](../../people/research-bot.md) Research Bot
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/search/ranking-debugging.md](../../SRH/docs/ranking-debugging.md) Debugging the ranking
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- BLOCKS <- [Ticket:TLY-201](TLY-201.md) Usage meter counts a trial day twice
- DECIDED_IN <- [Decision:D-539](../decisions/D-539.md) For the refund, we rewrite it as a background job.
- FIXES <- [Commit:985b25b23f](../commits/985b25b23f.md) Clean up refund handling (TLY-87, TLY-209)
- FIXES <- [Commit:d3e0153174](../commits/d3e0153174.md) TLY-87, TLY-195: clean up the refund
