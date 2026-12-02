---
_id: "Ticket:OPS-44"
_label: "Ticket"
body: "Only on the largest accounts. The certificate renewal works for everyone else."
created: "2026-07-16T02:51:00Z"
key: "OPS-44"
priority: "high"
status: "in review"
title: "Certificate renewal drops jobs during restarts"
updated: "2026-08-26T01:05:00Z"
---

# OPS-44 Certificate renewal drops jobs during restarts

Ticket in Platform and deploys (OPS). Status: in review. Priority: high. Assigned to mila. Reported by omar. Created 2026-07-16, updated 2026-08-26.

Only on the largest accounts. The certificate renewal works for everyone else.

## Links

- ASSIGNED_TO -> [Person:mila](../../people/mila.md) Mila Grayhaven
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REPORTED_BY -> [Person:omar](../../people/omar.md) Omar Tidewell
- BLOCKS <- [Ticket:OPS-34](OPS-34.md) Worker pool pages the wrong team
- DECIDED_IN <- [Decision:D-262](../decisions/D-262.md) For the certificate renewal, we move it to the shared library. This replaces an earlier decision.
- FIXES <- [Commit:76a21904c3](../commits/76a21904c3.md) OPS-44: log the certificate renewal
- FIXES <- [Commit:cd48f2552c](../commits/cd48f2552c.md) OPS-95, OPS-44: refactor the certificate renewal
