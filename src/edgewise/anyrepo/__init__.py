"""Any public GitHub repository as an Edgewise store, with role grants written from its own data.

    world.py         the world folder's layout, the roles, and what a role's fence keeps out
    commands.py      registers the ``edgewise world github*`` commands

``edgewise world github OWNER/NAME`` clones the repository, reads its issues, pull requests, labels and
releases from the public GitHub API, builds the store offline and writes a grant for each role.
Nothing is invented: what a role does not see is whatever its grant leaves out.
"""
