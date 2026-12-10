# Edgewise on Google Cloud

The runbook for the server behind the public Edgewise demo, at **https://edgewise-api.manideep.info**. The site itself is on Firebase at https://edgewise.manideep.info and calls this server. It is one small VM in Iowa with Caddy in front for HTTPS. Behind Caddy sit three things:

- the relay, `edgewise relay serve --demo`: the health check and the read-only views at `/v/*`;
- the **live service**, `python -m edgewise.runner live`: the Ask box's briefs (`/api/brief`), the fence counts and receipts (`/api/fence`), and the public MCP link (`/mcp/scoped`). It needs no secret and no network (section 6a);
- the **compare runner**, which runs the site's Compare and Ask's "Same question without Edgewise" for real, as two fresh Claude Code sessions per question.

The name changed on Dec 9: the VM was `edgewise.manideep.info` until the site moved to Firebase, and is now `edgewise-api.manideep.info` (`DOMAIN` in `lib.sh`).

There is also a clean slot for the race server.

Nothing here has been run against Google Cloud. Every script has a `--dry-run`. The parts that need no account were tested on this laptop (section 10).

Steps only Mani can do are marked **MANI**. Everything else is a command you can paste.

## 1. What gets deployed

```mermaid
flowchart LR
  B["Browser or Claude Code"] -->|"HTTPS 443, HTTP 80"| C["Caddy on the VM<br/>certificate by itself"]
  C -->|"everything else<br/>127.0.0.1:8820"| S["edgewise.service<br/>relay serve --demo"]
  C -->|"/api/brief*, /api/fence*,<br/>/api/live/*, /mcp/*<br/>127.0.0.1:8850"| L["edgewise-live.service<br/>the live service"]
  L --> D
  L -->|"receipts, keyed hash"| LS[("/var/lib/edgewise-live")]
  C -->|"/api/compare/*<br/>127.0.0.1:8840"| RN["edgewise-runner.service<br/>the compare runner"]
  RN -->|"scoped side, first:<br/>the crew's brief"| E["Edgewise in the runner<br/>crew grant, path memory off"]
  RN -->|"each question: two new<br/>claude -p sessions"| CC["Claude Code 2.1.340"]
  CC -->|"open side"| O["relate serve (Relate v1.6.0)<br/>the whole store"]
  CC -->|"HTTPS"| A["Anthropic<br/>Mani's Claude plan"]
  S --> D[("demo store<br/>world v2, read-only")]
  D -.->|"copied at start"| RS[("the runner's two copies")]
  O --> RS
  E --> RS
  RN -->|"sign-in token at start"| SM["Secret Manager"]
  C -.->|"127.0.0.1:8830 (later)"| R["edgewise-race.service<br/>the race slot, off"]
  R --> M[("million store")]
  R -->|"API key at start"| SM
  H["health timer, every minute"] -.-> S
  H -.-> RN
  H -.-> L
  U["update.sh from the laptop"] -->|"SSH through IAP"| X["release script on the VM<br/>swap, check, roll back"]
```

Which process answers which path (Caddy decides; `vm/Caddyfile.tmpl`, `vm/live.caddy`, `vm/runner.caddy`):

| Path | Served by | What |
|---|---|---|
| `/health` | relay, 8820 | a plain `200 {"ok":true}` for any Host; this is the health check |
| `/` | relay | redirects to `/v/scoped/` |
| `/v/scoped/` | relay | the status UI, the link's view, read-only, showing only what the link's grant covers |
| `/api/brief?q=...`, `/api/brief/runs/<id>` | live service, 8850 | the Ask box: both sides' briefs for one question, computed by Relate, no model. The contract is in the HOSTED-to-SITE handoff |
| `/api/fence`, `/api/fence/receipts` | live service | the fence counts and the receipts feed |
| `/api/live/health` | live service | `{"ok": true, "ready": ..., "world": "v2"}`; `ready` is false while it loads the store and the model |
| `/mcp/scoped` | live service (K1, Dec 9) | the public MCP link (POST only; a GET gets `405`). It moved here from the relay because the live service limits and counts MCP calls per visitor, and the relay drops the client's address before its MCP app. With `LIVE=off` it goes back to the relay |
| `/mcp/open` | live service | retired: any method gets `410` with code `retired` and one sentence naming `/mcp/scoped` and where the open view lives, under the MCP limit of 60 a minute; its body is never read and it leaves no receipt. With `LIVE=off` the relay answers `404` |
| `/api/compare/*` | compare runner, 8840 | section 6 |
| anything else | relay | `404` |

The link is on world v2 (`deploy/gcp/demo-links.toml`, the relay's view; the live service holds the same grant). `scoped` is the crew region (`src/edgewise/runner/scope-crew.toml`): 3,708 of the 3,949 items, from the seven crew projects, never Leadership. It is the same grant as the Ask box and the local `/mcp/scoped` of `edgewise demo`.

The link never enters the private Leadership project. The service refuses to start if a public link would show a node the store fences off (`hosted.check_public`), so a wrong scope stops the deploy instead of leaking.

There is no hosted open link. A public link cannot show the whole world, so the one it used to serve (scope `claude`) was a smaller slice than `scoped`, with no `BLOCKS` link, and could not answer "which tickets is QRY-49 blocked by?". The open view lives in the live Compare's Relate side on the site (https://edgewise.manideep.info/#ask/compare) and in the local `edgewise demo`'s `/mcp/open` (the whole world, on your machine).

The relay serves the **demo store only** (world v2, about 3,949 nodes, 119 MB). This service does not open the 1M store: the UI loads a store whole into memory, and the million plan says it cannot do that at 1M. The 1M store is uploaded to its own slot (`million`) for the race server.

How the relay handles requests (the live service does the same, with its own limits in section 6a):

- It answers only to `edgewise-api.manideep.info` and the loopback names; any other `Host` gets `421`.
- It rate-limits per client, using the address Caddy appends (`--trusted-proxies 1`).
- It caps request bodies and writes nothing to disk.
- It logs a fixed allow-list of fields, with no paths, bodies or addresses.

## 2. The decisions this follows

| Decision | Where it is |
|---|---|
| new project `edgewise-demo` (Dec 3) | `PROJECT_ID` in `lib.sh`. Project ids are global; if this one is taken, use `PROJECT_ID=edgewise-demo-xyz ./create.sh` |
| region us-central1, Iowa (Dec 3) | `REGION` |
| budget alerts at $30 a month (Dec 3) | a Cloud Billing budget with alerts at 50%, 80%, 100% and forecast 100%. It warns; it does not stop spending (section 3) |
| address edgewise-api.manideep.info (Dec 3) | `DOMAIN`. The DNS record is yours to add (step 3) |
| Mani picks the billing account (Dec 3) | `create.sh` lists the open accounts and asks; it never chooses for you |
| **the small VM, kept on through judging (Dec 9)** | `e2-standard-2` (2 vCPU, 8 GB) in zone `us-central1-f`, 30 GB `pd-balanced` boot disk. These replace the Dec 3 choice (e2-small, 20 GB SSD). The runner needs the room: two Claude Code processes and Relate's MCP server per question, next to the public service |
| **live Compare on the subscription (Dec 9)** | the compare runner, using Claude Code headless (`claude -p`) signed in with Mani's token. No API key (section 6) |
| **idle stop until submission, then 24/7, then a budget stop (Dec 9)** | now: `./ops.sh idle-stop on 10`, so the VM stops after 10 minutes with no real use. From the submission (`GO_LIVE_AT`, 2026-12-12T02:00:00Z) it stays on 24/7; at `STOP_AT` it powers itself off. Both with `./ops.sh schedule set` (section 6, "The schedule") |
| VM spend cap about $13, then stop, not delete (Dec 4: $10; Dec 9: on through Dec 17, about $13) | `STOP_AT` is picked so the days on after go-live stay within the cap; `./ops.sh schedule set` prints the sum and the instant the cap would be reached. Stop, never delete: no script in the schedule deletes the VM, the disk or the IP. At about $1.83 a day, $13 is about 7.1 days on (section 3) |
| 1M store built on the laptop, uploaded | `./update.sh --stores-only --store million=<path>` |

Other choices the brief left open:

- **Debian 13 image**, because it ships Python 3.13 and Node.js in its own package sources (no third-party builds).
- **No Docker.** systemd units, a virtualenv, Caddy from its own apt repository.
- **SSH only through Google's IAP tunnel**, with OS Login. The firewall allows port 22 only from `35.235.240.0/20`. Port 22 is never open to the world unless you set `SSH_MODE=open`.
- **Secrets in Secret Manager.** The VM reads them with its own identity when the service that needs one starts (section 8).
- **Pinned tools.** Claude Code 2.1.340 is the version the runner's flags were checked against. Relate v1.6.0 is the version of `relate-db`, so the open side reads the same store files; Relate v1.5.0, the one the bench ran, cannot open them. Each installer checks the version before it switches anything.

## 3. Cost

List prices, us-central1 (Iowa), for a VM that is on all day.

| Item | Per day | Per month (730 h) | How it is worked out |
|---|---:|---:|---|
| VM, e2-standard-2, on demand | $1.61 | $48.92 | $0.06701142/h: 2 vCPU x $0.02181159 plus 8 GB x $0.00292353 |
| 30 GB balanced persistent disk | $0.10 | $3.00 | $0.10 per GiB-month |
| Static IP, attached | $0.12 | $3.65 | $0.005/h. An address attached to a stopped VM still counts as in use |
| Internet egress | about $0.04 | about $1.08 for 10 GiB | first 1 GiB free, then $0.12 per GiB. A compare stream is small text |
| Secret Manager, two secrets | about $0 | about $0 | at most cents; free allowances apply |
| Budgets, IAP tunnel, OS Login, firewall, VPC | $0 | $0 | no charge |
| **VM on** | **about $1.83** | **about $56** | |
| VM stopped (`./ops.sh stop`) | about $0.22 | $6.65 | only the disk and the IP keep billing |

The Claude side costs no dollars. The runs use Mani's Claude plan, so they count against its usage windows. The runner stops taking new runs while a window is 85% full (section 6).

Where the rates come from:

- **e2 rates**: derived from Google's E2 per-vCPU and per-GB rates. These are the rates behind the e2-small ($0.016752855/h) and e2-medium ($0.03350571/h) prices read on Dec 3; both prices come out exactly from them.
- **Disk rate**: the pd-balanced rate was not re-read on Dec 9.

Check both on Google's pages before relying on them: [VM instance pricing](https://cloud.google.com/products/compute/pricing/general-purpose), [Disk and image pricing](https://cloud.google.com/compute/disks-image-pricing), [Network pricing](https://cloud.google.com/vpc/network-pricing).

**Read this before leaving it on.**

| VM on for | Spend (VM, disk, IP) |
|---|---:|
| 1 day | $1.83 |
| 5 days | $9.14 |
| 6.25 days (go-live to the end of Dec 17, Pacific) | $11.44 |
| 7 days | $12.79 |
| about 7.1 days | **$13, the cap (Dec 9)** |
| 14 days | $25.58 |
| 21 days | $38.37 |

- **The $13 cap is about seven days of the VM on.** It was $10 (Dec 4); on Dec 9 Mani chose to keep the VM on through Dec 17, when the winners are announced, for about $13. `./ops.sh schedule set` works it out before it changes anything: the days between go-live and stop-at, times `VM_DAY_USD` ($1.83), against `SPEND_CAP_USD` ($13), with the instant the cap would be reached. Go-live 2026-12-12T02:00:00Z and stop-at 2026-12-18T08:00:00Z (midnight at the end of Dec 17, Pacific time) come to 6.25 days, $11.44; the cap would be reached at 2026-12-19T04:29:30Z. The days before go-live are not in that sum; idle stop keeps them to the minutes someone uses the VM. His rule is to stop the VM, not delete it: stopping keeps everything for $6.65 a month (the disk and the IP still bill, about $0.22 a day), and `./ops.sh start` brings it back in a minute or two.
- **The budget alerts are still set at $30 (`BUDGET_USD`, Dec 3).** A month at $56 crosses them:
  - 50% at about day 8;
  - 80% at about day 13;
  - 100% at about day 16;
  - the forecast alert fires early, because the forecast looks at the month.

  The scripts never change the budget by themselves. To set a new figure: `BUDGET_USD=<amount> ./create.sh`. That creates a budget only if none exists; change an existing one in the console.
- **Idle stop** (on at 10 minutes until the submission) saves the VM's $1.61 a day for every idle day. The cost is that the first visitor after a stop sees the example run until someone starts the VM again. From go-live it is off for good.

## 4. The runbook

Run everything from `deploy/gcp/` in the repository, on the laptop. You need:

- the Google Cloud CLI (`gcloud --version` works here: 558.0.0);
- `git` and `curl`;
- Claude Code (for `claude setup-token`).

### Step 0. Look at the plan (no account needed)

```bash
cd deploy/gcp
./create.sh --dry-run
```

It prints every command it would run, in order, and runs none. Nothing is created.

### Step 1. MANI: log in to Google Cloud

```bash
gcloud auth login
```

This opens a browser. It is yours alone: nobody else can sign in as you.

The laptop's existing gcloud default project (`gen-lang-client-...`) is left alone. Every script here sets the project explicitly and never changes your default.

### Step 2. MANI: create the cloud side

```bash
./create.sh
```

It shows the plan and asks once. Then, in order:

1. creates the project `edgewise-demo` (if the id is taken, it tells you how to pick another);
2. **MANI: lists your open billing accounts and asks which one pays.** It never picks one for you, even if you have only one. To skip the question next time: `BILLING_ACCOUNT=<id> ./create.sh`;
3. enables the APIs (compute, secret manager, IAP, OS Login, budgets);
4. creates the **$30 monthly budget**, with email alerts at 50%, 80%, 100% and forecast 100%, counting what the project costs before credits;
5. creates the VM's service account (it holds no project role) and the empty secret `edgewise-api-key`, and lets that account read that one secret;
   - 6b. creates the empty secret `edgewise-claude-token` for the compare runner's sign-in, which that account may also read;
6. gives your login the roles to SSH in (OS Login admin, IAP tunnel user, instance admin);
7. creates a private network and **a firewall that allows only tcp 80 and 443 from anywhere, and tcp 22 only from Google's IAP range**;
8. reserves the static IP;
9. creates the VM: `e2-standard-2`, Debian 13, 30 GB `pd-balanced`, in `us-central1-f`, shielded VM, OS Login, deletion protection on.

It is safe to run again: every step checks first and skips what exists. It ends by printing the IP address. **Copy it.**

### Step 3. MANI: add the DNS record

Where `manideep.info` is managed, add exactly this:

| Field | Value |
|---|---|
| Type | `A` |
| Name / Host | `edgewise-api` (the full name becomes `edgewise-api.manideep.info`) |
| Value / Points to | the IP address `create.sh` printed (also: `gcloud compute addresses describe edgewise-ip --region us-central1 --project edgewise-demo --format='value(address)'`) |
| TTL | `300` |

- If your DNS provider asks for the whole name, type `edgewise-api.manideep.info`.
- Do not add an `AAAA` record.
- If the domain sits behind Cloudflare, set the record to **DNS only** (grey cloud) until the certificate has been issued.

Check it from the laptop. Wait until it prints the IP:

```bash
dig +short A edgewise-api.manideep.info
```

### Step 4. Install the machine

```bash
./provision.sh
```

Over the IAP tunnel it installs:

- **Base**: Python 3.13, a dedicated `edgewise` user, a 1 GB swap file, Caddy (from Caddy's own apt repository), a health timer, log limits and automatic security updates.
- **The public service**: the `edgewise` systemd unit. It restarts on failure, has memory limits and runs in a sandbox.
- **The live service** (`LIVE=on`, the default): the `edgewise-live` unit and its Caddy route `/etc/caddy/routes.d/10-live.caddy` (section 6a). systemd makes its state folder `/var/lib/edgewise-live` (mode 0700). Whether the unit stays on is decided by the release on the VM, never by a timer. If that release has the live service's code (`app/src/edgewise/runner/live.py` under `/opt/edgewise/current`), provision keeps the unit on, adds the route, restarts the service and waits up to 90 s, only to report. A service still loading after that stays on, with its route; provision says so and where to look (`./ops.sh logs live`). Until it is ready its routes answer `502` or `503 warming`, and the health timer gives it 300 s from its start before it counts a miss (section 7). If the release has no live service code yet, provision turns the unit off and removes the route, and says so: run `./update.sh`, then `./provision.sh` again. `LIVE=off` removes the route and turns the unit off, and `/mcp/*` goes back to the relay.
- **The compare runner**:
  - Node.js and npm from Debian;
  - **Claude Code 2.1.340** from npm at exactly that version, installed as an unprivileged user and checked with `--version` before it goes live;
  - **Relate v1.6.0**, trusted only after its signed `SHA256SUMS` and the binary's sha256 both check out;
  - the runner's own user `edgewise-runner`, its unit, its Caddy route, and the helper `edgewise-runner-ctl`.
- **The idle stop timer**, installed, and on only when `IDLE_STOP_MIN` (first provision) or `./ops.sh idle-stop on` asks for it.
- **The schedule's VM side**: `edgewise-schedule`, its boot unit and the go-live and stop-at services. Provision installs the program and runs `edgewise-schedule sync`, which takes the times from the VM's metadata. It never writes `schedule.conf` or the two timers itself, so a re-provision keeps the schedule.

On a fresh VM it installs **no application code and starts nothing yet**.

Caddy asks Let's Encrypt for the certificate as soon as it starts. That works only once step 3's record resolves; the script warns if it does not. You can run it again whenever `vm/` changes.

Settings it reads (all in `lib.sh`; `local.env` overrides; nothing secret):

| Setting | Default | What it does |
|---|---|---|
| `RUNNER` | `on` | `off` serves the public service only |
| `CLAUDE_CODE_VERSION` | `2.1.340` | the pinned Claude Code version |
| `CLAUDE_CODE_METHOD` | `npm` | `native` uses Anthropic's own installer, if the npm package is ever missing |
| `RELATE_VERSION` | `v1.6.0` | the pinned Relate version |
| `RUNNER_ORIGINS` | empty | page addresses allowed besides `https://edgewise-relate.web.app` |
| `LIVE` | `on` | the live service and its route; `off` sends `/mcp/*` back to the relay and serves no `/api/brief` |
| `LIVE_PORT` | `8850` | its loopback port; it must differ from the relay's (8820) and the runner's (8840) |
| `LIVE_ORIGINS` | empty | page addresses allowed besides the three the service knows already (`https://edgewise.manideep.info`, `https://edgewise-relate.web.app`, `https://edgewise-relate.firebaseapp.com`). A comma list of `https://` addresses, checked like `RUNNER_ORIGINS`. Idle stop counts a visitor from them too |
| `ALERT_EMAIL` | empty | where `./ops.sh uptime set` sends the alert when no `--email` is given |
| `IDLE_STOP_MIN` | `0` | idle stop: 0 is off. It is read on the first provision only; later, use `./ops.sh idle-stop` |
| `GO_LIVE_AT` | empty | UTC, e.g. `2026-12-12T02:00:00Z`. Read by `./ops.sh schedule set` when no `--go-live` is given; the VM's metadata holds the time in force |
| `STOP_AT` | empty | UTC. Read by `./ops.sh schedule set` when no `--stop-at` is given |
| `VM_DAY_USD`, `VM_STOPPED_DAY_USD`, `SPEND_CAP_USD` | `1.83`, `0.22`, `13` | the cost line of `./ops.sh schedule` (section 3) |

### Step 5. Put the code and the demo store on it

```bash
./update.sh --store demo=$HOME/Downloads/Edgewise/data/demo-v2.rl
```

What it does:

1. Packages the **committed** tree with `git archive`: `src`, `scopes`, the schemas and `deploy/gcp/demo-links.toml`. Nothing from `bench/`, no stores.
2. Uploads it and the store, with checksums.
3. Builds the virtualenv from `pyproject.toml`'s pinned dependencies and caches the embedding model once.
4. Switches the `current` link and restarts the service, the runner and the live service (when its unit is on).
5. **Checks on the VM**: `/health`, the link's own view, a real MCP `initialize` on the relay's `/mcp/scoped`, the runner's `/api/compare/health`, and the live service's `/api/live/health` until it says `"ready": true`. The live service loads the store and the embedding model first, so it gets 300 s, the same time the health timer gives it after a start (`LIVE_WAIT_SECONDS` in `vm/release.sh`, `LIVE_WARM_SECONDS` in `vm/edgewise-healthcheck`). On the first release the relay, the runner (making its two store copies) and the live service all warm up at once on 2 vCPUs; 300 s keeps a slow start from rolling the release back.
6. If any check fails, it puts every link back exactly where it was and restarts the old release.
7. Checks `https://edgewise-api.manideep.info` from the laptop. It reports whether the compare runner is live and whether the live service is ready.

When the runner starts on a new store, it makes its own two copies of the demo store. It writes the crew region into one copy and holds that region against the bench's crew set. This takes about a minute. Until it finishes, the runner says it is not live and the page plays the example run.

**Adding the live service to a VM that already runs** (Dec 9). The order matters, because provision only turns the live service on when the release on the VM has its code (`app/src/edgewise/runner/live.py`):

```bash
./update.sh --store demo=<path to demo-v2.rl>   # ships the code; the live unit is not on yet, so nothing waits for it
./provision.sh                                  # turns it on, adds the route (/mcp/* moves to it), reports ready
./ops.sh status                                 # "live service: active", its memory, "ready": true, "live route: on"
```

### Step 6. MANI: sign the compare runner in

```bash
claude setup-token        # on the laptop: a browser sign-in to your Claude account; it prints a long-lived token once
./ops.sh claude-token     # paste that token at the hidden prompt; the runner restarts and fetches it
./ops.sh runner check     # every piece it needs, each "ok" or "NO" (the token shows as "present (not shown)")
./ops.sh runner once "a question of your own"   # one real run from the VM, both sides, steps as they come
```

The token goes from the hidden prompt straight into Secret Manager (section 8). `runner once` counts against the plan like a visitor's run; the day's caps do not apply to it.

### Step 7. Look at it

```bash
curl -s https://edgewise-api.manideep.info/health          # {"ok":true}
open https://edgewise-api.manideep.info/                   # the UI, the scoped link's view
curl -s -H 'Origin: https://edgewise-relate.web.app' https://edgewise-api.manideep.info/api/compare/status   # "live":true
curl -s https://edgewise-api.manideep.info/api/live/health                     # {"ok": true, "ready": true, "world": "v2"}
curl -s 'https://edgewise-api.manideep.info/api/brief?q=which%20tickets%20is%20QRY-49%20blocked%20by%3F'   # QRY-112 and TLY-7 on the scoped side
claude mcp add --transport http edgewise-scoped https://edgewise-api.manideep.info/mcp/scoped
./ops.sh status
```

The `claude mcp add` line reaches the live service (K1). On the scoped link, "which tickets is QRY-49 blocked by?" returns QRY-112 and TLY-7.

The site's Compare view talks to `https://edgewise-api.manideep.info/api/compare`. The front-end contract is in `docs/compare-runner.md`: endpoints, events, status codes, and when the page falls back to the example run.

### Step 8. Later: the 1M store and the race

```bash
./update.sh --stores-only --store million=<path to the 1M store>   # uploaded, checksummed, atomically linked
./ops.sh secret                                                     # MANI: paste the API key at a hidden prompt
```

Then enable the race slot (section 9).

### Step 9. MANI: the schedule, the cap, and after judging

```bash
./ops.sh idle-stop on 10   # now: stops after 10 minutes with no real use
./ops.sh schedule set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-18T08:00:00Z   # 24/7 from submission, off after Dec 17 at $11.44
./ops.sh schedule status   # what is set, at Google and on the VM, and the cost
./ops.sh stop              # by hand, any time: compute stops, $6.65 a month remains; the page plays the example run
./ops.sh start             # back again (the services start by themselves)
```

At `STOP_AT` the VM powers itself off, and it powers off again at any later boot until the stop-at is cleared or moved: `./ops.sh schedule clear --stop-at` (or `schedule set --stop-at <later>`), then `./ops.sh start`. Both work while the VM is stopped.

Delete only when Mani says so:

```bash
./ops.sh teardown            # deletes the VM, the disk and the IP; the project, budget and secrets stay
./ops.sh teardown --project  # or deletes the whole project (Google keeps it 30 days)
```

After a teardown, remove the DNS record for `edgewise-api.manideep.info`.

## 5. Day to day

| I want to | Command |
|---|---|
| ship new code (HEAD) | `./update.sh` |
| ship a different commit | `./update.sh --ref <branch, tag or hash>` |
| ship a new demo store | `./update.sh --stores-only --store demo=<path>` |
| undo the last release | `./update.sh --rollback` (again to go forward) |
| undo a store too | `./update.sh --rollback --rollback-store demo` |
| see how it is doing | `./ops.sh status` |
| read logs | `./ops.sh logs` (or `runner`, `live`, `caddy`, `health`, `idle`, `schedule`, `release`; add `-f` to follow) |
| see whether the compare runner is live, and why not | `./ops.sh runner check` |
| run one question from the VM | `./ops.sh runner once "QUESTION"` |
| put in a new sign-in token | `./ops.sh claude-token` |
| change a runner setting | `./ops.sh runner set EDGEWISE_RUNNER_DAILY_RUNS=40`, `./ops.sh runner unset EDGEWISE_RUNNER_DAILY_RUNS`, `./ops.sh runner show` |
| restart the runner | `./ops.sh runner restart` |
| let the VM stop itself when nobody uses it | `./ops.sh idle-stop on 10` (5 at least), `./ops.sh idle-stop off`, `./ops.sh idle-stop status` |
| keep it on 24/7 from an instant, and power it off at another | `./ops.sh schedule set --go-live <UTC> --stop-at <UTC>` (either alone) |
| see the schedule and what it costs | `./ops.sh schedule status` |
| take a time back | `./ops.sh schedule clear` (both), `--go-live` or `--stop-at` |
| get an email when the site is down | `./ops.sh uptime set --email ADDRESS`, then `./ops.sh uptime test` (section 6a) |
| see or remove the uptime alert | `./ops.sh uptime status`, `./ops.sh uptime clear` |
| get a shell | `./ops.sh ssh` |
| pause the compute bill | `./ops.sh stop` / `./ops.sh start` |
| see what it costs | `./ops.sh cost` (prints the console link) |

`--dry-run` works on every script and every command. It prints what would run on the VM or in Google Cloud and runs none of it.

What an update does on the VM (`vm/release.sh`):

1. Verifies the checksums.
2. Extracts into `/opt/edgewise/releases/<id>`.
3. Reuses the virtualenv if the pinned dependencies did not change, and checks the code imports with them.
4. Switches `/opt/edgewise/current` with one rename, so no request sees half a release.
5. Restarts the service, the runner and the live service, then runs the checks (the live service must say ready).
6. On a failure, restores every link and deletes what it made.

A failed release never becomes "previous". It keeps the last three releases and the last two files of each store.

## 6. The compare runner

**What it is.** `python -m edgewise.runner serve` (`src/edgewise/runner`), run from the current release.

- It listens on loopback port 8840. Caddy sends it `/api/compare/*` and nothing else.
- Each question starts two brand-new Claude Code sessions (`claude -p`, stream-json, model `claude-sonnet-5-5`, the bench's primary). Each session gets a new empty home, config folder, temp folder and working folder. Nothing is saved and no settings file is read; only the sign-in token is passed in.
- **open**: Claude with Relate's own MCP server (`relate serve`) over the whole store. It gets the question alone.
- **scoped**: before Claude starts, Edgewise finds its brief for the question under the crew grant (path memory off), and the brief comes with the question, as in the example runs. This Claude has no tool at all.
- The open side may call its one server's tools and nothing else: no built-in tools, no other MCP server, no slash commands, no browser. The scoped side has no server and no tool. Anything not allowed is denied, never asked.
- If the brief cannot be built, neither side starts and nothing is spent; the page plays the example run.
- Both sides are streamed to the page as steps while they happen.

**Limits** (the defaults; each one is an `EDGEWISE_RUNNER_*` setting):

| Limit | Default |
|---|---|
| questions running at once, for everyone | 1 |
| questions per visitor per UTC day | 5 |
| questions per UTC day, for everyone | 60 |
| one question, both sides, start to finish | 90 s |
| model turns per side | 12 |
| question length | 3 to 300 characters |
| no new run while a Claude usage window is this full (read from Claude Code's own rate-limit events) | 85% |
| pages allowed to call it (CORS) | `https://edgewise-relate.web.app`, plus `RUNNER_ORIGINS` |

**When it cannot run**, it says why: not signed in yet, store copies still being made, busy, a cap reached, or resting for the usage window. The page then plays the example run. Status codes and payloads are in `docs/compare-runner.md`.

**Its settings.**

- `/etc/edgewise/runner.env` is written by `provision.sh`: paths, port, loopback, one trusted proxy, allowed origins.
- `/etc/edgewise/runner.local.env` holds changes by hand. Make them with `./ops.sh runner set NAME=VALUE`, which:
  - checks the value with the runner's own settings code first, so a value it cannot use is refused and nothing changes;
  - then restarts the runner.
- Host, port and state folder are not changeable by hand; Caddy and the sandbox depend on them.
- Two settings worth knowing:
  - `EDGEWISE_RUNNER_PROMPT_MODE=append` adds the bench's prompt to Claude Code's own instead of replacing it;
  - `EDGEWISE_RUNNER_EFFORT=high` sets the effort (`low`, `medium` or `high`).
- The model is Sonnet only. `EDGEWISE_RUNNER_MODEL` takes another Sonnet id, and anything else (Opus, Haiku, an alias) is refused.

**Versions.** To change the pinned Claude Code:

```bash
CLAUDE_CODE_VERSION=<x.y.z> ./provision.sh
```

The new version is installed beside the old one and switched with one rename, and the runner restarts on it. The one before is kept in `/opt/claude-code-<version>` for going back. If the npm package is ever missing, `CLAUDE_CODE_METHOD=native ./provision.sh` uses Anthropic's own installer, asked for the same exact version.

**Idle stop.** `./ops.sh idle-stop on N` (N is 5 at least; 10 until the submission) makes the VM stop itself after N minutes with no real use. Only four things are real use:

- **an SSH session**: a login (`who`), or any sshd session process. A release or an `./ops.sh` command from the laptop is one too; those run without a terminal, which `who` alone would miss;
- **a compare run**: the runner writes its day file when it admits a run, and its usage file when Claude reports a usage window, and at no other time;
- **a browser on the site calling the runner**: a line in Caddy's access log for `GET /api/compare/status`, or `POST /api/compare/stream` or `/api/compare/run` (or their CORS preflights), whose `Origin` is one the runner allows (`https://edgewise-relate.web.app`, plus `RUNNER_ORIGINS`). `vm/runner.caddy` writes the origin into each line (`log_append`, Caddy 2.8 and later; provision's `caddy validate` checks it);
- **a browser on the site calling the live service**: a line for `GET /api/brief` (the Ask box, any query), `/api/brief/runs/<id>` (a receipt), `/api/fence` or `/api/fence/receipts` (or their CORS preflights), whose `Origin` is one the live service allows (`https://edgewise.manideep.info`, `https://edgewise-relate.web.app`, `https://edgewise-relate.firebaseapp.com`, plus `LIVE_ORIGINS`). `vm/live.caddy` writes the origin the same way. Provision writes `LIVE_ORIGINS` into `/etc/edgewise/deploy.env`, and idle stop reads it from there as data; it never runs the file.

A request the service refused with `429` still counts: someone on the site sent it. Each service's origins count only on its own routes.

Not use: scanners and crawlers (any other path, or no site origin), `/api/compare/health` and `/api/live/health` (the health checks; the VM's own health timer calls the services on loopback and never reaches Caddy), `/mcp/*` (MCP clients send no origin, so anyone could keep the VM on there), a page on `localhost` or `127.0.0.1` (never the site, even if listed), and `./ops.sh status`, which marks its request with `?probe=ops`.

Idle stop reads only the path and the origin of an Ask, never its query. The question is not in the log anyway: Caddy drops it first (section 7).

It never stops the VM in its first N minutes after a boot, nor from 30 minutes before `GO_LIVE_AT` onward. When it cannot tell, it keeps the VM on and says why in `./ops.sh logs idle`: a schedule it cannot read, or an access log it cannot read. A malformed log line is skipped, never fatal. A stopped VM keeps its disk and IP (and their $6.65 a month), and `./ops.sh start` brings everything back. While it is stopped, the page plays the example run.

### The schedule: idle stop now, 24/7 from submission, off at the budget

```mermaid
flowchart LR
  A["now<br/>idle stop, 10 min"] -->|"GO_LIVE_AT<br/>2026-12-12T02:00:00Z<br/>Fri 18:00 PST"| B["on 24/7<br/>idle stop off for good"]
  B -->|"STOP_AT<br/>e.g. 2026-12-18T08:00:00Z<br/>$11.44 of the $13"| C["powered off<br/>disk and IP kept"]
  C -->|"schedule clear --stop-at,<br/>then ops.sh start"| B
```

| When | What happens | Who does it |
|---|---|---|
| now until 30 minutes before go-live | the VM stops itself after 10 minutes with no real use | `edgewise-idle-stop` (`./ops.sh idle-stop on 10`) |
| 15 minutes before go-live | Google starts the VM if it is stopped. Google may begin a start up to 15 minutes late, so it is asked for 15 minutes early; idle stop holds from 30 minutes before | the instance schedule `edgewise-go-live-YYYYMMDD-HHMM`, one start, expiring an hour after go-live |
| go-live | idle stop off for good: `IDLE_MIN=0` and its timer disabled. The VM stays on 24/7 | the persistent `edgewise-go-live.timer`; also any boot after it (`edgewise-schedule-boot.service`) |
| stop-at | the VM powers itself off; Google marks it TERMINATED, the disk and the IP are kept | the persistent `edgewise-stop-at.timer`; also any boot after it, until the stop-at is cleared or moved later |

```bash
./ops.sh schedule set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-18T08:00:00Z [--dry-run]
./ops.sh schedule set --stop-at 2026-12-17T08:00:00Z     # either one alone; the other stays as it is
./ops.sh schedule status                                 # the times, Google's schedule and grant, the VM's timers, the cost
./ops.sh schedule clear [--go-live|--stop-at]            # both, or one
```

`schedule set` prints the plan first, in UTC, Pacific and Central, with the cost line. It refuses a time that is not UTC (`2026-12-12T02:00:00Z`, `...T02:00Z` or `...+00:00`), a time in the past, a go-live less than 20 minutes away, and a stop-at at or before the go-live (the one given or the one already set). With no flags it takes `GO_LIVE_AT` and `STOP_AT` from the settings.

Where the times live: in the VM's metadata (`edgewise-go-live-at`, `edgewise-stop-at`), which can be changed while the VM is stopped. On the VM, `edgewise-schedule sync` copies them into `/etc/edgewise/schedule.conf` and writes the two timers (`OnCalendar` at the instant, in UTC, `Persistent=true`). At every boot it syncs again before it decides anything, so a cleared or moved stop-at is seen before the VM would power off. When the metadata server cannot be reached, the last copy stands. Each action checks its instant again, so a timer firing for a time since moved later does nothing. The date arithmetic is plain bash (`vm/edgewise-clock.sh`), the same on the laptop's BSD and the VM's GNU tools.

**What Google needs** ([Schedule a VM to start and stop](https://cloud.google.com/compute/docs/instances/schedule-instance-start-stop), "Required roles"):

- The **Compute Engine Service Agent**, `service-PROJECT_NUMBER@compute-system.iam.gserviceaccount.com`, must hold `compute.instances.start` and `compute.instances.stop`. It exists once the Compute Engine API is enabled (`create.sh` enables it). The page names `roles/compute.instanceAdmin.v1` and allows a custom role with those permissions. `schedule set` uses the custom role `edgewiseScheduleStartStop`, which holds exactly those two and no more. It creates the role, grants it to the agent and enables `iam.googleapis.com` for it. The person running it needs to be allowed to create roles and set the project's IAM policy (an owner is).
- A VM follows **one** instance schedule, in the same region; `schedule set` warns when another is attached. A schedule must be detached before it is deleted, which `schedule clear` does in that order.
- Starts can begin **up to 15 minutes late**, hence the 15 minutes early.

Nothing in the schedule deletes the VM, the disk or the IP: it only starts and stops.

## 6a. The live service

**What it is.** `python -m edgewise.runner live` (`src/edgewise/runner/live.py`), run from the current release as the unit `edgewise-live` (`vm/edgewise-live.service.tmpl`).

- It listens on loopback port 8850. Caddy sends it `/api/brief*`, `/api/fence*`, `/api/live/*` and `/mcp/*` (`vm/live.caddy`, installed as `/etc/caddy/routes.d/10-live.caddy`).
- It answers the Ask box. For one question it computes two briefs with Relate: the scoped side under the crew grant, and the open side over the whole world. No model is called.
- It serves the public MCP link, `/mcp/scoped`. On the VM it moved here from the relay (K1), so each call is limited and counted per visitor. The retired `/mcp/open` gets `410` (section 1).
- It needs no secret, no key and no network. It reads the demo store `/var/lib/edgewise/stores/demo.rl` read-only (the relay has the same file open read-only) and the embedding model from the offline cache.
- It writes only `/var/lib/edgewise-live` (mode 0700, owned by `edgewise`): a keyed-hash secret it makes itself, the hash-chained receipts file, and its grants home. Visitors are counted by a keyed hash of their address, never the address.

**Limits.** The two rates are set in the unit (`--brief-per-minute 20 --mcp-per-minute 60`). The rest are fixed in the service's code, except the 1 MB body cap, which is Caddy's.

| Limit | Value | Answer |
|---|---|---|
| Ask questions (`/api/brief`, cached answers too) per address | 20 a minute | `429`, with `Retry-After` |
| MCP requests (`/mcp/scoped`, and the retired `/mcp/open`) per address | 60 a minute | `429` |
| other `/api/*` requests per address (not `/api/live/health`) | 120 a minute | `429` |
| question length | 3 to 300 characters | `400` |
| query string | 2 KB | `414` |
| MCP request body | 64 KB | `413` |
| any request body, at Caddy | 1 MB | `413` |
| a `Host` other than `edgewise-api.manideep.info` or loopback (`/api/live/health` answers any, like the relay's `/health`) | | `421` |
| a page origin it does not know | | `403` |
| one brief | 2 s | `504`; the work finishes and is cached, so asking again answers |
| questions waiting at once | 8 | `503 busy` |
| the first seconds after a start | | `503 warming`, with `Retry-After: 5` |

The address is the one Caddy appends to `X-Forwarded-For` (`--trusted-proxies 1`). A visitor cannot choose it.

**Memory.** The VM has about 7,950 MB; provision prints the exact figure. Each service's cap is a share of it, and the three shares come to 100% with the runner on:

| Service | `MemoryMax` (killed and restarted above it) | `MemoryHigh` (slowed above it) | Measured or estimated |
|---|---:|---:|---|
| relay | 35%, about 2,782 MB | 85% of max, about 2,365 MB | 567 to 599 MB after a real find (three runs) |
| compare runner | 50%, about 3,975 MB | 85% of max, about 3,379 MB | 470 MB idle; about 1.5 GB during a run (estimate) |
| live service | 15%, about 1,192 MB | 85% of max, about 1,013 MB | 726 to 749 MB after the release test (two runs) |
| **sum of the caps** | **100%** | | |

The caps are ceilings, not reservations. The three together are expected to use about 3 GB; the rest is for the OS and the page cache. Caddy, sshd and the OS sit outside the caps, and the 1 GB swap file takes a short spike. With `RUNNER=off` the relay gets 55% and the live service keeps 15%. The relay's and the runner's caps did not change.

**Answer files.** The MCP `answer` tool on the public link writes one file per call, `/var/lib/edgewise-live/home/answers/<16 hex digits>.json`. An answer holds up to 4,000 characters, about 50 KB at most as escaped JSON. At the MCP limit, one address could write 86,400 a day. The health timer (every minute) keeps the newest 2,000 and removes the rest, so the folder stays under about 100 MB whatever the rate. A rule by age alone (a day) would not bound it.

- It removes only regular files named like an answer, in that folder. It runs as the service's user, `edgewise`, and does not follow links.
- No question breaks. Recording an answer ends its question, so no open question reads its file. `why` on a removed answer id says `Unknown answer id`.
- The journal gets one line when it removes something: `removed the N oldest answer file(s) from ...; the newest 2000 stay`.
- `edgewise audit verify`, run by hand on that home, would report each removed answer as gone from `answers/`. Nothing on the VM runs it.

**Settings.** `LIVE`, `LIVE_PORT` and `LIVE_ORIGINS` (step 4's table), applied by `./provision.sh`.

### The uptime alert (K4)

Google Cloud Monitoring checks the server from outside, so an email comes even when the VM cannot send one.

```bash
./ops.sh uptime set --email ADDRESS    # once; safe to run again: it makes only what is missing
./ops.sh uptime test                   # proves the email comes, then removes its test check
./ops.sh uptime status                 # the checks, the policy, the channel, open alerts
./ops.sh uptime clear                  # removes all of it
```

`uptime set` enables `monitoring.googleapis.com` and makes each of these only if it is missing:

- the email channel `Edgewise alerts`. Google may send the address a message to confirm it;
- five HTTPS uptime checks, every 5 minutes, from Google's checker regions, with the certificate checked and a 10 s timeout:
  - `edgewise-site`: the site on Firebase, `https://edgewise.manideep.info/` (`SITE_DOMAIN`), a 2xx whose body matches `<title>Edgewise`;
  - `edgewise-live-health`: the brief API's service, `https://edgewise-api.manideep.info/api/live/health`, a 2xx whose body matches `"ready": *true`. It says ready only once the store is open and the walkers are warm. The check reads health and not `/api/brief` itself, because a question every 5 minutes from six regions would leave a receipt each time and count as visitors on the fence page;
  - `edgewise-fence-reached`: the fence counts, `https://edgewise-api.manideep.info/api/fence`, a 2xx whose body matches `"reached": *0[,}]`, so `reached` must be 0. If a scoped answer ever reaches an item outside its region, this check fails and the same email comes as for an outage. The live service's journal then holds one error line per such receipt, `the fence was crossed: receipt N (link) reached M item(s) outside the scoped region`, with no question in it. The check sends no origin, so the service counts no visitor for it and idle stop does not count it as use;
  - `edgewise-relay-health`: `https://edgewise-api.manideep.info/health`, a 2xx whose body matches `"ok": *true`;
  - `edgewise-runner-health`, with `RUNNER=on`: the compare runner, `https://edgewise-api.manideep.info/api/compare/health`, a 2xx whose body matches `"ok": *true` (the process is up; whether it may run now is `"live"`, which a check does not hold it to);
- the alert policy `edgewise uptime`, on the checks of both names. It opens an incident when a check fails from 2 regions or more, so one region's network trouble is not an outage. It emails the channel. An incident closes when the check passes again.

Run again with another `--email`, it points the existing policy at that address.

**The timing.** A check runs every 5 minutes, so an outage is seen 5 to 10 minutes after it starts, and the email follows within a few minutes.

**`uptime test`** makes a third check, `edgewise-uptime-test`, on `/health` every minute. Its body must hold a text that is never there, so it fails from every region, as in a real outage, and goes through the real policy and channel. The command looks for a new open alert every 30 s, for up to 20 minutes. Expect one after about 3 to 10 minutes. Then, or on a failure or Ctrl-C, it deletes the test check. The incident closes by itself about 30 minutes after the test check is gone. The email it sends is the proof.

**Cost.** 5 checks, 6 checker regions, 12 runs an hour, 730 hours: about 262,800 runs a month. Google's pricing page lists 1 million uptime check runs a month free per project; email channels and alert policies cost nothing. These terms were not re-read on Dec 9: see [Cloud Monitoring pricing](https://cloud.google.com/stackdriver/pricing).

**Before go-live,** idle stop may stop the VM, and every stop is an outage to the checks, so it sends an email. Set the alert after go-live, when idle stop is off for good, or `./ops.sh uptime clear` while idle stop is on. A stop-at stop sends one too.

Uptime checks do not count as real use for idle stop: it ignores `/health`, `/api/live/*` and `/api/compare/health`, and a fence call with no site origin, as the fence check is.

## 7. What protects it

- **Network**: only tcp 80/443 in from anywhere; SSH only from Google's IAP range; no other ingress rule. Every service listens on loopback only; Caddy is the one door.
- **HTTPS**: Caddy gets and renews the certificate itself, redirects HTTP to HTTPS, and sends HSTS.
- **The public service**:
  - its own user;
  - a read-only filesystem except its run folder; no home; a private `/tmp`;
  - no new privileges, no capabilities, IP sockets only;
  - memory capped: slowed at `MemoryHigh`, killed and restarted at `MemoryMax`, at 35% of RAM with the runner on;
  - at most 256 tasks.
- **The compare runner**:
  - its own user, `edgewise-runner`, so the public service cannot read the sign-in token;
  - the same sandbox, with two differences Claude Code needs: netlink sockets (Node lists the network interfaces) and writable-executable memory (JavaScript engines compile code at run time);
  - memory capped at 50% of RAM;
  - at most 512 tasks;
  - stopping it stops every Claude Code process and Relate MCP server it started;
  - a run killed for memory fails that run only.

  It answers only the site's origin, caps request size, and holds the limits in section 6.
- **The live service**:
  - the public service's user `edgewise`, so it can read the store, and the same sandbox: a read-only filesystem except its state folder, no home, a private `/tmp`, no new privileges, no capabilities, IP sockets only;
  - its state folder `/var/lib/edgewise-live` is mode 0700;
  - no secret and no network: it needs neither;
  - memory capped at 15% of RAM (section 6a), at most 256 tasks;
  - the per-address limits, size caps, and Host and origin checks in section 6a.
- **Restarts**:
  - systemd restarts every service on any exit;
  - a timer checks each one's health every minute (the live service at `/api/live/health`) and restarts it after three misses in a row;
  - a live service still loading (`"ready": false`) is not a miss in its first 5 minutes after a start; after that it is. A release waits the same 5 minutes for it before it rolls back;
  - the timer keeps out of the way while a release is installing;
  - from outside, Google's uptime checks email when the site is down (section 6a).
- **Logs**:
  - the public service logs only a fixed allow-list of fields (no URL paths, bodies, addresses or secrets);
  - the runner logs no token and no question text;
  - the live service logs the route name, the status, the time taken and whether the answer came from its cache: no question, no path, no address. Its receipts hold no question text;
  - the Ask box's question travels in the URL (`/api/brief?q=...`). Caddy rewrites the URL before it writes a line, both in the access log and in its own log in the journal (which records the request when a service fails, a 502 for example). It keeps the path. It drops each `&`-separated part of the query that holds a `q` in any form (`q`, `Q`, `%71` or `%51`, in the name or the value), and everything from the first `#` or `%3F` (an encoded `?`) on. The other parts stay: `/api/brief?q=...&lang=en` is logged as `/api/brief?lang=en`, and `?probe=ops` stays for idle stop. One regexp does it (`vm/Caddyfile.tmpl`). It replaced Caddy's `query` filter on Dec 10: that filter logs a URL unchanged when Go cannot parse it, and `GET http://<host>/api/brief?q=<question>#%zz` was answered and logged whole. The health checks and the release script call only URLs with no question in them;
  - Caddy's access log drops client addresses, request headers and response headers, and rolls at 20 MiB, five files, seven days. On the runner's and the live service's routes it keeps one field more, the calling page's origin, for idle stop. An origin names the site, not the person. Its own log in the journal drops addresses and headers too;
  - the journal is capped at 300 MB and 14 days.
- **The VM's identity**: a dedicated service account with no project role. Its only permissions are reading its two secrets.
- **Updates**: Debian security updates install themselves. Claude Code's own updater is off; versions change only through `provision.sh`.

What it does not do:

- The public link is public on purpose; the world behind it is invented.
- A request flood beyond the per-address limit is not stopped at the network edge. At this size that is accepted.

## 8. Secrets

There are two secrets:

- the race server's API key;
- the compare runner's Claude Code sign-in token.

Neither ever touches the repository, this laptop's disk, a command line, a log or this runbook.

- `./create.sh` makes both secrets **empty**, in `us-central1`: `edgewise-api-key` and `edgewise-claude-token`. The VM's account may read these two and nothing else.
- **The token, MANI**:
  1. `claude setup-token` on the laptop signs in through the browser and prints a long-lived token once.
  2. `./ops.sh claude-token` reads it from a **hidden prompt** and pipes it straight into `gcloud secrets versions add --data-file=-`. It is not echoed, not written to a file and not put in an argument.
  3. It then restarts the runner, so the runner fetches it.
- **The key**: `./ops.sh secret`, the same way, when the race needs it.
- On the VM, each unit's first line runs `/usr/local/sbin/edgewise-fetch-secret` as root.
  - It reads the secret with the VM's own identity and writes one file: `/run/edgewise-runner/secrets.env` for the token (`CLAUDE_CODE_OAUTH_TOKEN`), or `/run/edgewise-race/secrets.env` for the key.
  - The file is mode 0600, owned by that service's user, on a memory-backed folder that goes away when the service stops.
  - The unit loads it with `EnvironmentFile`. The helper refuses an empty value, or one an env file cannot carry, and prints only the file's name.
- The runner hands the token to each Claude Code process through its environment, and to nothing else.
  - It never passes on an `ANTHROPIC_API_KEY`, even if one were set.
  - Without a token, the runner still starts, answers its health check and says it is not live.
- To rotate the token: `./ops.sh claude-token` again. To rotate the key: `./ops.sh secret`, then `./ops.sh ssh sudo systemctl restart edgewise-race`.
- If either is ever pasted somewhere it should not be, revoke it first (the Anthropic console for a key, your Claude account for the token), then add the new one.

## 9. The race slot

The public service is `relay serve --demo`, which serves only its own routes and `404`s the rest. So the race server (lane X, `src/edgewise/race/`) sits **beside** it as another process, and Caddy sends its paths to it. Both halves are ready and off:

1. **The process.** `/usr/share/edgewise/edgewise-race.service.example` (also `vm/edgewise-race.service.example`) has:
   - the user, sandbox and memory settings;
   - the secret fetch;
   - the 1M store at `/var/lib/edgewise/stores/million.rl`;
   - the current release's code and virtualenv;
   - loopback port 8830.

   **Fill in its `ExecStart`** with the race server's real command, then:
   ```bash
   ./ops.sh ssh sudo cp /usr/share/edgewise/edgewise-race.service.example /etc/systemd/system/edgewise-race.service
   ./ops.sh ssh sudo systemctl daemon-reload
   ./ops.sh ssh sudo systemctl enable --now edgewise-race
   ```
   Once it is enabled, every `./update.sh` restarts it with the new code and store.
2. **The route.** Caddy imports `/etc/caddy/routes.d/*.caddy` before its catch-all; the runner's `20-runner.caddy` is already there. Copy `/usr/share/edgewise/race.caddy.example` there, change the path to whatever the race serves, and reload:
   ```bash
   ./ops.sh ssh sudo cp /usr/share/edgewise/race.caddy.example /etc/caddy/routes.d/race.caddy
   ./ops.sh ssh 'sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy'
   ```

If the race instead joins the public service's process, none of this is used: delete the example files and ship it with `./update.sh`.

Memory: the race example is sized at 70% of RAM, while the relay, the runner and the live service already take up to 100% between them (section 6a). If the race goes live beside them, size them together first.

## 10. What was tested, and what was not

These ran on the laptop, with no cloud account involved. The live service's checks (Dec 9) ran on a Debian 13 machine, also with no cloud account.

| Check | Command | Result |
|---|---|---|
| Everything below, in one script, with stand-ins for `gcloud`, `curl`, `uname`, `node`, `npm`, `systemctl`, `date`, `who`, `poweroff` and the runner's Python | `EDGEWISE_PYTHON=<venv python> deploy/gcp/tests/run-tests.sh` | **562 checks pass** (548 without `EDGEWISE_PYTHON`, which skips the settings checks of `runner set`), on Dec 10. With `caddy` on the path, 12 more run (the real Caddy log run). There were 416 before the live service, and 502 on Dec 9 |
| shellcheck on every script, from this folder and from `/` (0.12.0 on the laptop, 0.10.0 on the Debian machine) | same (it runs when shellcheck is installed) | clean, with no check disabled to get there |
| Syntax of every script | same | `bash -n` passes on each |
| `create.sh` against a stand-in `gcloud`: a dry run calls nothing; a real run creates each resource once; a second run creates nothing; every call targets `edgewise-demo` and no other project; the firewall opens only 80, 443 and IAP-only SSH; a project linked to a different billing account is refused. The plan is the Dec 9 machine (e2-standard-2, 30 GB pd-balanced, us-central1-f), the token slot is created and readable by the VM's account only, and `RUNNER=off` creates no token slot | same | passes |
| Runner settings: bad values are refused before anything runs (on/off, port, secret name, idle minutes, versions, method, origins) | same | passes |
| `update.sh --dry-run` packages exactly the intended files: nothing from `bench/`, no store, no key-shaped file. After a release, it reports the runner live, or not live yet with where to look | same | passes |
| `provision.sh` passes the runner's settings by name and no token; the bundle it sends holds every new VM file, with no macOS `._` files | same | passes |
| `ops.sh`: every new command's dry run calls nothing. `runner once` sends the question as one quoted argument, and a question with `;` and quotes runs nothing. `claude-token` refuses without a terminal and stores nothing. `idle-stop` writes the minutes and starts or stops the timer | same | passes |
| Idle stop counts real use only. Kept on by: a browser's status, stream or run request and its preflight (even one refused with 429), from the site or an allowed origin (from either settings file, last wins); a recent run file; a login; a terminal-less SSH session. Stops through: scanner and crawler traffic, `/api/compare/health` from anywhere, `?probe=ops`, other origins, 3,000 newer scanner lines in front of an old visit, a rotated log, malformed lines (not JSON, binary, wrong shapes, nested 100,000 deep). An ISO timestamp counts. A python that fails or a missing log reader keeps it on. Also: off; a value under 5; a fresh boot; settings files holding shell, read and never run | same | passes |
| Idle stop and the Ask box. Kept on by: an Ask from each of the site's three names, its preflight, one refused with 429, `/api/fence`, `/api/fence/receipts`, a run's receipt, an origin from `LIVE_ORIGINS`, and the service's own three with no `deploy.env` at all. Stops through: an Ask, fence call or receipt from a foreign origin, `null`, an empty origin or none; `/api/live/health` even from the site; `/mcp/scoped` and `/mcp/open` from anywhere; near paths and other methods (a trailing slash, an extra segment, `..`, upper case, `POST`); the runner's routes from a live-only origin, and the Ask box from a runner-only one; `localhost`, `127.0.0.1` and `::1` pages, even when listed; an Ask 25 minutes old. Odd queries (empty, doubled, bad escapes, control signs, 80 KB) parse, and count only from the site. `deploy.env` holding shell is read and never run. `live.caddy` logs the origin, and nothing else. Provision's own lines write `LIVE_ORIGINS` into `deploy.env`, which idle stop then counts, and refuse a value with a space, `;` or `$(...)` before writing anything | same | passes |
| The go-live gate in idle stop: before, at and after the 30-minute hold and go-live; a boot after go-live; an unparseable `GO_LIVE_AT` and a missing clock library both keep it on | same | passes |
| `vm/edgewise-schedule`: sync, boot, go-live and stop-at before, at and after each instant; a boot after each; the metadata cleared, moved later or earlier, unreachable (the copy stands), or holding a bad time; timers written once, removed when cleared, persistent and in UTC; `schedule.conf` holding shell, read and never run; `status` | same | passes |
| `ops.sh schedule`: the plan in UTC, PST and CST; the cost against the cap (within it, over it, where it is reached); the metadata; the custom role with exactly start and stop; the grant to the service agent; Google's start 15 minutes early, once, in UTC; attached to the VM; old go-live schedules detached and deleted. Refused: past times, now itself, stop-at at or before go-live (given or already set), a go-live under 20 minutes away, times that are not UTC or do not exist, unknown flags. `status`, `clear` (both, one, nothing set), a stopped VM, the settings as a fallback, and every dry run calling nothing | same | passes |
| The date arithmetic (`vm/edgewise-clock.sh`) against Python's, over random instants from 1970 to 2400 | by hand | 0 differences |
| Relate installer with a test signing key: a good release installs; a second run downloads nothing; refused, with nothing installed, for a binary changed after signing, a rewritten `SHA256SUMS`, a release signed by another key, no signature, or a binary naming another version | same | passes |
| Claude Code installer, npm and native: installs exactly the pinned version; a second run does nothing; a new version switches the link and keeps the one before; refused for a package naming another version (the live one untouched, nothing left behind), a bad version string, a real folder where the link goes, or an installer pointing outside its scratch home | same | passes |
| `edgewise-runner-ctl`: `check` and `once` run as the runner, in its home. The token reaches the runner only through the environment, never a command line or a log. `once` refuses with no token, or while the service is not live yet. `set` refuses values the runner would refuse, changing nothing and restarting nothing. `set`, `unset` and `show` work | same | passes |
| The runner's unit (restart, token fetch, no API key, kill mode, OOM policy, sandbox), its route (port, flushing, a header timeout above the runner's own), every `@MARKER@` filled by `provision.sh`, `runner.env` naming only settings the runner reads, health and release wiring | same | passes |
| The live service's unit and route: every `@MARKER@` filled by `provision.sh` (`LIVE_ORIGINS` passed as `--origin` flags), the relay's sandbox lines, `StateDirectory` at 0700, `Restart=always`, the memory caps and `TasksMax`, `--trusted-proxies 1` and `--public-host`; the route's four paths and its port, installed before the runner's route and the catch-all | same | passes |
| The question never lands in a log. Both of Caddy's logs carry the same URI rule, and no `query` filter is left. The rule, with Python's `re`: 34 request targets give the URI expected (the Ask box, `#%zz`, bad escapes, `Q`, `%71`, `%51`, `q%20`, `;`, a repeated `q`, an encoded `?`, `probe=ops`); 20,000 random targets (a fixed seed) put no text an upstream reads as `q` in the logged URI, and keep the path. `caddy validate` (2.11.2 on Dec 9, 2.11.9 on Dec 10) passes on the rendered Caddyfile with both routes. Then a real Caddy, with the services down, got requests holding a marker question, ten of them sent byte for byte: the marker was in neither the access log nor Caddy's own log, each line's URI was the rule's, the rest of the URI was kept, and each path went to its own port. A bad escape in the path gets Go's `400` and no line | same, and `python3 deploy/gcp/tests/test-log-uri.py deploy/gcp/vm/Caddyfile.tmpl` alone | passes. With the old `query` filter, the real Caddy run fails 3 checks: the access log holds `"uri":"http://127.0.0.1:18480/api/brief?q=<marker>#%zz"` |
| The same real Caddy, for idle stop: an Ask with the site's `Origin` is logged with its origin and no question. Idle stop, reading that log, keeps the VM on; without the Ask's line (a health check with the site's origin, requests with none), it stops | same | passes with Caddy 2.11.9 (Dec 10). The checks run wherever `caddy` is on the path |
| `vm/provision.sh`'s live section with stand-ins, its wait on a fake clock: `LIVE=on` with no release yet (unit and route on); with a release that has the live code and says ready at once, or after 39 s (restarted, route on, it says so); with one that has the code and never says ready in the 90 s (unit and route stay on, nothing turned off, it says it is still loading, names the health timer's 300 s and `./ops.sh logs live`, and the wait ends); with a release from before the live service (unit and route off, nothing waited for, and it says why); and `LIVE=off` (route removed, unit off). The file it looks for is where `release.sh` puts the source tree. The laptop's `provision.sh` passes `LIVE`, `LIVE_PORT` and `LIVE_ORIGINS`; bad values are refused before anything runs | same | passes. With the Dec 9 section (off when not ready in 90 s), 9 of these checks fail |
| `release.sh` restarts the live service when its unit is on, waits 300 s for `"ready": true` (the health timer's `LIVE_WARM_SECONDS`; a check holds the two equal), rolls back when it does not come, and stops it on a rollback. On a fake clock with the script's own defaults: ready 121 s, 200 s or 299 s after the restart passes; never ready fails after 301 calls a second apart, and the log names the 300 s | same | passes. With the Dec 9 wait (at least 90 s, so 120 s in practice), 5 of these checks fail |
| The health check on the live service: two misses do not restart it; the third does, and the count starts again; `"ready": false` 60 s after a start is not a miss; 400 s after a start it is | same | passes |
| The health check keeps the newest 2,000 answer files. Of 2,005 a minute apart, exactly the 5 oldest go. Untouched, though older than every answer: an upper-case name, a 15-digit name, a `.bak`, a write in progress, a note, a folder named like an answer, and a link named like an answer with the file it points to. One journal line. At 2,000 it removes nothing and says nothing; answers just written are never the ones removed; an answers folder reached through a link, a missing folder and a held release lock each leave everything. The code it relies on is checked too: an answer ends its question, `why` refuses an unknown id, ids are 16 hex digits, the folder is the unit's `--state` plus `home/answers` | same | passes. Without the prune, 8 of these checks fail |
| `ops.sh`: `status` shows the live service (active, memory, ready, route); `logs live`; every `uptime` dry run calls nothing; a real `uptime set` against the stand-in `gcloud` makes the channel, the five checks (site, live, fence, relay, runner; none on `/api/brief`) and the policy once each, with the flags in section 6a, and a second run makes nothing; `uptime test` makes its check, sees the alert open and removes the check; `uptime clear` removes all of it; a bad address is refused. Every `gcloud monitoring` flag was checked against the installed `gcloud` 593.0.0's `--help` | same | passes |
| `update.sh` after a release: the live service ready, still loading, its route off, or failing, each with its own message | same | passes |
| The secret helper: a mode-600 file owned by the right user, the value never printed, empty or odd values refused | `python3 deploy/gcp/tests/test-fetch-secret.py` | 13 checks pass |
| **The release logic and the service itself.** It runs the exact `ExecStart` line of the unit, with the same environment and arguments, against the real world v2 store, with the code tree and the store folder read-only. Cases: first release, code-only release, a bad release (rolled back by itself, and not left as "previous"), a corrupt store (rolled back, code untouched), manual rollback, a wrong checksum | `EDGEWISE_PYTHON=... EDGEWISE_TEST_STORE=... deploy/gcp/tests/test-release.sh` | 53 checks pass without the live service, 69 with it (Dec 10) |
| **The live service from its own unit**, in the same test, run with the live service's branch merged in a scratch copy: the exact `ExecStart` line of `edgewise-live.service.tmpl`, a copy of the world v2 store, the code tree read-only. A release restarts it and waits for ready; its state folder is 0700. "which tickets is QRY-49 blocked by?" gives QRY-112 and TLY-7 on the scoped side with no Leadership item, and LDR-13 on the open side. A wrong Host gets `421`, a 70 KB MCP POST `413`, a POST to the retired `/mcp/open` `410` naming `https://<DOMAIN>/mcp/scoped`, and of 21 quick questions from one address the last two get `429` (the done-when question before them was the first of the minute's 20). After all that, its output and its state folder hold the question's text 0 times. It measured 726 to 749 MB resident | same | 69 checks pass in all. Without the live service's code, the live part prints `skip` and why |
| **The compare runner from its own unit**, in the same test: the exact `ExecStart` line of `edgewise-runner.service.tmpl` with the `runner.env` that `vm/provision.sh` writes, from the released tree alone, read-only. A release restarts it and waits for its health. With no token it answers not live, `status` gives the page the reason with the site's CORS header, a question gets `503 not_live`, and another site's page gets `403`. With a stand-in token, `claude` and `relate`, it makes its two read-only store copies, the crew region holds 0 private items, it goes live, `check` passes every line, and the token is in no log | same | in the 53 |

Each new runner check was also seen to fail when the thing it guards was broken on purpose. There were six deliberate breakages, each caught:

- idle stop ignoring SSH sessions;
- Relate's signature check skipped;
- Relate's sha256 check skipped;
- the token put on the command line;
- the question sent unquoted;
- Claude Code's version pin skipped.

Each new live service check was seen to fail the same way. There were eleven breakages, each in a fresh copy, each caught by at least one check:

- `provision.sh` not filling `@LIVE_PORT@` (3 checks failed);
- `ProtectSystem=strict` taken out of the live unit (1);
- the access log keeping `q` (3, including the real Caddy run);
- Caddy's own log keeping `q` (2, including the real Caddy run);
- a warming live service counted as a miss (2);
- `/mcp/*` taken out of the live route (1);
- `LIVE=off` leaving the route in place (1);
- a release not restarting the live service (2);
- the health check waiting for four misses instead of three (4);
- `uptime set` making the checks again on a second run (2);
- `logs live` taken out of `ops.sh` (1).

Each new idle stop check for the Ask box was seen to fail the same way. There were ten breakages, each caught:

- idle stop as it was before (14 checks failed);
- the `localhost` filter taken out (1);
- `log_append` taken out of `vm/live.caddy` (1);
- provision not writing `LIVE_ORIGINS` into `deploy.env` (3);
- provision's whole-value check on `LIVE_ORIGINS` taken out (1);
- `/mcp/*` and `/api/live/health` counted (3);
- a receipt path matched as a prefix (1);
- the runner's origins counted on the Ask box (1);
- `POST` counted on the Ask box (1);
- `deploy.env` sourced instead of read (1).

The release test also hit:

- `/health`;
- a link's view;
- a wrong Host (`421`);
- a `GET` on an MCP link (`405`);
- a real `find` over `/mcp/scoped`, with the embedding model loaded offline. The service measured 567 to 599 MB resident after it, over three runs;
- the runner, live and idle, at 148 MB resident (a run adds the two Claude Code sessions and Relate's server). That was before the brief moved into the runner: it now also loads the embedding model at start and once per run, so its idle figure is higher: 470 MB resident on Dec 9, with the embedding model loaded.

**Not run, and why:**

- **Google Cloud.** Nothing was run against it: no project, VM, budget, secret or firewall exists. Flags were checked against the installed `gcloud` 558.0.0's `--help` (the uptime alert's against 593.0.0's); the first real run is the real test. `create.sh` stops at the first error and can be re-run.
- **Caddy on the VM.** `caddy validate` and a real Caddy ran on the Debian machine (2.11.2), not on the laptop. `vm/provision.sh` runs `caddy validate` on the VM too and stops if it fails; `log_append` in `vm/runner.caddy` and `vm/live.caddy` and the `query` log filter need Caddy 2.8 or later. The origin on the live service's lines has not been seen in a real Caddy log yet: the real Caddy run above has the checks for it, but Caddy was not installed when they were added.
- **The uptime alert at Google.** The commands ran against the stand-in `gcloud` only. The real test is `./ops.sh uptime test` once the alert is set.
- **systemd and Google's instance schedule.** The timers were checked as files, and their firing was played by calling each action at, before and after its instant, and at a boot after it. The real test is the first `./ops.sh schedule set` and `./ops.sh schedule status`.
- **Debian 13 packages.** The image family and its `python3.13`, `nodejs` and `npm` packages were not confirmed from here. `create.sh` checks the family before creating the VM, and `provision.sh` stops with a clear message if `python3.13` is missing.
- **VM-side steps that need Linux and root** were read through but not executed: apt, systemd, Caddy, swap, `setpriv`, and the sandbox options with Claude Code under them. If an option blocks a service, `./ops.sh logs` (or `logs runner`) shows it. Removing that one option is a one-line edit in the unit template, followed by `./provision.sh`.
- **Real downloads.**
  - Whether the npm registry has `@anthropic-ai/claude-code@2.1.340`: if not, `CLAUDE_CODE_METHOD=native`.
  - Relate's real v1.6.0 release: its signing key is the one Relate's installer and the bench's `scripts/vm_setup.sh` use.
- **A live Claude Code run on Linux with the token.** That is `./ops.sh runner once` on the VM day. The runner's own tests play the dev-set recordings through a stand-in `claude`.
- **Memory of a live run.** It is estimated at about 1.5 GB for both sides. `./ops.sh status` during the first live run shows the real figure.
- **The live service's memory on the VM.** It measured 726 to 749 MB resident on the Debian machine after the checks above. `./ops.sh status` shows it on the VM.

## 11. If something goes wrong

| Symptom | Look at | Likely cause |
|---|---|---|
| `create.sh` says the project id is taken | the message | project ids are global; set `PROJECT_ID=edgewise-demo-<suffix>` |
| `create.sh` cannot link billing | the error | the account running it is not a billing user on that account |
| `provision.sh` warns the name does not resolve | `dig +short A edgewise-api.manideep.info` | the DNS record is missing or still propagating |
| `provision.sh` stops at Claude Code: npm could not install it | the message | the npm package for that version is missing; `CLAUDE_CODE_METHOD=native ./provision.sh` |
| `provision.sh` stops at Relate: the signature or the sha256 does not match | the message | the download was not Relate's release; nothing was installed. Do not work around it |
| browser shows a certificate error | `./ops.sh logs caddy` | the record was not live when Caddy started; `./ops.sh ssh sudo systemctl restart caddy` once it is |
| `update.sh` says the release failed its checks | the lines above it, and `./ops.sh logs release` | it rolled back by itself. `./ops.sh logs` and `./ops.sh logs runner` show why a service would not start (a store that does not open, a scope that fails the fence check) |
| the site is down | `./ops.sh status`, `./ops.sh logs health` | the timer restarts it after three misses; `./ops.sh ssh sudo systemctl restart edgewise` is the manual version |
| Compare keeps playing the example run | `./ops.sh runner check` | each "NO" line says what is missing: no token (`./ops.sh claude-token`), store copies not made yet (wait a minute), or the binaries |
| the token is there, but runs end "not signed in" | `./ops.sh runner once "a question"` shows each side's failure | the token expired or was revoked; make a new one with `claude setup-token`, then `./ops.sh claude-token` |
| "resting until the usage window resets" | `./ops.sh runner check` | a Claude usage window is 85% full; it reopens when the window resets |
| the VM is stopped and nobody stopped it | `./ops.sh logs idle`, `./ops.sh logs schedule` | idle stop is on (`./ops.sh start`, then `./ops.sh idle-stop off` if it should stay on), or the stop-at came |
| the VM powers off again right after every start | `./ops.sh schedule status` | the stop-at has passed. `./ops.sh schedule clear --stop-at` or `schedule set --stop-at <later>`, then `./ops.sh start` |
| the VM was stopped at go-live and did not start | `./ops.sh schedule status` (Google's schedule and the grant) | the service agent lacks the role, or another schedule is attached. `./ops.sh start` by hand; from then on the go-live timer keeps it on |
| 421 on every request | the service's `--public-host` | the name in the URL is not `edgewise-api.manideep.info`; a different name needs `DOMAIN=... ./provision.sh` |
| 429 | | the per-address rate limit (wait a minute; section 6a for the live service), or a visitor's 5 live questions for the day |
| the Ask box shows the recorded runs, and `/api/live/health` says `"ready": false` | `./ops.sh status`, `./ops.sh logs live` | it is still loading the store and the model (a minute or two after a start). After 5 minutes the health timer counts it as a miss, and restarts it after three |
| `/api/brief` or `/mcp/*` gets `404` from the relay | `./ops.sh status` (the live route line) | the route is off: `LIVE=off`, or provision found no live service code and turned it off. `./update.sh`, then `./provision.sh` |
| `/api/brief` gets `502` | `./ops.sh logs live`, `./ops.sh logs caddy` | the live service is down or restarting; systemd starts it again, and the health timer does after three misses |
| an `edgewise uptime` email | `./ops.sh status`, then the logs it points to | a check failed from 2 regions or more. If the VM was stopped on purpose (idle stop, `ops.sh stop`, stop-at), that is the cause |
| an `edgewise uptime` email while the site and every health check answer | `./ops.sh logs live`: a line `the fence was crossed: receipt N` | a scoped answer reached an item outside its region (`/api/fence` says `reached` above 0). Read receipt N at `/api/fence/receipts?after=N-1&limit=1`, fix the cause and publish what happened; never hide or reset the count |
| `uptime set` says the beta commands are missing | the message | `gcloud components install beta` |

## 12. Files

| File | Purpose |
|---|---|
| `create.sh` | project, billing link, APIs, budget, service account, secret slots, network, firewall, IP, VM (idempotent) |
| `provision.sh` | sets the VM up (runs `vm/provision.sh` over SSH) |
| `update.sh` | ships code and stores, swaps, checks, rolls back |
| `ops.sh` | status, logs, ssh, secret, claude-token, runner, idle-stop, schedule, uptime, stop, start, resize, teardown, cost |
| `lib.sh`, `config.env.example` | settings and helpers; `local.env` (git-ignored) overrides |
| `demo-links.toml` | the relay's one view over world v2: the scoped link, the crew region (no hosted open link, section 1) |
| `vm/` | what runs on the VM: units, Caddyfile, release script, health check, secret helper, the race slot examples |
| `vm/edgewise-runner.service.tmpl`, `vm/runner.caddy` | the compare runner's unit and its route at `/api/compare/*` |
| `vm/edgewise-live.service.tmpl`, `vm/live.caddy` | the live service's unit and its route at `/api/brief*`, `/api/fence*`, `/api/live/*` and `/mcp/*` |
| `vm/install-claude-code.sh`, `vm/install-relate.sh`, `vm/relate-allowed-signers` | the pinned, checked installers, and Relate's release key |
| `vm/edgewise-runner-ctl` | the runner from a shell on the VM: check, one run, settings |
| `vm/edgewise-idle-stop` (+ `.service`, `.timer`) | idle stop, counting real use only; off unless asked for, never from go-live |
| `vm/edgewise-schedule`, `vm/edgewise-go-live.service`, `vm/edgewise-stop-at.service`, `vm/edgewise-schedule-boot.service` | the schedule's VM side: go-live and stop-at |
| `vm/edgewise-clock.sh` | UTC date arithmetic in plain bash, for the laptop and the VM alike |
| `tests/` | the checks in section 10 |
