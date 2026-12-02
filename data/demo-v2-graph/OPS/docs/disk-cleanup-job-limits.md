---
_id: "Doc:docs/platform/disk-cleanup-job-limits.md"
_label: "Doc"
body: "The limits of the disk cleanup job and why each one is set where it is. Known limits are listed at the end. Ask in the team channel before changing them. Most problems with the disk cleanup job come from old data, not from the code."
path: "docs/platform/disk-cleanup-job-limits.md"
title: "Disk cleanup job limits"
---

# docs/platform/disk-cleanup-job-limits.md Disk cleanup job limits

Doc in Platform and deploys (OPS), written by ezra.

The limits of the disk cleanup job and why each one is set where it is. Known limits are listed at the end. Ask in the team channel before changing them. Most problems with the disk cleanup job come from old data, not from the code.

## Links

- AUTHORED_BY -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- CITES <- [Decision:D-513](../decisions/D-513.md) For the disk cleanup job, we move it to the shared library.
- CITES <- [Decision:D-536](../decisions/D-536.md) For the disk cleanup job, we write a failing test before changing anything.
- REFERENCES <- [Ticket:OPS-232](../tickets/OPS-232.md) Disk cleanup job misses one region
- REFERENCES <- [Ticket:OPS-236](../tickets/OPS-236.md) Disk cleanup job alerts too often
