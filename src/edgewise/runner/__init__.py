"""The live comparison: one question, asked twice, by two brand-new Claude Code sessions.

The website's Compare view (and Ask's "Same question without Edgewise") plays an example run. This
package runs the same thing for real on a small VM, with Claude Code headless (``claude -p``) signed in
to the owner's subscription:

    open    Claude with Relate's own MCP server over the whole store (``relate serve --read-only --safe``)
    scoped  Claude with Edgewise under the crew grant: Edgewise's brief for the question, found before
            Claude Code starts and attached after the question, as bench arm P had it; no tool at all

Every run is a new process with a new, empty home, config folder, temp folder and working folder, no
saved session, no settings files, no CLAUDE.md and no memory; only the sign-in token is passed in. The
two sides of one question share nothing either. Each side's stream-json is turned, step by step, into
the ``edgewise-compare/1`` object the page already plays (``convert``), and streamed as Server-Sent
Events while it happens (``app``).

    config     RunnerConfig, from EDGEWISE_RUNNER_* settings
    catalog    which items a result handed over, and which of them are private (Leadership)
    launch     the exact command, environment, MCP config and folders of one side
    attach     the scoped side's brief: found under the run's grant, attached to the question
    convert    stream-json to steps, a side, and the edgewise-compare/1 object
    admission  one run per visitor, a global concurrency cap, a per-day cap, the usage guard
    run        both sides of one question, with the hard timeout and the cleanup
    prepare    the runner's own copies of the demo store, the crew region written into one of them
    app        the HTTP endpoints (SSE, plain JSON, status, health) and CORS
    brief      the live service's comparison: edgewise compare held warm, with the Cypher each side ran
    ledger     the live service's receipts: append-only, hash-chained, keyed hashes and no question text
    live       the live service: /api/brief, its receipts, and the two public MCP links, with no model

The front-end contract (endpoints, events, status codes, the fallback) is in docs/compare-runner.md.
"""

from __future__ import annotations

FORMAT = "edgewise-compare/1"
