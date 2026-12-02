---
_id: "Doc:docs/platform/build-cache-limits.md"
_label: "Doc"
body: "The limits of the build cache and why each one is set where it is. Known limits are listed at the end. Ask in the team channel before changing them. Most problems with the build cache come from old data, not from the code."
path: "docs/platform/build-cache-limits.md"
title: "Build cache limits"
---

# docs/platform/build-cache-limits.md Build cache limits

Doc in Platform and deploys (OPS), written by kit.

The limits of the build cache and why each one is set where it is. Known limits are listed at the end. Ask in the team channel before changing them. Most problems with the build cache come from old data, not from the code.

## Links

- AUTHORED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/canary-deploy-overview.md](canary-deploy-overview.md) How the canary deploy works
- CITES <- [Decision:D-554](../decisions/D-554.md) For the build cache, we ship a small fix now and a full fix next month.
- REFERENCES <- [Doc:docs/platform/deploy-pipeline-overview.md](deploy-pipeline-overview.md) How the deploy pipeline works
- REFERENCES <- [Ticket:OPS-47](../tickets/OPS-47.md) Secrets store skips the health check
