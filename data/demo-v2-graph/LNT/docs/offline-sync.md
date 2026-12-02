---
_id: "Doc:docs/mobile/offline-sync.md"
_label: "Doc"
body: "The app keeps a log of edits made offline and replays them on reconnect. Conflicts are resolved per field, newest first, and the losing value goes to history."
path: "docs/mobile/offline-sync.md"
title: "Offline sync"
---

# docs/mobile/offline-sync.md Offline sync

Doc in Mobile app (LNT), written by sefa.

The app keeps a log of edits made offline and replays them on reconnect. Conflicts are resolved per field, newest first, and the losing value goes to history.

## Links

- AUTHORED_BY -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES <- [Ticket:LNT-11](../tickets/LNT-11.md) Sync conflicts overwrite newer changes
