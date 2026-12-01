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

When the payment provider times out, the retry sends a second charge, and some customers are charged twice for one invoice.

## Links

- ASSIGNED_TO -> [Person:bram](../Person/bram.md)
- IN_PROJECT -> [Project:TLY](../Project/TLY.md)
- REFERENCES -> [Doc:docs/billing/payment-retries.md](../Doc/docs__billing__payment-retries.md)
- REPORTED_BY -> [Person:research-bot](../Person/research-bot.md)
- DECIDED_IN <- [Decision:D-25](../Decision/D-25.md)
- FIXES <- [Commit:40845cb582](../Commit/40845cb582.md)
