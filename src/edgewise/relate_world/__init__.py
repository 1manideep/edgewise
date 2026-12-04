"""The relate world: the public ``relatedb/relate`` repository as an Edgewise store.

Issues, pull requests, commits, files, modules, releases, ADRs and docs, linked by what the repository
itself records, plus a few planted private items (``data/relate-repo/PLANTED.md``) that role grants
must keep out of reach.

    fetch.py     the polite, public-only fetch: a git clone and unauthenticated GitHub REST pages
    snapshot.py  the raw fetch made into one pseudonymous snapshot file, and its loader
    planted.py   the invented private items, each wired to real files, pull requests and modules
    build.py     snapshot to workspace to ``data/relate-repo.rl``, with the role grants' regions
    leaks.py     every tool, under every role grant, against every planted item
    commands.py  ``edgewise world relate``, ``relate-fetch``, ``relate-leaks`` and ``relate-timing``
"""
