---
_id: "Ticket:LNT-15"
_label: "Ticket"
body: "About 23 percent of requests to the settings screen are affected since last week."
created: "2026-03-12T07:33:00Z"
key: "LNT-15"
priority: "medium"
status: "in review"
title: "Settings screen crashes on older phones"
updated: "2026-05-05T12:29:00Z"
---

# LNT-15 Settings screen crashes on older phones

Ticket in Mobile app (LNT). Status: in review. Priority: medium. Assigned to juno. Reported by tomas. Created 2026-03-12, updated 2026-05-05.

About 23 percent of requests to the settings screen are affected since last week.

## Links

- ASSIGNED_TO -> [Person:juno](../../people/juno.md) Juno Marrowdale
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/settings-screen-debugging.md](../docs/settings-screen-debugging.md) Debugging the settings screen
- RELATES_TO -> [Ticket:LNT-187](LNT-187.md) Note editor signs the user out
- REPORTED_BY -> [Person:tomas](../../people/tomas.md) Tomas Ashgrove-Lee
- BLOCKS <- [Ticket:LNT-131](LNT-131.md) Deep link flickers on scroll
- DECIDED_IN <- [Decision:D-101](../decisions/D-101.md) For the settings screen, we add a limit and show a clear message.
- DECIDED_IN <- [Decision:D-208](../decisions/D-208.md) For the settings screen, we move it to the shared library.
- DECIDED_IN <- [Decision:D-232](../decisions/D-232.md) For the settings screen, we roll it out to ten percent of accounts first.
- FIXES <- [Commit:30652b0548](../commits/30652b0548.md) Guard settings screen handling (LNT-15)
- FIXES <- [Commit:c1653ad1a9](../commits/c1653ad1a9.md) Guard settings screen handling (LNT-15)
- FIXES <- [Commit:e0d6be6169](../commits/e0d6be6169.md) Clean up the settings screen (LNT-76, LNT-15)
- RELATES_TO <- [Ticket:LNT-117](LNT-117.md) Note editor breaks on empty results
- RELATES_TO <- [Ticket:LNT-226](LNT-226.md) Offline cache ignores the system font size
