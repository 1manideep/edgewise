# Deploying Edgewise

Status: scripts written and tested on the laptop (Dec 3 2026). Nothing is deployed and no cloud resource exists. Creating the cloud side needs Mani's own login, billing account and DNS record; the step-by-step runbook is [`deploy/gcp/README.md`](../deploy/gcp/README.md).

## What is deployed

One small Google Cloud VM in Iowa (`us-central1`), running the service the repository already tests: `edgewise relay serve --demo` (`src/edgewise/relay/service.py`), behind Caddy, which gets and renews the HTTPS certificate by itself. The public address is `https://edgewise.manideep.info`.

```mermaid
flowchart LR
  B["Browser or Claude Code"] -->|"443"| C["Caddy"]
  C -->|"loopback 8820"| S["relay serve --demo<br/>UI at /v/open/ and /v/scoped/<br/>MCP at /mcp/open and /mcp/scoped"]
  C -.->|"loopback 8830, later"| R["race server (slot, off)"]
  S --> D[("demo store, read-only")]
```

| Part | Choice | Why |
|---|---|---|
| Service | `relay serve --demo` with `deploy/gcp/demo-links.toml` (world v2: `open` = scope `claude`, `scoped` = scope `claude-code`) | It is the hosted-demo design (`docs/specs/relay-and-hosted-demo.md`): a `/health` check, a proxy-aware rate limit, a Host guard, `GET` on an MCP link refused, a fixed log allow-list, nothing written to disk. `edgewise host` has none of the health check or proxy awareness |
| Store | the demo store only | The UI loads a store whole into memory; the 1M store goes to its own slot for the race server |
| Machine | `e2-small` (2 GB), `pd-ssd` 20 GB, static IP, Debian 13 | Keeps the month under the $30 cap. `e2-medium` (4 GB) is one command (`ops.sh resize`) but is $31.51 a month if left on |
| Front | Caddy, automatic certificates | No certificate to manage |
| Access | firewall: tcp 80 and 443 in; SSH only through Google's IAP tunnel | Port 22 is not open to the world |
| Secret | Secret Manager, read by the VM's own identity when the race server starts | Never in the repository, a command line or a log |
| Updates | `update.sh`: upload, atomic symlink swap, three health checks, automatic rollback | A bad release or store never stays live |

## The race slot

The race server (`src/edgewise/race/`) is a second loopback process beside the public service. Two files are installed on the VM but not enabled: a systemd unit example (same user and sandbox, the API key fetched from Secret Manager, the 1M store path, port 8830) and a Caddy route example (`/etc/caddy/routes.d/`, matched before the catch-all). Its command and paths are filled in once the race server exists. See README section 8.

## Cost

e2-small, all month: $20.36 (VM $12.23, IP $3.65, disk $3.40, 10 GiB egress $1.08). e2-medium, all month: $32.59, which is over the cap; it is under $30 for about 27 days, or about $22.8 for a 21-day judging window then deleted. The full table, the sources and what stops the spend are in README section 3. A budget only warns; `ops.sh stop` and `ops.sh teardown` stop spending.

## Checks

`deploy/gcp/tests/run-tests.sh` (66 checks, no account needed), `deploy/gcp/tests/test-fetch-secret.py` (13), and `deploy/gcp/tests/test-release.sh` (33, runs the unit's exact command against the real world v2 store, including a bad release and a corrupt store rolling back by themselves). README section 9 lists what was not run: anything against Google Cloud itself, `shellcheck`, and `caddy validate` (which the provision step runs on the VM).
