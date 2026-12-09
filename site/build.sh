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
head = (
    '<title>Edgewise</title>\n'
    '<meta name="description" content="Each agent reads only its part of the graph. Edgewise gives every AI agent its own region of your Neo4j graph: hubs are doors, not hallways, and private items stay behind the fence.">\n'
    '<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 32 32%22%3E%3Crect width=%2232%22 height=%2232%22 rx=%227%22 fill=%22%2305060a%22/%3E%3Cpath d=%22M16 4l2.6 9.4L28 16l-9.4 2.6L16 28l-2.6-9.4L4 16l9.4-2.6z%22 fill=%22%23e8ecf4%22/%3E%3C/svg%3E">\n'
)
page = page.replace("<title>Edgewise app</title>\n", head, 1)
page = page.replace('<meta name="claude:viewport-fit-sides" content="cover">\n', "", 1)
out = "<!doctype html>\n<html lang=\"en\">\n" + page.replace("/* __SCRIPT__ */", js) + "\n</html>\n"
open("public/index.html", "w").write(out)
print("built public/index.html", len(out), "bytes")
PY
