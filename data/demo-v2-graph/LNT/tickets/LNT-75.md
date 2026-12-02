---
_id: "Ticket:LNT-75"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the sign in screen."
created: "2026-03-07T23:59:00Z"
key: "LNT-75"
priority: "highest"
status: "in review"
title: "Sign in screen ignores dark mode"
updated: "2026-05-01T21:59:00Z"
---

# LNT-75 Sign in screen ignores dark mode

Ticket in Mobile app (LNT). Status: in review. Priority: highest. Not assigned. Reported by tomas. Created 2026-03-07, updated 2026-05-01.

Happens only for some accounts. Logs show nothing unusual around the sign in screen.

## Links

- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/photo-upload-overview.md](../docs/photo-upload-overview.md) How the photo upload works
- REPORTED_BY -> [Person:tomas](../../people/tomas.md) Tomas Ashgrove-Lee
- BLOCKS <- [Ticket:LNT-144](LNT-144.md) Session token repeats after a reset
- DECIDED_IN <- [Decision:D-274](../decisions/D-274.md) For the sign in screen, we add a limit and show a clear message.
- DUPLICATES <- [Ticket:LNT-175](LNT-175.md) Sign in screen drains the battery
- FIXES <- [Commit:30ac63a35e](../commits/30ac63a35e.md) LNT-75: clean up the sign in screen
- FIXES <- [Commit:ca7ff9dde3](../commits/ca7ff9dde3.md) Speed up sign in screen handling (LNT-175, LNT-75)
- FIXES <- [Commit:fd04a6926c](../commits/fd04a6926c.md) Handle sign in screen handling (LNT-75)
- RELATES_TO <- [Ticket:LNT-106](LNT-106.md) Settings screen breaks on empty results
