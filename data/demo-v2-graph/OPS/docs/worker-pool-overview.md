---
_id: "Doc:docs/platform/worker-pool-overview.md"
_label: "Doc"
body: "How the worker pool works and which parts it depends on. If you change the worker pool, update this page in the same change. Known limits are listed at the end. Ask in the team channel before changing them."
path: "docs/platform/worker-pool-overview.md"
title: "How the worker pool works"
---

# docs/platform/worker-pool-overview.md How the worker pool works

Doc in Platform and deploys (OPS), written by joss.

How the worker pool works and which parts it depends on. If you change the worker pool, update this page in the same change. Known limits are listed at the end. Ask in the team channel before changing them.

## Links

- AUTHORED_BY -> [Person:joss](../../people/joss.md) Joss Windlemere
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- CITES <- [Decision:D-124](../decisions/D-124.md) For the worker pool, we put the change behind a feature flag first.
- CITES <- [Decision:D-526](../decisions/D-526.md) For the worker pool, we keep the current behavior and document it.
- REFERENCES <- [Doc:docs/platform/secrets-store-debugging.md](secrets-store-debugging.md) Debugging the secrets store
- REFERENCES <- [Ticket:HLP-32](../../HLP/tickets/HLP-32.md) Status page assigns the wrong agent
- REFERENCES <- [Ticket:OPS-129](../tickets/OPS-129.md) Worker pool shows stale data
- REFERENCES <- [Ticket:OPS-144](../tickets/OPS-144.md) Worker pool fails on a slow network
- REFERENCES <- [Ticket:OPS-37](../tickets/OPS-37.md) Worker pool is slow for large accounts
- REFERENCES <- [Ticket:QRY-75](../../QRY/tickets/QRY-75.md) Export worker runs after the account is closed
