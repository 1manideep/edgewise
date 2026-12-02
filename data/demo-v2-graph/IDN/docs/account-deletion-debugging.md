---
_id: "Doc:docs/accounts/account-deletion-debugging.md"
_label: "Doc"
body: "How to find out why the account deletion failed for one account. The dashboards for the account deletion are linked from the team page. Most problems with the account deletion come from old data, not from the code."
path: "docs/accounts/account-deletion-debugging.md"
title: "Debugging the account deletion"
---

# docs/accounts/account-deletion-debugging.md Debugging the account deletion

Doc in Accounts and sign-in (IDN), written by silas.

How to find out why the account deletion failed for one account. The dashboards for the account deletion are linked from the team page. Most problems with the account deletion come from old data, not from the code.

## Links

- AUTHORED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/magic-link-debugging.md](magic-link-debugging.md) Debugging the magic link
- REFERENCES -> [Doc:docs/accounts/single-sign-on-faq.md](single-sign-on-faq.md) Single sign-on questions
- CITES <- [Decision:D-214](../decisions/D-214.md) For the account deletion, we put the change behind a feature flag first.
- REFERENCES <- [Ticket:IDN-144](../tickets/IDN-144.md) Account deletion repeats after a reset
- REFERENCES <- [Ticket:IDN-229](../tickets/IDN-229.md) Account deletion shows the account email to strangers
- REFERENCES <- [Ticket:IDN-83](../tickets/IDN-83.md) Account deletion loops back to the start
- REFERENCES <- [Ticket:IDN-95](../tickets/IDN-95.md) Account deletion accepts an expired code
