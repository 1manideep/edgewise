---
_id: "Ticket:SRH-46"
_label: "Ticket"
body: "The fix looks small, but the query parser has no tests yet."
created: "2026-09-06T15:50:00Z"
key: "SRH-46"
priority: "medium"
status: "done"
title: "Query parser is slow on long queries"
updated: "2026-10-06T06:28:00Z"
---

# SRH-46 Query parser is slow on long queries

Ticket in Search (SRH). Status: done. Priority: medium. Assigned to niko. Reported by research-bot. Created 2026-09-06, updated 2026-10-06.

The fix looks small, but the query parser has no tests yet.

## Links

- ASSIGNED_TO -> [Person:niko](../../people/niko.md) Niko Ambersley
- IN_PROJECT -> [Project:SRH](../README.md) Search
- REFERENCES -> [Doc:docs/search/search-filter-faq.md](../docs/search-filter-faq.md) Search filter questions
- RELATES_TO -> [Ticket:SRH-29](SRH-29.md) Facet count fails on a slow network
- REPORTED_BY -> [Person:research-bot](../../people/research-bot.md) Research Bot
- BLOCKS <- [Ticket:SRH-43](SRH-43.md) Ranking ignores quoted phrases
- DUPLICATES <- [Ticket:SRH-31](SRH-31.md) Query parser ranks old items first
- FIXES <- [Commit:2677e7b7ea](../commits/2677e7b7ea.md) Add a test for the query parser (SRH-46)
- RELATES_TO <- [Ticket:SRH-192](SRH-192.md) Search bar misses accented words
