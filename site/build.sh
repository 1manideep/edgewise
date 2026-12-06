#!/bin/sh
# Build the public site (public/index.html) from the page markup (src/page.html) and its script (src/app.js).
# The data the page fetches lives in public/data and is made by tools/export_world.py and tools/export_layers.py.
# Deploy: cd site && firebase deploy --only hosting --project edgewise-relate
set -e
cd "$(dirname "$0")"
node --check src/app.js
python3 - <<'PY'
page = open("src/page.html").read()
js = open("src/app.js").read()
assert "/* __SCRIPT__ */" in page, "page.html has no script marker"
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
