---
_id: "Doc:docs/platform/certificate-renewal-debugging.md"
_label: "Doc"
body: "How to find out why the certificate renewal failed for one account. Most problems with the certificate renewal come from old data, not from the code. Owners: the Platform and deploys team. Last reviewed this quarter."
path: "docs/platform/certificate-renewal-debugging.md"
title: "Debugging the certificate renewal"
---

# docs/platform/certificate-renewal-debugging.md Debugging the certificate renewal

Doc in Platform and deploys (OPS), written by ezra.

How to find out why the certificate renewal failed for one account. Most problems with the certificate renewal come from old data, not from the code. Owners: the Platform and deploys team. Last reviewed this quarter.

## Links

- AUTHORED_BY -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/build-cache-faq.md](build-cache-faq.md) Build cache questions
- REFERENCES -> [Doc:docs/platform/canary-deploy-faq.md](canary-deploy-faq.md) Canary deploy questions
- REFERENCES -> [Doc:docs/platform/log-shipping-runbook.md](log-shipping-runbook.md) Log shipping runbook
- CITES <- [Decision:D-212](../decisions/D-212.md) For the certificate renewal, we add a limit and show a clear message.
- CITES <- [Decision:D-321](../decisions/D-321.md) For the certificate renewal, we put the change behind a feature flag first.
- CITES <- [Decision:D-374](../decisions/D-374.md) For the certificate renewal, we rewrite it as a background job.
- REFERENCES <- [Ticket:OPS-105](../tickets/OPS-105.md) Staging cluster shows stale data
- REFERENCES <- [Ticket:OPS-12](../tickets/OPS-12.md) Deploy pipeline rolls back too late
- REFERENCES <- [Ticket:OPS-217](../tickets/OPS-217.md) Certificate renewal fails on a slow network
- REFERENCES <- [Ticket:OPS-28](../tickets/OPS-28.md) Certificate renewal loses logs during a deploy
- REFERENCES <- [Ticket:OPS-98](../tickets/OPS-98.md) Certificate renewal alerts too often
- REFERENCES <- [Ticket:QRY-123](../../QRY/tickets/QRY-123.md) Report scheduler shows stale data
- REFERENCES <- [Ticket:SRH-8](../../SRH/tickets/SRH-8.md) Facet count ignores quoted phrases
