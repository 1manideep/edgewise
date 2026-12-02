---
_id: "Doc:docs/platform/rate-limiter-debugging.md"
_label: "Doc"
body: "How to find out why the rate limiter failed for one account. If you change the rate limiter, update this page in the same change. Most problems with the rate limiter come from old data, not from the code."
path: "docs/platform/rate-limiter-debugging.md"
title: "Debugging the rate limiter"
---

# docs/platform/rate-limiter-debugging.md Debugging the rate limiter

Doc in Platform and deploys (OPS), written by kit.

How to find out why the rate limiter failed for one account. If you change the rate limiter, update this page in the same change. Most problems with the rate limiter come from old data, not from the code.

## Links

- AUTHORED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- CITES <- [Decision:D-104](../decisions/D-104.md) For the rate limiter, we measure it for a week before deciding.
- REFERENCES <- [Ticket:OPS-100](../tickets/OPS-100.md) Canary deploy rolls back too late
- REFERENCES <- [Ticket:OPS-117](../tickets/OPS-117.md) Build cache retries forever
- REFERENCES <- [Ticket:OPS-197](../tickets/OPS-197.md) Worker pool breaks on empty results
