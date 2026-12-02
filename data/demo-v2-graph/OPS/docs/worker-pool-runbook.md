---
_id: "Doc:docs/platform/worker-pool-runbook.md"
_label: "Doc"
body: "What to do when the worker pool misbehaves, step by step. Most problems with the worker pool come from old data, not from the code. Known limits are listed at the end. Ask in the team channel before changing them."
path: "docs/platform/worker-pool-runbook.md"
title: "Worker pool runbook"
---

# docs/platform/worker-pool-runbook.md Worker pool runbook

Doc in Platform and deploys (OPS), written by omar.

What to do when the worker pool misbehaves, step by step. Most problems with the worker pool come from old data, not from the code. Known limits are listed at the end. Ask in the team channel before changing them.

## Links

- AUTHORED_BY -> [Person:omar](../../people/omar.md) Omar Tidewell
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- CITES <- [Decision:D-126](../decisions/D-126.md) For the worker pool, we measure it for a week before deciding.
- CITES <- [Decision:D-172](../decisions/D-172.md) For the worker pool, we roll it out to ten percent of accounts first.
- CITES <- [Decision:D-295](../decisions/D-295.md) For the worker pool, we remove the option instead of fixing it.
- REFERENCES <- [Ticket:OPS-97](../tickets/OPS-97.md) Worker pool fails without a clear error
