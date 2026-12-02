---
_id: "Ticket:LNT-6"
_label: "Ticket"
body: "Revoke refresh tokens on the server when the password changes, and clear the app's token cache."
created: "2026-09-10T10:30:00Z"
key: "LNT-6"
priority: "high"
status: "done"
title: "Clear cached tokens when the password changes"
updated: "2026-11-19T18:00:00Z"
---

# LNT-6 Clear cached tokens when the password changes

Ticket in Mobile app (LNT). Status: done. Priority: high. Assigned to tomas. Reported by sefa. Created 2026-09-10, updated 2026-11-19.

Revoke refresh tokens on the server when the password changes, and clear the app's token cache.

## Links

- ASSIGNED_TO -> [Person:tomas](../../people/tomas.md) Tomas Ashgrove-Lee
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/sign-in.md](../docs/sign-in.md) Sign in and tokens
- REPORTED_BY -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- DECIDED_IN <- [Decision:D-15](../decisions/D-15.md) When a password changes, the server revokes every refresh token for the account, and the app clears...
- FIXES <- [Commit:8435c36a04](../commits/8435c36a04.md) Revoke refresh tokens when the password changes (LNT-6)
- RELATES_TO <- [Ticket:LNT-4](LNT-4.md) Sign in fails after a password reset
