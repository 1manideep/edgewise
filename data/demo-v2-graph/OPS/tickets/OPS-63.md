---
_id: "Ticket:OPS-63"
_label: "Ticket"
body: "The fix looks small, but the certificate renewal has no tests yet."
created: "2026-08-13T11:02:00Z"
key: "OPS-63"
priority: "medium"
status: "in review"
title: "Certificate renewal uses the wrong time zone"
updated: "2026-08-16T10:41:00Z"
---

# OPS-63 Certificate renewal uses the wrong time zone

Ticket in Platform and deploys (OPS). Status: in review. Priority: medium. Assigned to omar. Reported by joss. Created 2026-08-13, updated 2026-08-16.

The fix looks small, but the certificate renewal has no tests yet.

## Links

- ASSIGNED_TO -> [Person:omar](../../people/omar.md) Omar Tidewell
- BLOCKS -> [Ticket:OPS-149](OPS-149.md) Rate limiter rolls back too late
- BLOCKS -> [Ticket:OPS-159](OPS-159.md) Disk cleanup job fails on a slow network
- BLOCKS -> [Ticket:OPS-19](OPS-19.md) Job queue retries forever
- BLOCKS -> [Ticket:OPS-211](OPS-211.md) Canary deploy is slow for large accounts
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/certificate-renewal-overview.md](../docs/certificate-renewal-overview.md) How the certificate renewal works
- REPORTED_BY -> [Person:joss](../../people/joss.md) Joss Windlemere
- DECIDED_IN <- [Decision:D-321](../decisions/D-321.md) For the certificate renewal, we put the change behind a feature flag first.
- DECIDED_IN <- [Decision:D-517](../decisions/D-517.md) For the certificate renewal, we rewrite it as a background job.
- DUPLICATES <- [Ticket:OPS-150](OPS-150.md) Certificate renewal times out at the end of the month
- FIXES <- [Commit:5c4d2639c0](../commits/5c4d2639c0.md) Add a test for the certificate renewal (OPS-63)
- RELATES_TO <- [Ticket:OPS-74](OPS-74.md) Disk cleanup job drops jobs during restarts
