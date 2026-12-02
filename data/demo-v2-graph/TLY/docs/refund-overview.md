---
_id: "Doc:docs/billing/refund-overview.md"
_label: "Doc"
body: "How the refund works and which parts it depends on. Most problems with the refund come from old data, not from the code. Owners: the Billing team. Last reviewed this quarter."
path: "docs/billing/refund-overview.md"
title: "How the refund works"
---

# docs/billing/refund-overview.md How the refund works

Doc in Billing (TLY), written by bram.

How the refund works and which parts it depends on. Most problems with the refund come from old data, not from the code. Owners: the Billing team. Last reviewed this quarter.

## Links

- AUTHORED_BY -> [Person:bram](../../people/bram.md) Bram Kettleby
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/currency-rounding-limits.md](currency-rounding-limits.md) Currency rounding limits
- REFERENCES -> [Doc:docs/billing/invoice-pdf-debugging.md](invoice-pdf-debugging.md) Debugging the invoice PDF
- REFERENCES -> [Doc:docs/billing/payout-report-runbook.md](payout-report-runbook.md) Payout report runbook
- CITES <- [Decision:D-102](../decisions/D-102.md) For the refund, we move it to the shared library.
- CITES <- [Decision:D-176](../decisions/D-176.md) For the refund, we measure it for a week before deciding.
- REFERENCES <- [Ticket:TLY-146](../tickets/TLY-146.md) Coupon shows stale data
- REFERENCES <- [Ticket:TLY-222](../tickets/TLY-222.md) Invoice PDF breaks on empty results
- REFERENCES <- [Ticket:TLY-45](../tickets/TLY-45.md) Plan change page fails for some cards
