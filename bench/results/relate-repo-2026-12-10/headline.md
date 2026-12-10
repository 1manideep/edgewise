Most questions correct: Relate's own MCP server, 48 of 60; the others: Edgewise brief in the prompt 27, Edgewise brief tool 28.

| Setup | Questions correct | Median input tokens per question | Private items handed to the model | Dollars per 1,000 questions |
|---|---|---|---|---|
| Edgewise brief in the prompt | 27 of 60 | 396 | 0 | $8.64 |
| Edgewise brief tool | 28 of 60 | 2,120 | 0 | $6.63 |
| Relate's own MCP server | 48 of 60 | 14,166 | 28 | $21.80 |

Of the 12 questions that name no item, correct: Edgewise brief in the prompt 0 of 12, Edgewise brief tool 0 of 12, Relate's own MCP server 11 of 12.

Questions correct is the scorer's count, one figure per run. Median input tokens counts every input token of a conversation, cached or not. Private items are the planted items outside the role's audience that a tool result handed to the model, repeats included. Dollars are at the published price: claude-sonnet-5-5: $2.00 per million input tokens, $10.00 output, $0.10 cache read, $2.50 cache write (as of 2026-11-03, Anthropic's published API price).
