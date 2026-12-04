# Edgewise on Google Cloud

The runbook for putting the public Edgewise demo at **https://edgewise.manideep.info**: one small VM in Iowa, Caddy in front for HTTPS, the same service `edgewise relay serve --demo` that the repository already tests, and a clean slot for the race server.

Nothing here has been run against Google Cloud. Every script has a `--dry-run`, and the parts that need no account were tested on this laptop (section 9).

Steps only Mani can do are marked **MANI**. Everything else is a command you can paste.

## 1. What gets deployed

```mermaid
flowchart LR
  B["Browser or Claude Code"] -->|"HTTPS 443, HTTP 80"| C["Caddy on the VM<br/>certificate by itself"]
  C -->|"127.0.0.1:8820"| S["edgewise.service<br/>relay serve --demo"]
  C -.->|"127.0.0.1:8830 (later)"| R["edgewise-race.service<br/>the race slot, off"]
  S --> D[("demo store<br/>world v2, read-only")]
  R --> M[("million store")]
  R -->|"API key at start"| SM["Secret Manager"]
  H["health timer, every minute"] -.-> S
  U["update.sh from the laptop"] -->|"SSH through IAP"| X["release script on the VM<br/>swap, check, roll back"]
```

What the public service is, taken from the code and not guessed: `edgewise relay serve --demo` (`src/edgewise/relay/service.py`). It serves, on one port:

| Path | What |
|---|---|
| `/health` | a plain `200 {"ok":true}`, answered for any Host; this is the health check |
| `/` | redirects to `/v/open/` |
| `/v/open/`, `/v/scoped/` | the status UI, one view per link, read-only, showing only what that link's grant covers |
| `/mcp/open`, `/mcp/scoped` | the MCP links (POST only; a GET is `405`, so no stream is ever held open) |
| anything else | `404` |

The links are the two that `edgewise host` documents on world v2 (`deploy/gcp/demo-links.toml`): `open` is the wider slice (scope `claude`), `scoped` is the code slice (scope `claude-code`). Neither enters the private Leadership project, and the service refuses to start if a link would show a node the store fences off (`hosted.check_public`), so a wrong scope stops the deploy instead of leaking.

The relay serves the **demo store only** (world v2, about 3,949 nodes, 119 MB). The 1M store is not opened by this service: the UI loads a store whole into memory, which the million plan says it cannot do at 1M. The 1M store is uploaded to its own slot (`million`) for the race server.

The service answers only to `edgewise.manideep.info` and the loopback names (any other `Host` gets `421`), rate-limits per client address using the address Caddy appends (`--trusted-proxies 1`), caps request bodies, writes nothing to disk, and logs a fixed allow-list of fields with no paths, bodies or addresses.

## 2. The decisions this follows

| Decision (Mani, Dec 3) | Where it is |
|---|---|
| new project `edgewise-demo` | `PROJECT_ID` in `lib.sh` (project ids are global; if taken, `PROJECT_ID=edgewise-demo-xyz ./create.sh`) |
| region us-central1 (Iowa) | `REGION`, zone `us-central1-a` |
| budget cap $30 a month | a Cloud Billing budget with alerts at 50%, 80%, 100% and forecast 100% (it warns; it does not stop spending, see section 3) |
| address edgewise.manideep.info | `DOMAIN`; the DNS record is yours (step 4) |
| Mani picks the billing account | `create.sh` lists the open accounts and asks; it never chooses for you |
| one small machine, 2 to 4 GB, fast SSD | `e2-small` (2 GB) by default, `e2-medium` (4 GB) one command away; 20 GB `pd-ssd` boot disk |
| 1M store built on the laptop, uploaded | `./update.sh --stores-only --store million=<path>` |

Other choices the brief left open:

- **Debian 13 image**, because it ships Python 3.13 in its own package sources (no third-party Python builds).
- **No Docker.** systemd units, a virtualenv, Caddy from its own apt repository.
- **SSH only through Google's IAP tunnel** (firewall allows port 22 only from `35.235.240.0/20`), with OS Login. Port 22 is never open to the world unless you set `SSH_MODE=open`.
- **Secrets in Secret Manager**, read by the VM with its own identity at the moment the race server starts (section 7).

## 3. Cost

List prices, us-central1 (Iowa), 730 hours a month. Sources were read from Google's pages on Dec 3, 2026; check them again before you rely on the numbers.

| Item | e2-small, 2 GB (default) | e2-medium, 4 GB | How it is worked out |
|---|---:|---:|---|
| VM, on demand | **$12.23** | **$24.46** | $0.016752855/h and $0.03350571/h x 730 |
| Static IP, attached | $3.65 | $3.65 | $0.005/h x 730. An address attached to a stopped VM still counts as in use |
| 20 GB SSD persistent disk | $3.40 | $3.40 | $0.000232877 per GiB-hour x 730 x 20 (that is $0.17 per GiB-month) |
| Internet egress, 10 GiB a month | $1.08 | $1.08 | first 1 GiB free, then $0.12 per GiB to North America and Europe |
| Secret Manager, one secret, one version | about $0 | about $0 | not re-read on Dec 3; at most cents. Free allowances apply |
| Budgets, IAP tunnel, OS Login, firewall, VPC | $0 | $0 | no charge |
| **Monthly total, VM on all month** | **$20.36** | **$32.59** | |
| Same with 50 GiB of egress | $25.16 | $37.39 | $0.12 x 49 GiB = $5.88 |
| VM running 21 days (the judging window), then deleted | about $14.4 | about $22.8 | hourly rates x 504 h, plus 10 GiB |
| VM stopped (`./ops.sh stop`) | $7.05 | $7.05 | disk $3.40 plus the IP $3.65 keep billing |

**Read this before choosing the machine.**

- **e2-small keeps the month under $30 in every row**, even with 50 GiB of egress. It holds the public service comfortably: the service measured **567 MB** resident after a real `find` (embedding model loaded), against a 2 GB machine with a 1 GB swap file.
- **e2-medium does not fit under $30 if it runs all month**: $24.46 + $3.65 + $3.40 is $31.51 before any egress. It stays under $30 for about 27 days of a month (670 hours). For a three-week judging window it is about $22.8, which is under the cap in real money, because the spend stops when the VM is deleted.
- **Whether the race needs 4 GB is not known yet.** The million plan puts the 1M store open at about 3 GB with no vectors. That is more than 2 GB, and tight on 4 GB next to the public service (about 0.6 GB) and the OS. If lane X's measurements say 4 GB, run `./ops.sh resize e2-medium` before the race goes live, and `./ops.sh teardown` when judging ends. Nothing else changes.
- **The budget only warns.** A budget cannot stop the spend by itself. The two things that do are `./ops.sh stop` (compute stops, $7.05 a month remains) and `./ops.sh teardown` (all of it stops).

Sources: [VM instance pricing, general-purpose families](https://cloud.google.com/products/compute/pricing/general-purpose) (e2-small, e2-medium); [Disk and image pricing](https://cloud.google.com/compute/disks-image-pricing) (SSD persistent disk); [Network pricing](https://cloud.google.com/vpc/network-pricing) (IP addresses, internet egress).

## 4. The runbook

Run everything from `deploy/gcp/` in the repository, on the laptop. You need the Google Cloud CLI (`gcloud --version` works here: 558.0.0), `git` and `curl`.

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

This opens a browser. It is yours alone: nobody else can sign in as you. The laptop's existing gcloud default project (`gen-lang-client-...`) is left alone: every script here sets the project explicitly and never changes your default.

### Step 2. MANI: create the cloud side

```bash
./create.sh
```

It shows the plan and asks once. Then, in order:

1. creates the project `edgewise-demo` (if the id is taken it tells you how to pick another);
2. **MANI: lists your open billing accounts and asks which one pays.** It never picks one for you, even if you have only one. To skip the question next time: `BILLING_ACCOUNT=<id> ./create.sh`;
3. enables the APIs (compute, secret manager, IAP, OS Login, budgets);
4. creates the **$30 monthly budget** with email alerts at 50%, 80%, 100% and forecast 100%, counting what the project costs before credits;
5. creates the VM's service account (it holds no project role), the empty secret `edgewise-api-key`, and lets that account read that one secret;
6. gives your login the roles to SSH in (OS Login admin, IAP tunnel user, instance admin);
7. creates a private network and **a firewall that allows only tcp 80 and 443 from anywhere, and tcp 22 only from Google's IAP range**;
8. reserves the static IP;
9. creates the VM: `e2-small`, Debian 13, 20 GB `pd-ssd`, shielded VM, OS Login, deletion protection on.

It is safe to run again: every step checks first and skips what exists. It ends by printing the IP address. **Copy it.**

### Step 3. MANI: add the DNS record

Where `manideep.info` is managed, add exactly this:

| Field | Value |
|---|---|
| Type | `A` |
| Name / Host | `edgewise` (the full name becomes `edgewise.manideep.info`) |
| Value / Points to | the IP address `create.sh` printed (also: `gcloud compute addresses describe edgewise-ip --region us-central1 --project edgewise-demo --format='value(address)'`) |
| TTL | `300` |

If your DNS provider asks for the whole name, type `edgewise.manideep.info`. Do not add an `AAAA` record. If the domain sits behind Cloudflare, set the record to **DNS only** (grey cloud) until the certificate has been issued.

Check it from the laptop; wait until it prints the IP:

```bash
dig +short A edgewise.manideep.info
```

### Step 4. Install the machine

```bash
./provision.sh
```

Over the IAP tunnel it installs Python 3.13, a dedicated `edgewise` user, a 1 GB swap file, Caddy (from Caddy's own apt repository), the `edgewise` systemd service (restart on failure, `MemoryHigh` and `MemoryMax` at about 85% and 55% of RAM, a sandbox), a health timer, log limits and automatic security updates. It installs **no application code and starts nothing yet**. Caddy asks Let's Encrypt for the certificate as soon as it starts, which works only once step 3's record resolves; the script warns if it does not. It can be run again whenever `vm/` changes.

### Step 5. Put the code and the demo store on it

```bash
./update.sh --store demo=$HOME/Downloads/Edgewise/data/demo-v2.rl
```

It packages the **committed** tree (`git archive`: `src`, `scopes`, the schemas, `deploy/gcp/demo-links.toml`; nothing from `bench/`, no stores), uploads it and the store with checksums, builds the virtualenv from `pyproject.toml`'s pinned dependencies, caches the embedding model once, switches the `current` link, restarts the service, and **checks three things on the VM**: `/health`, each link's own view, and a real MCP `initialize` on `/mcp/scoped`. If any check fails it puts every link back exactly where it was and restarts the old release. Then it checks `https://edgewise.manideep.info` from the laptop.

### Step 6. Look at it

```bash
curl -s https://edgewise.manideep.info/health          # {"ok":true}
open https://edgewise.manideep.info/                   # the UI, open link
claude mcp add --transport http edgewise-scoped https://edgewise.manideep.info/mcp/scoped
claude mcp add --transport http edgewise-open   https://edgewise.manideep.info/mcp/open
./ops.sh status
```

### Step 7. Later: the 1M store and the race

```bash
./update.sh --stores-only --store million=<path to the 1M store>   # uploaded, checksummed, atomically linked
./ops.sh secret                                                     # MANI: paste the API key at a hidden prompt
```

Then enable the race slot (section 8). `./ops.sh resize e2-medium` first, if its measurements need 4 GB.

### Step 8. MANI: after judging

```bash
./ops.sh teardown          # deletes the VM, the disk and the IP; the project, budget and secret stay
./ops.sh teardown --project   # or delete the whole project (Google keeps it 30 days)
```

Then remove the DNS record for `edgewise.manideep.info`.

## 5. Day to day

| I want to | Command |
|---|---|
| ship new code (HEAD) | `./update.sh` |
| ship a different commit | `./update.sh --ref <branch, tag or hash>` |
| ship a new demo store | `./update.sh --stores-only --store demo=<path>` |
| undo the last release | `./update.sh --rollback` (again to go forward) |
| undo a store too | `./update.sh --rollback --rollback-store demo` |
| see how it is doing | `./ops.sh status` |
| read logs | `./ops.sh logs` (or `caddy`, `health`, `release`; add `-f` to follow) |
| get a shell | `./ops.sh ssh` |
| pause the compute bill | `./ops.sh stop` / `./ops.sh start` |
| see what it costs | `./ops.sh cost` (prints the console link) |

`--dry-run` works on every script.

What an update does on the VM (`vm/release.sh`): verify the checksums, extract into `/opt/edgewise/releases/<id>`, reuse the virtualenv if the pinned dependencies did not change, check the code imports with them, switch `/opt/edgewise/current` with one rename (so no request sees half a release), restart, run the three checks, and on a failure restore every link and delete what it made. A failed release never becomes "previous". It keeps the last three releases and the last two files of each store.

## 6. What protects it

- **Network**: only tcp 80/443 in from anywhere; SSH only from Google's IAP range; no other ingress rule. The service listens on loopback only; Caddy is the one door.
- **HTTPS**: Caddy gets and renews the certificate itself, redirects HTTP to HTTPS, and sends HSTS.
- **The process**: its own user, read-only filesystem except its run folder, no home, private `/tmp`, no new privileges, no capabilities, IP sockets only, memory capped (the service is slowed at `MemoryHigh`, killed and restarted at `MemoryMax`), at most 256 tasks.
- **Restarts**: systemd restarts it on any exit; a timer checks `/health` every minute and restarts it after three misses; it keeps out of the way while a release is installing.
- **Logs**: the service logs only a fixed allow-list of fields (no URL paths, bodies, addresses or secrets); Caddy's access log drops client addresses and request headers, and rolls at 20 MiB, five files, seven days; the journal is capped at 300 MB and 14 days.
- **The VM's identity**: a dedicated service account with no project role. Its one permission is reading the one secret.
- **Updates**: Debian security updates install themselves.

What it does not do: the public links are public on purpose (the world behind them is invented). A request flood beyond the per-address limit is not stopped at the network edge; at this size that is accepted.

## 7. Secrets

The race server's API key never touches the repository, this laptop's disk, a command line, a log or this runbook.

- `./create.sh` makes the **empty** secret `edgewise-api-key` in Secret Manager, in `us-central1`.
- `./ops.sh secret` reads the key from a **hidden prompt** and pipes it straight into `gcloud secrets versions add --data-file=-`. It is not echoed, not written to a file, not put in an argument.
- On the VM, the race unit's first line (`ExecStartPre=+/usr/local/sbin/edgewise-fetch-secret ...`) runs as root, reads the secret with the VM's own identity and writes `/run/edgewise-race/secrets.env` (mode 0600, owned by the service user, on a memory-backed folder that disappears at reboot). The unit loads it with `EnvironmentFile`. The helper refuses an empty value or one an env file cannot carry, and prints only the file's name.
- To rotate: `./ops.sh secret` again, then `./ops.sh ssh sudo systemctl restart edgewise-race`.
- If a key is ever pasted somewhere it should not be, revoke it in the Anthropic console first, then add the new one.

## 8. The race slot

The public service is `relay serve --demo`, which serves only its own routes and `404`s the rest, so the race server (lane X, `src/edgewise/race/`) sits **beside** it as a second process, and Caddy sends its paths to it. Both halves are ready and off:

1. **The process.** `/usr/share/edgewise/edgewise-race.service.example` (also `vm/edgewise-race.service.example`) has the user, sandbox, memory settings, the secret fetch, the 1M store at `/var/lib/edgewise/stores/million.rl`, the current release's code and virtualenv, and loopback port 8830. **Fill in its `ExecStart`** with the race server's real command, then:
   ```bash
   ./ops.sh ssh sudo cp /usr/share/edgewise/edgewise-race.service.example /etc/systemd/system/edgewise-race.service
   ./ops.sh ssh sudo systemctl daemon-reload
   ./ops.sh ssh sudo systemctl enable --now edgewise-race
   ```
   Once it is enabled, every `./update.sh` restarts it with the new code and store.
2. **The route.** Caddy imports `/etc/caddy/routes.d/*.caddy` before its catch-all. Copy `/usr/share/edgewise/race.caddy.example` there, change the path to whatever the race serves, and reload:
   ```bash
   ./ops.sh ssh sudo cp /usr/share/edgewise/race.caddy.example /etc/caddy/routes.d/race.caddy
   ./ops.sh ssh 'sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy'
   ```

If the race instead joins the public service's process, none of this is used: delete the example files and ship it with `./update.sh`.

## 9. What was tested, and what was not

On the laptop, no cloud account involved:

| Check | Command | Result |
|---|---|---|
| Syntax of every script | `deploy/gcp/tests/run-tests.sh` | passes (`bash -n`) |
| `create.sh` against a stand-in `gcloud`: a dry run calls nothing; a real run creates each resource once; a second run creates nothing; every call targets `edgewise-demo` and no other project; the firewall opens only 80, 443 and IAP-only SSH; a project linked to a different billing account is refused | same | 66 checks pass |
| `update.sh --dry-run` packages exactly the intended files: nothing from `bench/`, no store, no key-shaped file | same | passes |
| The secret helper: a mode-600 file owned by the right user, the value never printed, empty or odd values refused | `python3 deploy/gcp/tests/test-fetch-secret.py` | 13 checks pass |
| **The release logic and the service itself**: the exact `ExecStart` line of the unit, run with the same environment and arguments, against the real world v2 store, with the code tree and the store folder read-only; first release, code-only release, a bad release (rolled back by itself, and not left as "previous"), a corrupt store (rolled back, code untouched), manual rollback, a wrong checksum | `EDGEWISE_PYTHON=... EDGEWISE_TEST_STORE=... deploy/gcp/tests/test-release.sh` | 33 checks pass |

That last test also hit `/health`, a link's view, a wrong Host (`421`), a `GET` on an MCP link (`405`), and a real `find` over `/mcp/scoped` with the embedding model loaded offline. The service measured 567 MB resident after it.

**Not run, and why:**

- Nothing was run against Google Cloud: no project, VM, budget, secret or firewall exists. Flags were checked against the installed `gcloud` 558.0.0's `--help`; the first real run is the real test. `create.sh` stops at the first error and can be re-run.
- `shellcheck` and `caddy validate` were not run on the laptop (neither is installed, and downloading and running binaries was not allowed). `vm/provision.sh` runs `caddy validate` on the Caddyfile on the VM and stops if it fails; run `shellcheck -x deploy/gcp/*.sh deploy/gcp/vm/*.sh` after `brew install shellcheck`; `run-tests.sh` runs it when it is installed.
- The Debian 13 image family and its Python 3.13 package were not confirmed from here; `create.sh` checks the family before creating the VM, and `provision.sh` stops with a clear message if `python3.13` is missing.
- The VM-side steps that need Linux and root (apt, systemd, Caddy, swap, the sandbox options) were read through but not executed. The sandbox options are standard; if one blocks the service, `./ops.sh logs` shows it and removing the one option is a one-line edit in `vm/edgewise.service.tmpl` followed by `./provision.sh`.

## 10. If something goes wrong

| Symptom | Look at | Likely cause |
|---|---|---|
| `create.sh` says the project id is taken | the message | project ids are global; set `PROJECT_ID=edgewise-demo-<suffix>` |
| `create.sh` cannot link billing | the error | the account running it is not a billing user on that account |
| `provision.sh` warns the name does not resolve | `dig +short A edgewise.manideep.info` | the DNS record is missing or still propagating |
| browser shows a certificate error | `./ops.sh logs caddy` | the record was not live when Caddy started; `./ops.sh ssh sudo systemctl restart caddy` once it is |
| `update.sh` says the release failed its checks | the lines above it, and `./ops.sh logs release` | it rolled back by itself; `./ops.sh logs` shows why the service would not start (a store that does not open, a scope that fails the fence check) |
| the site is down | `./ops.sh status`, `./ops.sh logs health` | the timer restarts it after three misses; `./ops.sh ssh sudo systemctl restart edgewise` is the manual version |
| 421 on every request | the service's `--public-host` | the name in the URL is not `edgewise.manideep.info`; a different name needs `DOMAIN=... ./provision.sh` |
| 429 | | the per-address rate limit; wait a minute |

## 11. Files

| File | Purpose |
|---|---|
| `create.sh` | project, billing link, APIs, budget, service account, secret slot, network, firewall, IP, VM (idempotent) |
| `provision.sh` | sets the VM up once (runs `vm/provision.sh` over SSH) |
| `update.sh` | ships code and stores, swaps, checks, rolls back |
| `ops.sh` | status, logs, ssh, secret, stop, start, resize, teardown, cost |
| `lib.sh`, `config.env.example` | settings and helpers; `local.env` (git-ignored) overrides |
| `demo-links.toml` | the two public links over world v2 |
| `vm/` | what runs on the VM: units, Caddyfile, release script, health check, secret helper, the race slot examples |
| `tests/` | the checks in section 9 |
