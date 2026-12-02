---
_id: "Ticket:SRH-70"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the search analytics right now."
created: "2026-05-21T18:21:00Z"
key: "SRH-70"
priority: "medium"
status: "done"
title: "Search analytics ranks old items first"
updated: "2026-06-13T03:09:00Z"
---

# SRH-70 Search analytics ranks old items first

Ticket in Search (SRH). Status: done. Priority: medium. Assigned to freya. Reported by hugo. Created 2026-05-21, updated 2026-06-13.

Came up in the weekly review. Nobody owns the search analytics right now.

## Links

- ASSIGNED_TO -> [Person:freya](../../people/freya.md) Freya Mossbanks
- IN_PROJECT -> [Project:SRH](../README.md) Search
- REFERENCES -> [Doc:docs/search/ranking-debugging.md](../docs/ranking-debugging.md) Debugging the ranking
- RELATES_TO -> [Ticket:SRH-113](SRH-113.md) Search index times out at the end of the month
- RELATES_TO -> [Ticket:SRH-49](SRH-49.md) Saved search ranks old items first
- REPORTED_BY -> [Person:hugo](../../people/hugo.md) Hugo Pennering
- DECIDED_IN <- [Decision:D-303](../decisions/D-303.md) For the search analytics, we ship a small fix now and a full fix next month.
- DECIDED_IN <- [Decision:D-499](../decisions/D-499.md) For the search analytics, we rewrite it as a background job.
- FIXES <- [Commit:4f85328dc6](../commits/4f85328dc6.md) Refactor the search analytics (SRH-70, SRH-77)
- FIXES <- [Commit:f1197cfe61](../commits/f1197cfe61.md) SRH-70: fix the search analytics
- RELATES_TO <- [Ticket:SRH-101](SRH-101.md) Autocomplete is slow on long queries
