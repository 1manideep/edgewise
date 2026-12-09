"""The live comparison: one question, asked twice, by two brand-new Claude Code sessions.

The website's Compare view (and Ask's "Same question without Edgewise") plays an example run. This
package runs the same thing for real on a small VM, with Claude Code headless (``claude -p``) signed in
to the owner's subscription:

    open    Claude with Relate's own MCP server over the whole store (``relate serve --read-only --safe``)
    scoped  Claude with Edgewise under the crew grant (``edgewise serve --profile brief``)

Every run is a new process with a new, empty home, config folder, temp folder and working folder, no
saved session, no settings files, no CLAUDE.md and no memory; only the sign-in token is passed in. The
two sides of one question share nothing either. Each side's stream-json is turned, step by step, into
the ``edgewise-compare/1`` object the page already plays (``convert``), and streamed as Server-Sent
Events while it happens (``app``).

    config     RunnerConfig, from EDGEWISE_RUNNER_* settings
    catalog    which items a result handed over, and which of them are private (Leadership)
    launch     the exact command, environment, MCP config and folders of one side
    convert    stream-json to steps, a side, and the edgewise-compare/1 object
    admission  one run per visitor, a global concurrency cap, a per-day cap, the usage guard
    run        both sides of one question, with the hard timeout and the cleanup
    prepare    the runner's own copies of the demo store, the crew region written into one of them
    app        the HTTP endpoints (SSE, plain JSON, status, health) and CORS

The front-end contract (endpoints, events, status codes, the fallback) is in docs/compare-runner.md.
"""

from __future__ import annotations

FORMAT = "edgewise-compare/1"
