#!/bin/sh
# Build the public site (public/index.html) from the page markup (src/page.html) and its script (src/app.js).
# The data the page fetches lives in public/data and is made by tools/export_world.py, tools/export_layers.py and
# tools/export_suggestions.py. Ask's suggestions (public/data/suggestions.json) are put inline, so they show at once.
# Deploy: cd site && firebase deploy --only hosting --project edgewise-relate
#
# The demo's data (DEMO_FILE in src/app.js) is a release asset on GitHub, never a file of this site. The build
# sends one HEAD request to its URL, following the redirects, and Try it yourself offers the download only
# when the last answer is 200 with the size DEMO_FILE records; otherwise the card shows the setup alone.
# DEMO_FILE_CHECK=off sh build.sh builds without the download and without asking the network.
#
# Live runs: RUNNER_URL is the compare runner's base address (docs/compare-runner.md), for example
# RUNNER_URL=https://edgewise.manideep.info/api/compare sh build.sh. Empty (the default), live is off: the page
# never makes a request to a runner and plays its example runs. The site sends no Content-Security-Policy
# (firebase.json, page.html); if one is ever added, its connect-src takes the runner's origin from this setting.
#
# The live service: LIVE_URL is its base address with no path (the HOSTED contract: /api/brief for the Ask box,
# /api/fence and /api/fence/receipts for the fence count and the Walks feed). Unset, it is RUNNER_URL's origin
# (the same VM); LIVE_URL=off builds without it, and then the page never asks it.
set -e
cd "$(dirname "$0")"
node --check src/app.js
demo=$(awk '/^const DEMO_FILE = \{$/{f=1} f&&/^\};$/{exit} f' src/app.js)
url=$(printf '%s\n' "$demo" | sed -n "s/^  url: '\(https:\/\/[^']*\)',\$/\1/p")
bytes=$(printf '%s\n' "$demo" | sed -n 's/^  bytes: \([0-9][0-9]*\),$/\1/p')
[ -n "$url" ] && [ -n "$bytes" ] || { echo "src/app.js: DEMO_FILE has no url or bytes" >&2; exit 1; }
DEMO_FILE_OK=false
if [ "$DEMO_FILE_CHECK" = off ]; then
  why="not checked (DEMO_FILE_CHECK=off)"
else
  got=$(curl -sSIL --max-time 25 --retry 2 -o /dev/null -w '%{http_code} %header{content-length}' "$url" 2>&1) || true
  if [ "$got" = "200 $bytes" ]; then DEMO_FILE_OK=true; why="200, $bytes bytes"; else why="the answer was: $got"; fi
fi
echo "demo data download $( [ $DEMO_FILE_OK = true ] && echo shown || echo left out ): $why"
export DEMO_FILE_OK
RUNNER_URL=${RUNNER_URL%/}
case "$RUNNER_URL" in
  '') echo "live runs: off (RUNNER_URL is empty)" ;;
  https://*|http://127.0.0.1:*|http://localhost:*) echo "live runs: $RUNNER_URL" ;;
  *) echo "RUNNER_URL must be https://, or http:// on 127.0.0.1 or localhost for a local test" >&2; exit 1 ;;
esac
export RUNNER_URL
LIVE_URL=${LIVE_URL%/}
if [ -z "$LIVE_URL" ] && [ -n "$RUNNER_URL" ]; then LIVE_URL=$(printf '%s\n' "$RUNNER_URL" | sed -E 's#^(https?://[^/]+).*#\1#'); fi
[ "$LIVE_URL" = off ] && LIVE_URL=
case "$LIVE_URL" in
  '') echo "live service: off" ;;
  https://*|http://127.0.0.1:*|http://localhost:*) echo "live service: $LIVE_URL" ;;
  *) echo "LIVE_URL must be https://, or http:// on 127.0.0.1 or localhost for a local test" >&2; exit 1 ;;
esac
export LIVE_URL
python3 - <<'PY'
import json
import os
import re

page = open("src/page.html").read()
js = open("src/app.js").read()
assert "/* __SCRIPT__ */" in page, "page.html has no script marker"
flag = "ok: /* __DEMO_FILE_OK__ */ false"
assert js.count(flag) == 1, "DEMO_FILE has no build flag"
js = js.replace(flag, f"ok: /* __DEMO_FILE_OK__ */ {os.environ['DEMO_FILE_OK']}", 1)
sug = json.load(open("public/data/suggestions.json"))
assert sug["format"] == "edgewise-suggestions/1", "suggestions.json is not edgewise-suggestions/1"
mark = "const SUGGEST = /* __SUGGESTIONS__ */ null;"
assert js.count(mark) == 1, "app.js has no suggestions marker"
blob = json.dumps(sug, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
js = js.replace(mark, f"const SUGGEST = /* __SUGGESTIONS__ */ {blob};", 1)
runner = os.environ.get("RUNNER_URL", "")
assert re.fullmatch(r"(https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?)?", runner), "RUNNER_URL is not a plain URL"
mark = "const RUNNER = /* __RUNNER_URL__ */ '';"
assert js.count(mark) == 1, "app.js has no runner marker"
js = js.replace(mark, f"const RUNNER = /* __RUNNER_URL__ */ {json.dumps(runner)};", 1)
live = os.environ.get("LIVE_URL", "")
assert re.fullmatch(r"(https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?)?", live), "LIVE_URL is not a plain origin"
mark = "const LIVE_API = /* __LIVE_URL__ */ '';"
assert js.count(mark) == 1, "app.js has no live service marker"
js = js.replace(mark, f"const LIVE_API = /* __LIVE_URL__ */ {json.dumps(live)};", 1)
head = (
    '<title>Edgewise</title>\n'
    '<meta name="description" content="Edgewise lets each AI agent on a Relate graph read only the part its job needs. On 60 test questions it handed the model 0 private items, where Relate’s own MCP server handed over 16 to 17 per run, at the same accuracy from about 26 times fewer tokens.">\n'
    # the tab icon is the Edgewise mark in the brand blue; tools/make_icons.py makes these three files.
    # sizes="32x32" on the .ico is what lets Chrome take the SVG over it; the .ico holds 16, 32 and 48
    '<link rel="icon" href="favicon.ico" sizes="32x32">\n'
    '<link rel="icon" href="icon.svg" type="image/svg+xml">\n'
    '<link rel="apple-touch-icon" href="apple-touch-icon.png">\n'
)
page = page.replace("<title>Edgewise app</title>\n", head, 1)
page = page.replace('<meta name="claude:viewport-fit-sides" content="cover">\n', "", 1)
out = "<!doctype html>\n<html lang=\"en\">\n" + page.replace("/* __SCRIPT__ */", js) + "\n</html>\n"
open("public/index.html", "w").write(out)
print("built public/index.html", len(out), "bytes")
PY
