---
_id: "Ticket:TLY-44"
_label: "Ticket"
body: "Support has a workaround, but it takes them ten minutes each time."
created: "2026-10-26T18:37:00Z"
key: "TLY-44"
priority: "medium"
status: "done"
title: "Card update form misses the VAT number"
updated: "2026-11-18T20:45:00Z"
---

# TLY-44 Card update form misses the VAT number

Ticket in Billing (TLY). Status: done. Priority: medium. Assigned to docs-bot. Reported by orla. Created 2026-10-26, updated 2026-11-18.

Support has a workaround, but it takes them ten minutes each time.

## Links

- ASSIGNED_TO -> [Person:docs-bot](../../people/docs-bot.md) Docs Bot
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- REFERENCES -> [Doc:docs/billing/card-update-form-limits.md](../docs/card-update-form-limits.md) Card update form limits
- REPORTED_BY -> [Person:orla](../../people/orla.md) Orla Fenwhistle
- DECIDED_IN <- [Decision:D-521](../decisions/D-521.md) For the card update form, we ship a small fix now and a full fix next month.
- FIXES <- [Commit:09536abfcc](../commits/09536abfcc.md) Guard the card update form (TLY-44)
- FIXES <- [Commit:ae30a3b15c](../commits/ae30a3b15c.md) TLY-44: handle the card update form
- FIXES <- [Commit:be518769e2](../commits/be518769e2.md) Simplify the card update form (TLY-159, TLY-44)
- FIXES <- [Commit:d463f29229](../commits/d463f29229.md) TLY-44, TLY-152: speed up the card update form
- RELATES_TO <- [Ticket:TLY-21](TLY-21.md) Credit note fails for some cards
