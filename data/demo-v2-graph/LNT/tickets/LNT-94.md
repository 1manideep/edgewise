---
_id: "Ticket:LNT-94"
_label: "Ticket"
body: "The fix looks small, but the session token has no tests yet."
created: "2026-10-26T06:17:00Z"
key: "LNT-94"
priority: "lowest"
status: "done"
title: "Session token is slow to open"
updated: "2026-11-13T15:13:00Z"
---

# LNT-94 Session token is slow to open

Ticket in Mobile app (LNT). Status: done. Priority: lowest. Assigned to sefa. Reported by triage-bot. Created 2026-10-26, updated 2026-11-13.

The fix looks small, but the session token has no tests yet.

## Links

- ASSIGNED_TO -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- BLOCKS -> [Ticket:LNT-34](LNT-34.md) Share sheet breaks on empty results
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/session-token-overview.md](../docs/session-token-overview.md) How the session token works
- REPORTED_BY -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- FIXES <- [Commit:7e3103ed2b](../commits/7e3103ed2b.md) Add a test for the session token (LNT-2, LNT-94)
- FIXES <- [Commit:f6254bbda3](../commits/f6254bbda3.md) LNT-94: retry the session token
