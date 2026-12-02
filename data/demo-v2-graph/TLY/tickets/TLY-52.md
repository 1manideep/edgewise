---
_id: "Ticket:TLY-52"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the payout report right now."
created: "2026-08-02T08:44:00Z"
key: "TLY-52"
priority: "low"
status: "in review"
title: "Payout report uses the wrong time zone"
updated: "2026-09-13T13:54:00Z"
---

# TLY-52 Payout report uses the wrong time zone

Ticket in Billing (TLY). Status: in review. Priority: low. Assigned to research-bot. Reported by priya. Created 2026-08-02, updated 2026-09-13.

Came up in the weekly review. Nobody owns the payout report right now.

## Links

- ASSIGNED_TO -> [Person:research-bot](../../people/research-bot.md) Research Bot
- BLOCKS -> [Ticket:TLY-231](TLY-231.md) Invoice PDF shows the wrong currency
- BLOCKS -> [Ticket:TLY-56](TLY-56.md) Usage meter shows the wrong currency
- BLOCKS -> [Ticket:TLY-97](TLY-97.md) Billing email misses the VAT number
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REPORTED_BY -> [Person:priya](../../people/priya.md) Priya Pennyweather
- DECIDED_IN <- [Decision:D-239](../decisions/D-239.md) For the payout report, we ship a small fix now and a full fix next month.
- DECIDED_IN <- [Decision:D-287](../decisions/D-287.md) For the payout report, we write a failing test before changing anything.
- FIXES <- [Commit:1a1e1e9799](../commits/1a1e1e9799.md) Add a test for the payout report (TLY-52, TLY-107)
- FIXES <- [Commit:5508c6397c](../commits/5508c6397c.md) Simplify payout report handling (TLY-52)
- RELATES_TO <- [Ticket:TLY-24](TLY-24.md) Credit note uses the wrong time zone
- RELATES_TO <- [Ticket:TLY-50](TLY-50.md) Currency rounding is wrong for annual plans
