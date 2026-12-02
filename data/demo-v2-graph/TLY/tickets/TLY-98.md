---
_id: "Ticket:TLY-98"
_label: "Ticket"
body: "Two customers asked about this on the same day. Both use the plan change page every day."
created: "2026-05-10T04:44:00Z"
key: "TLY-98"
priority: "highest"
status: "open"
title: "Plan change page rounds the wrong way"
updated: "2026-05-27T23:00:00Z"
---

# TLY-98 Plan change page rounds the wrong way

Ticket in Billing (TLY). Status: open. Priority: highest. Assigned to omar. Reported by kit. Created 2026-05-10, updated 2026-05-27.

Two customers asked about this on the same day. Both use the plan change page every day.

## Links

- ASSIGNED_TO -> [Person:omar](../../people/omar.md) Omar Tidewell
- IN_PROJECT -> [Project:TLY](../README.md) Billing
- RELATES_TO -> [Ticket:TLY-43](TLY-43.md) Proration shows stale data
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- BLOCKS <- [Ticket:TLY-79](TLY-79.md) Refund fails for some cards
- DECIDED_IN <- [Decision:D-158](../decisions/D-158.md) For the plan change page, we put the change behind a feature flag first.
- DECIDED_IN <- [Decision:D-169](../decisions/D-169.md) For the plan change page, we ship a small fix now and a full fix next month.
- DECIDED_IN <- [Decision:D-180](../decisions/D-180.md) For the plan change page, we write a failing test before changing anything.
- FIXES <- [Commit:a5c50e881c](../commits/a5c50e881c.md) Fix the plan change page (TLY-98, TLY-61)
