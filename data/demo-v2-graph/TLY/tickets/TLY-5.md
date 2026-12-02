---
_id: "Ticket:TLY-5"
_label: "Ticket"
body: "Replace floating point amounts with whole numbers of the smallest unit of each currency."
created: "2026-09-11T11:00:00Z"
key: "TLY-5"
priority: "high"
status: "in progress"
title: "Store money as integer minor units"
updated: "2026-11-21T15:20:00Z"
---

# TLY-5 Store money as integer minor units

Ticket in Billing (TLY). Status: in progress. Priority: high. Assigned to dario. Reported by dario. Created 2026-09-11, updated 2026-11-21.

Replace floating point amounts with whole numbers of the smallest unit of each currency.

## Links

- ASSIGNED_TO -> [Person:dario](../../people/dario.md) Dario Underhay
- BLOCKS -> [Ticket:TLY-2](TLY-2.md) Refunds are rounded to the wrong cent for JPY
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/money.md](../docs/money.md) Money and rounding
- REPORTED_BY -> [Person:dario](../../people/dario.md) Dario Underhay
- DECIDED_IN <- [Decision:D-22](../decisions/D-22.md) Money is stored as whole numbers of each currency's smallest unit, and refunds round half to even.
- FIXES <- [Commit:98fcf8a303](../commits/98fcf8a303.md) Store amounts as integer minor units (TLY-5)
