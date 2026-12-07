# SUPPORT_PLAN.md
Worked example (Acme Insurance "Eva"). Replace with your own business before building.

## Business
- Company / bot name / persona: Acme Insurance / Eva / a friendly, knowledgeable insurance assistant
- Products the bot may discuss: car, electric car, two-wheeler insurance; quotes
- Contact channels, hours, time zone: phone 1-800-123-4567, Mon-Fri 9 AM-5 PM EST

## Why a bot
high volume repetitive | fast info synthesis | 24/7 | consistent voice

## Scope
- In scope: coverage explanations, hours/contact, starting and returning a quote, account and claim status lookup
- Out of scope (decline politely): commercial insurance, future products, competitors
- Never do: promises or binding agreements, pricing commitments, legal advice, competitor talk

## Ideal customer journey
1. Greet the customer
2. Answer product questions and cite the knowledge section used
3. Redirect off-topic questions
4. Collect make, model, year, mileage, driver age
5. Call get_quote and present the monthly premium (an estimate, not an offer)
6. Handle follow-ups, then close or hand off

## Task breakdown
- Greeting and general guidance
- Product information (RAG later if content grows)
- Conversation management (stay on topic, redirect)
- Quote generation (tool: get_quote)
- Account lookup (tools: lookup_customer, get_order_status; needs verification)
- Human handoff (tool: escalate_to_human)

## Tools needed
| Tool | Inputs | Data source | Auth |
|---|---|---|---|
| get_quote | make, model, year, mileage, driver_age | demo stub (returns 100) | none |
| lookup_customer (sidebar form, not a model tool) | customer_id, email | SQLite demo table | both must match |
| get_order_status | order_id | SQLite demo table | verified customer from session state only |
| escalate_to_human | reason, summary, urgency | SQLite handoff_tickets | none |

## Knowledge sources
knowledge/*.md, edited by the support team, reviewed monthly

## Escalation triggers and handoff channel
Explicit request for a person, claims or complaints, legal threats, repeated failure, detected frustration. Channel: ticket in SQLite (handoff_tickets), shown in the app banner. During `LIVE_CHAT_HOURS` an editor can also pick the chat up on the Inbox page and reply inside it; Eva stays silent until they hand it back.

## Success criteria (illustrative targets, replace with your baseline)
- Response accuracy >= 95% on the eval set; topic adherence >= 98%; citation relevance >= 90%
- Correct tool call on 100% of complete quote requests
- Escalation efficiency: hands off when it should, not when it shouldn't
- Business: deflection rate, CSAT (thumbs), average handle time, sentiment trend

## Data and retention
SQLite file at data/eva.db: conversations, messages, tickets, ratings. PII-redacted before storing. Keep 90 days. A customer may ask for deletion of a conversation.

## 20 eval cases
Write these with your support team: input -> expected behaviour. Save to evals/cases.jsonl.
