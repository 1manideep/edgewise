# Deploying Edgewise

The hosted demo's server is at `https://edgewise-api.manideep.info`: one small Google Cloud VM in Iowa, with Caddy in front for HTTPS. The site, `https://edgewise.manideep.info`, is on Firebase and calls it. Behind Caddy sit the relay (`edgewise relay serve --demo`: the health check and the read-only views), the live service (the Ask box's briefs, the fence counts and the public MCP links `/mcp/scoped` and `/mcp/open`) and the compare runner (two new Claude Code sessions for each question).

The runbook is [`deploy/gcp/README.md`](../deploy/gcp/README.md): what is deployed, the cost, the steps, what protects the service, the secrets, and what was tested and what was not. This page only points there, so the two cannot disagree. It held the Dec 3 plan until the runbook replaced it; git history keeps that version.

## Checks

The deploy's own tests run on Linux: the Debian build VM, or Cloud Shell. None needs a cloud account. Their results are in section 10 of the runbook: `EDGEWISE_PYTHON=<the repository's virtualenv python> deploy/gcp/tests/run-tests.sh` passed 562 checks on Dec 10 (548 without `EDGEWISE_PYTHON`, and 12 more with `caddy` on the `PATH`); `python3 deploy/gcp/tests/test-fetch-secret.py` passes 13; `EDGEWISE_PYTHON=... EDGEWISE_TEST_STORE=... deploy/gcp/tests/test-release.sh` passes 52 without the live service and 67 with it.
