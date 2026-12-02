---
_id: "Doc:docs/platform/secrets-store-runbook.md"
_label: "Doc"
body: "What to do when the secrets store misbehaves, step by step. Known limits are listed at the end. Ask in the team channel before changing them. Most problems with the secrets store come from old data, not from the code."
path: "docs/platform/secrets-store-runbook.md"
title: "Secrets store runbook"
---

# docs/platform/secrets-store-runbook.md Secrets store runbook

Doc in Platform and deploys (OPS), written by hugo.

What to do when the secrets store misbehaves, step by step. Known limits are listed at the end. Ask in the team channel before changing them. Most problems with the secrets store come from old data, not from the code.

## Links

- AUTHORED_BY -> [Person:hugo](../../people/hugo.md) Hugo Pennering
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/canary-deploy-limits.md](canary-deploy-limits.md) Canary deploy limits
- CITES <- [Decision:D-111](../decisions/D-111.md) For the secrets store, we rewrite it as a background job.
- CITES <- [Decision:D-548](../decisions/D-548.md) For the secrets store, we keep the current behavior and document it.
- REFERENCES <- [Ticket:OPS-171](../tickets/OPS-171.md) Secrets store retries forever
- REFERENCES <- [Ticket:OPS-4](../tickets/OPS-4.md) Secrets store is slow for large accounts
- REFERENCES <- [Ticket:OPS-6](../tickets/OPS-6.md) Secrets store shows stale data
