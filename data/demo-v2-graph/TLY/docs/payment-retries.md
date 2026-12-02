---
_id: "Doc:docs/billing/payment-retries.md"
_label: "Doc"
body: "A failed charge is retried three times over two days. Each attempt sends an idempotency key so the provider never charges twice."
path: "docs/billing/payment-retries.md"
title: "Payment retries"
---

# docs/billing/payment-retries.md Payment retries

Doc in Billing (TLY), written by bram.

A failed charge is retried three times over two days. Each attempt sends an idempotency key so the provider never charges twice.

## Links

- AUTHORED_BY -> [Person:bram](../../people/bram.md) Bram Kettleby
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES <- [Ticket:TLY-8](../tickets/TLY-8.md) Payment retries charge cards twice
