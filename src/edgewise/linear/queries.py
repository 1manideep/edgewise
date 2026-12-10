"""The GraphQL queries ``edgewise world linear`` sends, and the published schema they were checked on.

Every query here was validated with graphql-core against Linear's schema as the linear/linear repository
published it at ``SDL_COMMIT`` (``packages/sdk/src/schema.graphql``, sha256 ``SDL_SHA256``).
``VALIDATED`` holds the digest of each query as it was when that check passed; a test fails when a query
changes and its digest is not updated, which is done only by running the check again:

    python scripts/linear_check_queries.py     # fetches the pinned schema, validates, prints digests

Field choices: ``Team.visibility`` (not the deprecated ``Team.private``): ``private`` teams draw their own
boundary and ``restricted`` teams sit inside one, so both are fenced. ``Project.status`` (not the
deprecated ``Project.state``). Comments are not read: each issue's would be one more paged query.
"""

from __future__ import annotations

import hashlib

API_URL = "https://api.linear.app/graphql"
SDL_REPO = "linear/linear"
SDL_PATH = "packages/sdk/src/schema.graphql"
SDL_COMMIT = "c63e12e087dbdb34deb75bda112d2afbea0e94fe"  # 2026-12-09, the newest change to the file then
SDL_SHA256 = "4dc7750383f906a7b772af021101c6a43b8976204b2c508361388f83441e0694"

# Each page asks for 50 nodes; each issue for its first 20 labels and 20 relations each way (an issue with
# more is counted in the read's cuts, never cut silently).
NESTED = 20

TEAMS = """
query Teams($after: String) {
  teams(first: 50, after: $after) {
    nodes { id key name description visibility }
    pageInfo { hasNextPage endCursor }
  }
}
"""

_TEAM = "team { id key name visibility }"
_REF = f"identifier title {_TEAM}"

ISSUES = f"""
query TeamIssues($team: ID!, $after: String) {{
  issues(first: 50, after: $after, filter: {{ team: {{ id: {{ eq: $team }} }} }}, orderBy: updatedAt) {{
    nodes {{
      id identifier title description priority priorityLabel estimate createdAt updatedAt
      {_TEAM}
      state {{ name type }}
      assignee {{ id name displayName }}
      creator {{ id name displayName }}
      project {{ id slugId name }}
      cycle {{ id number name startsAt endsAt }}
      parent {{ {_REF} }}
      labels(first: 20) {{ nodes {{ id name }} pageInfo {{ hasNextPage }} }}
      relations(first: 20) {{ nodes {{ type relatedIssue {{ {_REF} }} }} pageInfo {{ hasNextPage }} }}
      inverseRelations(first: 20) {{ nodes {{ type issue {{ {_REF} }} }} pageInfo {{ hasNextPage }} }}
    }}
    pageInfo {{ hasNextPage endCursor }}
  }}
}}
"""

PROJECTS = """
query TeamProjects($team: String!, $after: String) {
  team(id: $team) {
    projects(first: 50, after: $after) {
      nodes {
        id slugId name description targetDate
        status { name type }
        lead { id name displayName }
        teams(first: 20) { nodes { id key name visibility } }
      }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""

QUERIES = {"Teams": TEAMS, "TeamIssues": ISSUES, "TeamProjects": PROJECTS}


def digest(query: str) -> str:
    """The digest of a query's text with its whitespace folded, so only a change of meaning counts."""
    return hashlib.sha256(" ".join(query.split()).encode()).hexdigest()[:16]


# The digest of each query when it last passed the check against the pinned schema.
VALIDATED = {
    "Teams": "2cfbefbe1ab1238f",
    "TeamIssues": "d0ccc6826181a0ef",
    "TeamProjects": "5f9ba61fe6614e3e",
}
