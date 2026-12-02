---
_id: "Ticket:OPS-42"
_label: "Ticket"
body: "Reported in support twice. Steps: open the status page, wait a minute, try again."
created: "2026-08-10T04:05:00Z"
key: "OPS-42"
priority: "lowest"
status: "done"
title: "Status page drops jobs during restarts"
updated: "2026-08-24T07:00:00Z"
---

# OPS-42 Status page drops jobs during restarts

Ticket in Platform and deploys (OPS). Status: done. Priority: lowest. Assigned to omar. Reported by yara. Created 2026-08-10, updated 2026-08-24.

Reported in support twice. Steps: open the status page, wait a minute, try again.

## Links

- ASSIGNED_TO -> [Person:omar](../../people/omar.md) Omar Tidewell
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REPORTED_BY -> [Person:yara](../../people/yara.md) Yara Dunmerrow
- DECIDED_IN <- [Decision:D-377](../decisions/D-377.md) For the status page, we remove the option instead of fixing it.
- FIXES <- [Commit:22b886e379](../commits/22b886e379.md) OPS-42, OPS-140: retry the status page
