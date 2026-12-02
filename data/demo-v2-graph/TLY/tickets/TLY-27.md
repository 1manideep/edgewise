---
_id: "Ticket:TLY-27"
_label: "Ticket"
body: "The fix looks small, but the payment retry has no tests yet."
created: "2026-08-16T18:25:00Z"
key: "TLY-27"
priority: "low"
status: "done"
title: "Payment retry misses the VAT number"
updated: "2026-09-30T04:56:00Z"
---

# TLY-27 Payment retry misses the VAT number

Ticket in Billing (TLY). Status: done. Priority: low. Not assigned. Reported by delia. Created 2026-08-16, updated 2026-09-30.

The fix looks small, but the payment retry has no tests yet.

## Links

- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/platform/canary-deploy-debugging.md](../../OPS/docs/canary-deploy-debugging.md) Debugging the canary deploy
- RELATES_TO -> [Ticket:TLY-134](TLY-134.md) Refund is late by a day
- RELATES_TO -> [Ticket:TLY-16](TLY-16.md) Tax line misses the VAT number
- REPORTED_BY -> [Person:delia](../../people/delia.md) Delia Rookhaven
- BLOCKS <- [Ticket:TLY-142](TLY-142.md) Plan change page uses the wrong time zone
- FIXES <- [Commit:9bcdca53a9](../commits/9bcdca53a9.md) Speed up the payment retry (TLY-27)
