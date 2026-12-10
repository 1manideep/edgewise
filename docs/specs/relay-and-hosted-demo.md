# Relay and hosted demo

Status: spec of Dec 2 2026, kept for its design. The relay, the home base and the demo links are built and tested (section 10). The Cloud Run deploy this spec planned (sections 7 and 11) was not built: there is no `deploy/cloudrun.sh` and no Dockerfile. The hosted demo runs instead on one VM with Caddy in front, and `deploy/gcp/README.md` is its runbook. There, `edgewise relay serve --demo` serves the health check and the link's view at `/v/scoped/`, with `deploy/gcp/demo-links.toml` (the one link `scoped`, on world v2). The public MCP link `/mcp/scoped` is served by the live service, not by the relay. There is no hosted open link: a public link may not reach Leadership, so it could only be a smaller slice. Any deploy needs Mani's OK first (DESIGN section 18).

The relay pattern comes from Sieve, Manideep's earlier hackathon project: the person's own computer is the "home base", it connects out to a small cloud service, and that service forwards MCP requests and keeps nothing. Edgewise takes the design idea only. Every line of the relay here is new code written for Edgewise; no Sieve code is used.

## 1. What it is

One service, two modes. The plan was one Cloud Run service and one container image; the status line says what runs instead.

- **Demo mode.** The demo world ships with the service: the plan baked the invented world (`data/demo.rl`) into the image, and the VM serves world v2. Each demo agent gets one public MCP link, `https://<service>/mcp/<agent>`, that walks the world under that agent's grant. Judges paste one URL into Claude or Gemini and are walking the graph. No install, no key on our side (the service calls no model), read-only, rate-limited.
- **Home mode.** A person's own data stays on their own computer. `edgewise relay connect` (the home base) holds the `.rl` file, opens one outbound WebSocket to the relay, and answers MCP requests that arrive through it. Each request is walked on the home base under the grant its link opens. Only the walk's answer goes back. The relay keeps no copy and logs no bodies.

```mermaid
flowchart LR
  subgraph Clients["Any MCP client"]
    CC[Claude Code]
    CD[Claude Desktop / claude.ai]
    GC[Gemini CLI]
    CU[Cursor / VS Code]
  end

  subgraph Run["Cloud Run, as planned: one service, max one instance"]
    GATE["Front gate<br/>method, size, rate limits<br/>no body logging"]
    DEMO["Demo links<br/>/mcp/&lt;agent&gt;"]
    RS["Relay<br/>/r/&lt;home&gt;/&lt;link&gt;"]
    HUB["Home hub<br/>/home/connect (WebSocket)<br/>in memory only"]
    STORE[("data/demo.rl<br/>invented, read-only,<br/>baked into the image")]
  end

  subgraph Home["The person's computer (home base)"]
    HB["edgewise relay connect<br/>no open port"]
    MCP["Edgewise MCP app<br/>link gate, Ratchet, scope"]
    RL[("their .rl file")]
  end

  CC & CD & GC & CU -- "HTTPS POST, JSON-RPC" --> GATE
  GATE --> DEMO --> STORE
  GATE --> RS --> HUB
  HB -- "outbound WebSocket,<br/>signed hello" --> HUB
  HUB -- "request frame" --> HB
  HB --> MCP --> RL
  MCP -- "only what the grant allows" --> HB
  HB -- "response frame" --> HUB
```

## 2. Decisions

| # | Decision | Why |
|---|---|---|
| R1 | One service serves both modes. `edgewise relay serve --demo <manifest>` turns on the demo links; the relay routes are always on. | One deploy, one URL, one set of limits to reason about. |
| R2 | **Max one instance.** | A walker session (opened by the first `find` of a question) lives in the memory of the process that opened it, and a home base's WebSocket lives on one instance. With more instances a later call could land where its session is unknown, and a request could land on an instance that does not hold the home base. Sieve solved the second with a shared mailbox (Firestore); Edgewise does not need the scale, so one instance with a high concurrency is the honest, simple choice. Section 8 says what changes past one instance. |
| R3 | The home base is a new command, `edgewise relay connect`, not `edgewise host`. | `edgewise host` publishes fixed, guessable link names (`/mcp/open`, `/mcp/scoped`) because it is a public demo on one machine. Relaying it would put those names on the internet in front of someone's own data. The home base serves only random link secrets. |
| R4 | The home base opens no port. It drives the same `mcp_server.http_app` in process, so the link gate, Ratchet and the scope compiler run exactly as for `edgewise serve --http`. | Nothing on the person's machine listens for the internet, and the relay adds no second implementation of the tools to keep in step with the engine. |
| R5 | A home base is identified by an Ed25519 key that never leaves its machine. The home id is the first 26 characters of the lowercase base32 of `sha256("edgewise-relay-home/v1\n" + public key)` (130 bits). It proves itself by signing the relay's fresh challenge together with the relay's host name. | The relay keeps no account table and still cannot be fooled: only the key holder can serve a home id. Binding the signature to the host name stops a malicious relay from passing another relay's challenge through and logging in there as the home base. |
| R6 | A link is `https://<relay>/r/<home id>/<link secret>`. The secret is 43 random URL-safe characters (256 bits), shown once by `edgewise relay link add`. The home keeps only its sha256, in `links.json` and in `<home>/relay/links.json`, which marks the links that may be used through a relay. A local link made with `edgewise link add` never reaches the relay. The relay learns the hashes of the links in both files when the home base says hello, and holds them in memory while the socket is up. | Junk and stale links stop at the relay and never reach the person's machine; the relay still stores nothing. |
| R7 | The relay forwards the link secret itself to the home base, which checks it again with its own `links.json` on every request. | The relay sees the secret in the URL anyway (it terminates TLS), so hiding it from the home base buys nothing. The second check makes revocation immediate even if the relay is stale or hostile. |
| R8 | No MCP stream stays open. `GET` (the 2025-11-25 event stream) gets `405`, on demo links too. The server is built with `subscriptions=False`, so at 2026-07-28 `server/discover` reports `listChanged: false` and `subscriptions/listen` is refused at once with `-32601`. | Nothing in Edgewise changes while a client is connected, so there is nothing to push. An open stream would hold a Cloud Run concurrency slot, bill the instance as busy, and hold one of the home base's 16 in-flight slots. Before this, a listen from Claude Code was held 25 s and then cut with `504`. `edgewise host` refuses a `GET` with `405` the same way. MCP allows both refusals. |
| R9 | Behind Cloud Run, or Caddy on the VM, the client address for rate limits is the rightmost `X-Forwarded-For` entry (`--trusted-proxies 1`). Locally it is the socket address. | Behind Google's front end every socket address is the front end's, so a socket-keyed limit would be one budget for the whole world. A client can prepend any `X-Forwarded-For` it likes, but not the entry Google appends. Confirm on the first deploy (section 11). |
| R10 | The front gate answers only to the service's own names: the public names given with `--public-host` (which home bases also sign) and the loopback names. Any other `Host`, or none, gets an empty `421`, and a request from another site's page that could change something gets `403`; only `/health` answers any `Host`, and says nothing. Inside the process the demo's MCP app is called with `Host` set to `127.0.0.1`. It sends no CORS headers. | Every Edgewise server has the same Host guard (red team, Dec 2), so none answers a name it was not given: a page that points its own name at a server's address reads nothing. Without CORS, a web page cannot make a visitor's browser call a link and read the answer. A deploy must pass the service's URL as `--public-host` (section 7.1). |

## 3. Demo mode

- `deploy/demo-links.toml` names each public link and the scope it opens, for the invented world of `data/demo.rl`: `owner` (scopes/open.toml), `no-people` and `project-only`. The tests use it. The VM deploy uses `deploy/gcp/demo-links.toml` instead: one link, `scoped` (the crew region), on world v2.
- At start the service makes a fresh Home in the instance's memory (`/tmp`), issues one grant per link (30 days, renewed at every start, because an instance kept warm for judging can live for weeks) and registers the link name as its secret. Link names are public on purpose; the world behind them is invented (`data/NAMES.md`).
- The store is opened read-only from a read-only directory in the image. A test opens it from a directory with no write permission.
- There is no owner's view. Every demo link is public, so a view of the whole store would show every link's walks to anyone (red team, Dec 2). `/` redirects to the first link's view, and every UI path outside `/v/<link>/` is the same 404 as an unknown link; `edgewise host` does the same. A judge watches the walks in a link's view. Receipts never hold question text (DESIGN section 8).
- A demo link that would show a node the store fences off is refused at start, and the service does not start (`hosted.check_public`, red team, Dec 2). The fence is read from the store itself: the owner's private lines and each stored region's exclude, walked. So a manifest of world v1's scopes cannot serve world v2's private project; `edgewise host` checks its links the same way, and on a world v2 store uses `scopes/v2`.
- Each demo link has a view of the UI at `/v/<link>/`, answered as that link's grant, with the store named "Shared view": only the nodes, edges, labels, relationship types and properties inside it, no totals of what was left out, only its own agent, walks and receipts (numbered among themselves), no bench, and the same 404 for an id outside the grant as for one that does not exist. Those pages send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`, since the link is in the URL.
- On the VM, the release step caches the embedding model on disk (`EDGEWISE_MODEL_CACHE`), and the services run with `HF_HUB_OFFLINE=1`, so a start never touches the network. The plan downloaded it at image build time instead.

## 4. Home mode

### 4.1 Setting up a home base

```
edgewise relay pair                                   # once: makes the home key, prints the home id
edgewise grant issue --agent claude --scope scopes/no-people.toml --store mine.rl
edgewise relay link add --grant .edgewise/grants/claude.no-people.<store id>.token --relay https://<relay>
  # prints https://<relay>/r/<home id>/<secret> once
edgewise relay connect --relay https://<relay> --store mine.rl
```

`edgewise relay link list` shows hash prefixes and grants; `edgewise relay link revoke <prefix>` ends a link. `edgewise relay pair --rotate` makes a new key, so every old link stops working at once.

### 4.2 The wire

All frames are JSON text. `v` is the protocol version, 1.

| From | Frame | Fields |
|---|---|---|
| relay | `challenge` | `v`, `nonce` (32 random bytes, base64url) |
| home | `hello` | `v`, `key` (Ed25519 public key, base64url), `sig` over `edgewise-relay/v1\n<nonce>\n<relay host>`, `links` (sha256 hex of each link secret, at most 256), `agent` (`edgewise/<version>`) |
| relay | `welcome` | `v`, `home` (the home id), `limits` (body, response, timeout, in flight, calls per link per minute) |
| home | `links` | `hashes`: the full current set, sent whenever either file changes |
| relay | `req` | `id`, `link` (the secret), `headers` (only `content-type`, `accept`, `user-agent` (printable ASCII) and `mcp-*` headers, at most 32, each value at most 1024 characters), `body` (UTF-8 text) |
| home | `res` | `id`, `status`, `headers` (only `content-type` and `mcp-*` headers, same caps), `body` |

Close codes: `4000` replaced by a newer connection for the same home, `4001` bad or late hello, `4003` signature or allow-list refused, `4008` relay full or too many connects, `4009` unsupported version. The home base stops on 4000, 4003 and 4009 (retrying cannot help, and on 4000 two home bases would fight) and retries on everything else.

```mermaid
sequenceDiagram
  participant C as MCP client
  participant R as Relay (Cloud Run)
  participant H as Home base
  H->>R: WebSocket /home/connect
  R->>H: challenge {nonce}
  H->>R: hello {key, sig(nonce, host), link hashes}
  R->>H: welcome {home id, limits}
  C->>R: POST /r/<home>/<secret> {"method":"tools/call", ...}
  R->>R: size, rate, link hash known?
  R->>H: req {id, secret, body}
  H->>H: links.json check, Ratchet, scope, walk the .rl file
  H->>R: res {id, 200, body}
  R->>C: 200, the same body
```

### 4.3 Limits

| Limit | Value | What the client sees |
|---|---|---|
| Request body | 64 KiB | `413`, before the home base hears of it |
| Response body | 1 MiB | `502` "The answer was too large." (the home base refuses to send it) |
| Wait for the home base | 30 s at the relay, 25 s on the home base | `504` |
| Requests in flight per home base | 16 | `503` with `Retry-After: 1` (backpressure: refuse, never queue without bound) |
| Calls per link | 60 per minute, sliding | `429` with `Retry-After` |
| Calls per client address | 120 per minute, sliding (demo and relay) | `429` with `Retry-After` |
| WebSocket connects per address | 10 per minute | close `4008` |
| Home bases per instance | 1,000 | close `4008` |
| Hello | within 10 s of the challenge | close `4001` |
| Keepalive | WebSocket ping every 20 s, dropped after 20 s without a pong | in-flight requests get `502` |

### 4.4 Failures, as the client sees them

| Case | Answer |
|---|---|
| The home base is offline (or the home id was never seen) | `503` "This home base is not connected. Start edgewise relay connect on that computer." The relay cannot tell an unknown home from an offline one, and says so. |
| The home is online, the secret is wrong | `404` "Not found.", the same body as an unknown demo link |
| A revoked link | `404`. The home base refuses it on the next request (it reads `links.json` on every request) and tells the relay the new set within a second, after which the relay refuses it without asking. |
| The home base drops mid-request | `502` "The home base disconnected." |
| A tool error inside the walk | a normal MCP tool result with `isError: true`, as on every Edgewise server |

### 4.5 Reconnect

The home base retries with full-jitter exponential backoff: a random wait up to 0.5 s, doubling to a 30 s cap, and the doubling resets after a connection has stayed up 60 s. On Cloud Run, as planned, the service timeout (60 minutes) would end any request, a WebSocket included, so a reconnect every hour would be normal and cost one round trip. Requests that arrive while the home base is away get the offline `503`; nothing is queued for later, because a queued question would be content stored on the relay.

## 5. What the relay holds and logs

- **In memory only, gone on restart:** the connected home ids, each one's link hashes, the requests in flight (their bodies only while in transit), and rate counters keyed by client address and by link hash.
- **On disk:** nothing. The demo Home in `/tmp` holds the demo grants and receipts for the invented world only.
- **Logged:** one JSON line per event with a fixed allow-list of fields: event name, HTTP status, milliseconds, the route kind (`demo`, `relay`, `connect`), a close code, a home reference (the first 10 hex of sha256 of the home id), and, when a home base connects, how many link hashes it sent. Never a body, a question, a link secret, a link hash, a home id, a URL path or a client address. Uvicorn's access log is off, and the `httpx` and `mcp` loggers are held at WARNING, because both log full URLs at INFO and a URL carries a link secret. A test runs a full walk and checks that neither the question nor the secret appears in any log record.
- **Cloud Run's own request log**, in the plan, would record each URL, and the URL carries the secret, so the deploy script was to add a log exclusion for `/r/` and `/mcp/` paths, as Sieve's relay did for its links. On the VM the relay's home-base hub is turned off (`--allow-home none-disabled` in `deploy/gcp/vm/edgewise.service.tmpl`), so no `/r/` link is served there.
- **In transit:** content passes through the relay in the clear inside TLS. It is never written down, but an operator who changes the code could read it. Section 6 says what that means.

## 6. Threat model

The relay is a forwarder with limits. The guarantees about what an agent may see come from the grant, the scope and the walker on the home base (DESIGN sections 7 and 8), and they hold whatever the relay does.

**A malicious client (no link, or someone else's).**
- Can: call the public demo links within the rate limits; open a WebSocket and become a home base for its own new key; send malformed or huge requests and get 4xx answers.
- Cannot: get an answer by sending a `Host` the service was not given (`421`, R10); reach a home base without its home id and a current link secret (130 plus 256 random bits; an unknown pair gets `503` or `404`, never a hint); serve someone else's home id (needs their private key); widen a grant or write to any store; keep a stream open (R8); make the relay store anything; exhaust a home base past 16 requests in flight.
- Limits that hold it: per-address and per-link rate limits, the 64 KiB body cap, connects per address, home bases per instance, max one instance with a fixed concurrency (the worst case is a slow service, not a large bill).

**A malicious relay operator (or a compromised Cloud Run service).**
- Sees: the link secrets of links that are used through it, the questions and walk results of those requests, home ids, timing and client addresses.
- Can: replay or invent requests on any link it has seen, within that link's grant; drop, delay or alter answers (the client trusts the relay's TLS certificate, not the home base); stop serving.
- Cannot: read the `.rl` file or anything outside the regions of the links that passed through it; mint a link; use a link after the person revoked it (the home base checks `links.json` itself); widen a grant or bypass Ratchet (both run on the home base); learn links that were never used (it only ever sees hashes of them); log in as the home base elsewhere (R5).
- What a person can do about it: run their own relay (it is one container and the same command), keep grants short and narrow, revoke links they no longer use. End-to-end encryption between client and home base is not possible while MCP clients speak plain HTTPS to a URL.

**A stolen link.**
- The holder gets exactly that link's grant: its region, its budgets, until the person revokes the link or the grant expires. Nothing else.
- It works only while the home base is connected.
- Revocation is immediate at the home base. `edgewise relay link revoke <prefix>` also drops the link at the relay within about a second. `edgewise grant revoke` stops every link for that grant at the home base.

**A stolen home key** (`<home>/relay/home.key`, mode 600). The thief can connect as the home base, receive the requests meant for it (and so their questions) and answer them falsely. The thief still cannot read the `.rl` file. `edgewise relay pair --rotate` makes a new key and a new home id.

**Not addressed.** Timing and traffic analysis (how many requests, how large; what `find`'s time says about nodes outside a region is measured in regions-and-protocol-v2 section 9); prompt injection inside an agent's own region (the grant is the blast radius, DESIGN section 8); a compromised home computer; denial of service beyond the limits above (Cloud Run's own front end absorbs volume, max instances caps the bill).

## 7. Cloud Run

This section is the Cloud Run plan. It was not built; the status line says what runs instead.

### 7.1 Settings (`deploy/cloudrun.sh`, written and never run)

| Setting | Value | Why |
|---|---|---|
| `--max-instances` | 1 | R2 |
| `--min-instances` | 0, or 1 during judging | cost versus cold start (7.2) |
| `--concurrency` | 250 | each connected home base holds one slot for as long as it is connected |
| `--timeout` | 3600 | the longest a WebSocket may live; the home base reconnects after |
| `--cpu`, `--memory` | 1, 1Gi | the embedding model and the demo store fit with room |
| `--cpu-boost` | on | faster cold starts |
| `--allow-unauthenticated` | yes | the link is the credential, as with Sieve's connector links |
| Health check path | `/health` | Cloud Run reserves some paths that end in `z`, so not `/healthz` |
| `--public-host` | the service's `run.app` name, and any custom domain | the front gate answers only to names it is given (R10); without it every request but `/health` gets `421` |
| Log exclusion | `/r/` and `/mcp/` request URLs | section 5 |

### 7.2 Cold start

A cold start is the container start, Python imports, issuing the demo grants and loading the embedding model, which happens on the first `find`. The Dec 2 timings of it are gone (section 7.4). On Cloud Run expect a few seconds more for the image pull of a cold instance; startup CPU boost helps. MCP clients time a tool call out after tens of seconds or more, so a cold start is a slow first call, not a failure. During judging, `--min-instances 1` removes it.

### 7.3 Cost (list prices as written in Cloud Run's pricing, tier 1 regions; check the pricing page before deploying)

- Request-based billing charges CPU and memory only while a request is in flight: about $0.000024 per vCPU-second and $0.0000025 per GiB-second, plus $0.40 per million requests. The monthly free tier covers 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests.
- **Demo mode, min instances 0:** a tool call takes well under a second, so even 10,000 judge calls a month are a few thousand vCPU-seconds, inside the free tier. Cost: about zero.
- **Demo mode, min instances 1:** an idle instance is billed at about $0.0000025 per vCPU-second and $0.0000025 per GiB-second, about $0.43 a day for 1 vCPU and 1 GiB. A week of judging is about $3.
- **Home mode:** an open WebSocket is a request in flight, so while any home base is connected the instance is billed as busy: about $0.095 an hour, $2.30 a day. The free tier covers about 50 such hours a month. A home base connected all month is about $50 to $70. For the hackathon, connect a home base when it is being used; a relay that stays up for months should move to instance-based billing or a small VM.
- **A link's live view** (`/v/<link>/api/events`) is a server-sent event stream. A browser tab left open holds a request, so the instance is billed as busy while any tab is open, as with a home base. The relay allows at most 50 open at once (`503` past that), and ends each after 15 minutes; the browser reconnects by itself.
- Max instances 1 means the bill cannot run away under load; the service gets slower instead.

### 7.4 Measured here

The timings this section held (start to `/health`, the first and a warm `find`, `find` over HTTP and through the relay, on an M2 laptop) were measured on Dec 2, and their output was not committed, so they are gone. The tests time one thing: a refused `subscriptions/listen` answers in under 2 s, on relay and demo links (`tests/test_relay_e2e.py`). Over the internet the home base's own connection to the relay adds one round trip per request.

## 8. Past one instance

If one instance is ever not enough: make walker sessions portable (a session record the walker can rebuild, or sticky routing by a header the client sends back, which MCP clients do not reliably do), and put a small mailbox between instances for home-base requests (Sieve used Firestore; Redis or Pub/Sub work too). Both store request metadata somewhere, so the "stores nothing" line would need rewording. Not needed for the hackathon.

## 9. Code layout

```
src/edgewise/relay/
  __init__.py
  protocol.py     frames, the home key, the signed hello, home ids, limits
  limits.py       sliding-window limiter, client address behind a trusted proxy
  logs.py         allow-listed JSON event logging; quiets httpx and mcp
  service.py      the relay's app: front gate, demo links, relay routes, home hub
  demo.py         demo links from a manifest, grants issued at start
  home.py         the home base: in-process MCP app, WebSocket client, link sync, reconnect
  cli.py          edgewise relay serve | pair | link add/list/revoke | connect
deploy/
  demo-links.toml   the invented world's links, for the tests
  gcp/              the VM deploy (README.md is the runbook)
```

Existing modules are used through their interfaces: `mcp_server.http_app` and `mcp_server.Links`, `grants.grant_for_store` and `Home`, `ui_api.build_app`, and `hosts.HostGuard` for the front gate. Outside the new package, `cli.py` adds the `relay` command group and `mcp_server` builds its server with `subscriptions=False` (R8).

## 10. Tests

All local: a real relay on a local port the system hands out (the test helper binds port 0, so two runs on one machine never share a port), a real home base process side (the WebSocket client and in-process MCP app), and the official MCP Python client walking a scoped region through the relay.

| Test | What it proves |
|---|---|
| walk through the relay | `initialize`, `tools/list`, two `find` calls that join one question, a `walk` to a Person that is refused, and `answer` that ends the question, under `no-people`: no Person node ever comes back |
| home base offline | `503` with the plain message; after the home base connects, the same link works |
| bad secret | `404`; the home base never sees the request |
| revoked link | refused at the home base on the very next request, then at the relay after the sync |
| oversized request | `413`; the home base never sees it |
| rate limit | `429` per link and per address, with `Retry-After` |
| timeout and backpressure | a slow home base gives `504`; past the in-flight cap (16 by default, 2 in the test) the next request gets `503` |
| reconnect | the relay restarts on the same port; the home base comes back by itself and the link works again |
| replaced | a second home base with the same key takes over; the first stops |
| hello | bad signature, wrong host in the signature, late hello: each closed with its code |
| logs | a full walk leaves no question text, secret or home id in any log record |
| demo | every manifest link walks under its own scope, from a read-only directory; `GET` is `405` |
| no open streams | `server/discover` says `listChanged: false`; `subscriptions/listen` is refused at once, on relay and demo links; the UI's live view is capped at the stream limit and ended at its deadline |
| modern era | the official client in `auto` mode reaches 2026-07-28 through the relay, which needs every `mcp-*` header forwarded |
| nameless clients | two clients that send no client name, only different `User-Agent` headers, keep their own questions and budgets through the relay, as on a direct link; the home base's app sees `host`, `content-type`, `accept` and `user-agent` and never a cookie, authorization, referer, origin, `From` or client address |

## 11. Verify on the first deploy

This checklist was for the Cloud Run deploy, which was not built. The VM deploy's checks are in `deploy/gcp/README.md`.

- The rightmost `X-Forwarded-For` entry is the client address on Cloud Run (R9). If not, the per-address limit falls back to the per-link limit and the deploy script's `--trusted-proxies` changes.
- The log exclusion filter keeps `/r/` and `/mcp/` URLs out of `_Default`.
- The service answers its own URL (not `421`), so `--public-host` names the URL Cloud Run gave it, and answers `421` to the same request sent with any other `Host`.
- WebSocket pings pass through Cloud Run's front end for the full 60 minutes.
- Each client in the README table, tested by hand against the deployed URL before the freeze.

## 12. Credits

The home base and relay design follows Sieve's (`docs/spec/30-relay-server.md` in that project): a link secret in the URL with only its hash kept, the home base as the only place private data is read, waits kept under what client gateways allow, and logs with an allow-list of fields. Sieve's relay used Cloud Functions, Firestore and a browser tab; this one is a single Cloud Run service with a WebSocket, written fresh for Edgewise.
