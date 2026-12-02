---
_id: "Doc:docs/mobile/push-notification-debugging.md"
_label: "Doc"
body: "How to find out why the push notification failed for one account. Most problems with the push notification come from old data, not from the code. Known limits are listed at the end. Ask in the team channel before changing them."
path: "docs/mobile/push-notification-debugging.md"
title: "Debugging the push notification"
---

# docs/mobile/push-notification-debugging.md Debugging the push notification

Doc in Mobile app (LNT), written by ravi.

How to find out why the push notification failed for one account. Most problems with the push notification come from old data, not from the code. Known limits are listed at the end. Ask in the team channel before changing them.

## Links

- AUTHORED_BY -> [Person:ravi](../../people/ravi.md) Ravi Oakhollow
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/search-bar-runbook.md](search-bar-runbook.md) Search bar runbook
- CITES <- [Decision:D-216](../decisions/D-216.md) For the push notification, we rewrite it as a background job.
- CITES <- [Decision:D-245](../decisions/D-245.md) For the push notification, we keep the current behavior and document it.
- REFERENCES <- [Ticket:LNT-1](../tickets/LNT-1.md) Sign in screen loses its state after rotation
- REFERENCES <- [Ticket:LNT-225](../tickets/LNT-225.md) Push notification is slow to open
- REFERENCES <- [Ticket:LNT-233](../tickets/LNT-233.md) Push notification times out at the end of the month
- REFERENCES <- [Ticket:LNT-237](../tickets/LNT-237.md) Push notification stops after an update
- REFERENCES <- [Ticket:LNT-56](../tickets/LNT-56.md) Push notification ignores dark mode
