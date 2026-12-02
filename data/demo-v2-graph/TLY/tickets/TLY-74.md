---
_id: "Ticket:TLY-74"
_label: "Ticket"
body: "Two customers asked about this on the same day. Both use the payment retry every day."
created: "2026-07-20T09:42:00Z"
key: "TLY-74"
priority: "high"
status: "backlog"
title: "Payment retry skips zero amounts"
updated: "2026-08-09T07:19:00Z"
---

# TLY-74 Payment retry skips zero amounts

Ticket in Billing (TLY). Status: backlog. Priority: high. Assigned to priya. Reported by index-bot. Created 2026-07-20, updated 2026-08-09.

Two customers asked about this on the same day. Both use the payment retry every day.

## Links

- ASSIGNED_TO -> [Person:priya](../../people/priya.md) Priya Pennyweather
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/payout-report-overview.md](../docs/payout-report-overview.md) How the payout report works
- REPORTED_BY -> [Person:index-bot](../../people/index-bot.md) Index Bot
- BLOCKS <- [Ticket:TLY-175](TLY-175.md) Billing email fails for some cards
- BLOCKS <- [Ticket:TLY-29](TLY-29.md) Usage meter skips zero amounts
- DECIDED_IN <- [Decision:D-243](../decisions/D-243.md) For the payment retry, we write a failing test before changing anything.
- RELATES_TO <- [Ticket:TLY-223](TLY-223.md) Payment retry fails on a slow network
