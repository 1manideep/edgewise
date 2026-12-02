---
_id: "Ticket:TLY-26"
_label: "Ticket"
body: "Support has a workaround, but it takes them ten minutes each time."
created: "2026-06-13T11:47:00Z"
key: "TLY-26"
priority: "medium"
status: "done"
title: "Invoice PDF counts a trial day twice"
updated: "2026-07-12T04:49:00Z"
---

# TLY-26 Invoice PDF counts a trial day twice

Ticket in Billing (TLY). Status: done. Priority: medium. Assigned to lena. Reported by kit. Created 2026-06-13, updated 2026-07-12.

Support has a workaround, but it takes them ten minutes each time.

## Links

- ASSIGNED_TO -> [Person:lena](../../people/lena.md) Lena Brindlecombe
- BLOCKS -> [Ticket:TLY-68](TLY-68.md) Tax line is slow for large accounts
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/invoice-pdf-limits.md](../docs/invoice-pdf-limits.md) Invoice PDF limits
- RELATES_TO -> [Ticket:TLY-138](TLY-138.md) Billing email ignores the discount
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- DECIDED_IN <- [Decision:D-376](../decisions/D-376.md) For the invoice PDF, we turn it off for the largest accounts until it is fixed.
- FIXES <- [Commit:2765f128e0](../commits/2765f128e0.md) Add a test for the invoice PDF (TLY-26)
- FIXES <- [Commit:f0a5d07a94](../commits/f0a5d07a94.md) TLY-26: simplify the invoice PDF
