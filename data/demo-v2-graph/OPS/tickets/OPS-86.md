---
_id: "Ticket:OPS-86"
_label: "Ticket"
body: "Two customers asked about this on the same day. Both use the database backup every day."
created: "2026-03-16T03:12:00Z"
key: "OPS-86"
priority: "highest"
status: "done"
title: "Database backup pages the wrong team"
updated: "2026-05-09T11:50:00Z"
---

# OPS-86 Database backup pages the wrong team

Ticket in Platform and deploys (OPS). Status: done. Priority: highest. Assigned to ezra. Reported by omar. Created 2026-03-16, updated 2026-05-09.

Two customers asked about this on the same day. Both use the database backup every day.

## Links

- ASSIGNED_TO -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/canary-deploy-faq.md](../docs/canary-deploy-faq.md) Canary deploy questions
- REPORTED_BY -> [Person:omar](../../people/omar.md) Omar Tidewell
- DECIDED_IN <- [Decision:D-178](../decisions/D-178.md) For the database backup, we keep the current behavior and document it.
- DECIDED_IN <- [Decision:D-223](../decisions/D-223.md) For the database backup, we turn it off for the largest accounts until it is fixed.
- RELATES_TO <- [Ticket:OPS-160](OPS-160.md) Secrets store times out at the end of the month
- RELATES_TO <- [Ticket:OPS-188](OPS-188.md) Status page fails on a slow network
