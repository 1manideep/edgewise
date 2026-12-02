---
_id: "Ticket:TLY-8"
_label: "Ticket"
body: "When the payment provider times out, the retry sends a second charge, and some customers are charged twice for one invoice."
created: "2026-09-18T07:15:00Z"
key: "TLY-8"
priority: "highest"
status: "done"
title: "Payment retries charge cards twice"
updated: "2026-11-14T13:00:00Z"
---

# TLY-8 Payment retries charge cards twice

Ticket in Billing (TLY). Status: done. Priority: highest. Assigned to bram. Reported by research-bot. Created 2026-09-18, updated 2026-11-14.

When the payment provider times out, the retry sends a second charge, and some customers are charged twice for one invoice.

## Links

- ASSIGNED_TO -> [Person:bram](../../people/bram.md) Bram Kettleby
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/payment-retries.md](../docs/payment-retries.md) Payment retries
- REPORTED_BY -> [Person:research-bot](../../people/research-bot.md) Research Bot
- DECIDED_IN <- [Decision:D-25](../decisions/D-25.md) Every charge carries an idempotency key made from the invoice id and the attempt number, so a retry...
- FIXES <- [Commit:40845cb582](../commits/40845cb582.md) Send an idempotency key with every payment retry (TLY-8)
