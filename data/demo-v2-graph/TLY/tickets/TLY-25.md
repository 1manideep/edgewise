---
_id: "Ticket:TLY-25"
_label: "Ticket"
body: "The fix looks small, but the refund has no tests yet."
created: "2026-04-24T13:08:00Z"
key: "TLY-25"
priority: "low"
status: "done"
title: "Refund is wrong for annual plans"
updated: "2026-05-14T23:40:00Z"
---

# TLY-25 Refund is wrong for annual plans

Ticket in Billing (TLY). Status: done. Priority: low. Not assigned. Reported by delia. Created 2026-04-24, updated 2026-05-14.

The fix looks small, but the refund has no tests yet.

## Links

- BLOCKS -> [Ticket:TLY-123](TLY-123.md) Coupon times out at the end of the month
- BLOCKS -> [Ticket:TLY-132](TLY-132.md) Billing email breaks on a plan change
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- RELATES_TO -> [Ticket:TLY-180](TLY-180.md) Tax line skips zero amounts
- REPORTED_BY -> [Person:delia](../../people/delia.md) Delia Rookhaven
- BLOCKS <- [Ticket:TLY-179](TLY-179.md) Receipt breaks on empty results
- BLOCKS <- [Ticket:TLY-84](TLY-84.md) Tax line breaks on a plan change
- FIXES <- [Commit:71c8d83073](../commits/71c8d83073.md) TLY-25, TLY-207: handle the refund
- FIXES <- [Commit:f4b10e1bb1](../commits/f4b10e1bb1.md) Log the refund (TLY-25)
- FIXES <- [Commit:f95a44ca9c](../commits/f95a44ca9c.md) Retry refund handling (TLY-25)
