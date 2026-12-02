---
_id: "Ticket:QRY-35"
_label: "Ticket"
body: "Seen by 38 customers this week. It started after the last release."
created: "2026-07-10T11:14:00Z"
key: "QRY-35"
priority: "highest"
status: "in review"
title: "Download link retries forever"
updated: "2026-07-19T01:06:00Z"
---

# QRY-35 Download link retries forever

Ticket in Exports and reports (QRY). Status: in review. Priority: highest. Assigned to research-bot. Reported by theo. Created 2026-07-10, updated 2026-07-19.

Seen by 38 customers this week. It started after the last release.

## Links

- ASSIGNED_TO -> [Person:research-bot](../../people/research-bot.md) Research Bot
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/download-link-runbook.md](../docs/download-link-runbook.md) Download link runbook
- REPORTED_BY -> [Person:theo](../../people/theo.md) Theo Larkwhistle
- BLOCKS <- [Ticket:QRY-11](QRY-11.md) Usage report breaks on empty results
- BLOCKS <- [Ticket:QRY-50](QRY-50.md) Warehouse sync is slow for large accounts
- BLOCKS <- [Ticket:QRY-62](QRY-62.md) Job queue fails on a slow network
- DECIDED_IN <- [Decision:D-416](../decisions/D-416.md) For the download link, we add an alert before changing anything.
- DECIDED_IN <- [Decision:D-495](../decisions/D-495.md) For the download link, we turn it off for the largest accounts until it is fixed.
- DECIDED_IN <- [Decision:D-519](../decisions/D-519.md) For the download link, we fix it in the next release.
- FIXES <- [Commit:2b1ffd29ea](../commits/2b1ffd29ea.md) Handle the download link (QRY-64, QRY-35)
- FIXES <- [Commit:a0afafb30c](../commits/a0afafb30c.md) Add a test for the download link (QRY-35)
