---
_id: "Doc:docs/billing/payment-retries.md"
_label: "Doc"
body: "A failed charge is retried three times over two days. Each attempt sends an idempotency key so the provider never charges twice."
path: "docs/billing/payment-retries.md"
title: "Payment retries"
---

# docs/billing/payment-retries.md Payment retries

A failed charge is retried three times over two days. Each attempt sends an idempotency key so the provider never charges twice.

## Links

- IN_PROJECT -> [Project:TLY](../Project/TLY.md)
- REFERENCES <- [Ticket:TLY-8](../Ticket/TLY-8.md)
