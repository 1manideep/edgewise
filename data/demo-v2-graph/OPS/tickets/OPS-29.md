---
_id: "Ticket:OPS-29"
_label: "Ticket"
body: "The fix looks small, but the log shipping has no tests yet."
created: "2026-09-12T20:02:00Z"
key: "OPS-29"
priority: "medium"
status: "done"
title: "Log shipping retries forever"
updated: "2026-09-14T09:43:00Z"
---

# OPS-29 Log shipping retries forever

Ticket in Platform and deploys (OPS). Status: done. Priority: medium. Assigned to joss. Reported by mila. Created 2026-09-12, updated 2026-09-14.

The fix looks small, but the log shipping has no tests yet.

## Links

- ASSIGNED_TO -> [Person:joss](../../people/joss.md) Joss Windlemere
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- RELATES_TO -> [Ticket:OPS-51](OPS-51.md) Log shipping fails on a slow network
- REPORTED_BY -> [Person:mila](../../people/mila.md) Mila Grayhaven
- BLOCKS <- [Ticket:OPS-39](OPS-39.md) Alert rule rolls back too late
- DECIDED_IN <- [Decision:D-227](../decisions/D-227.md) For the log shipping, we measure it for a week before deciding. This replaces an earlier decision.
- DECIDED_IN <- [Decision:D-254](../decisions/D-254.md) For the log shipping, we ask support to collect two more examples first.
- DECIDED_IN <- [Decision:D-324](../decisions/D-324.md) For the log shipping, we keep the current behavior and document it.
- DECIDED_IN <- [Decision:D-454](../decisions/D-454.md) For the log shipping, we fix it in the next release.
- RELATES_TO <- [Ticket:OPS-59](OPS-59.md) Rate limiter alerts too often
