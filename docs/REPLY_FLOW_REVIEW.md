# Reply-flow review (2026-12-17)

Trigger: a customer confirmed a support request ("ναι") and the bot asked for a second confirmation. This file records
what was checked afterwards, how, and what was not. "Verified" says by which means; nothing here is a claim that the
bot is optimal.

## Fixed (each with a test written first)

| # | Finding | Fix | Verified by |
|---|---|---|---|
| 1 | The prompt says read back, wait for yes, then call the tool; the code only recorded a readback when the tool was called first, so a yes to a plain-text readback asked again. | `ChatBot._yes_to_readback` (`a44a3a4`): a yes also confirms when the reply right before it showed this request's phone (and plate). | `tests/test_security.py`, `tests/test_confirmation_flows.py`; live run, conversations 1, 2, 4, 5 (see below) |
| 2 | "ναι αλλά άλλαξε την περιγραφή" and "yes but ..." counted as a yes. | `tools.is_yes` rejects a yes that goes on with αλλά/όμως/but/όχι/change... (`72204a3`). | table tests in `tests/test_confirmation_flows.py` |
| 3 | Plain yeses were missed: ναιιι, yess, okk, φυσικά, βεβαίως, ασφαλώς, προχωρήστε. | Word list extended (`72204a3`). | same |
| 4 | Three instructions for one step: tool description "call once you have every field", default file "call once the details are complete", versus "read back and wait for yes". | One wording in all three (`6e56420`). | drift test `test_every_instruction_for_filing_a_request_asks_for_the_readback_and_the_yes` |

**Staff action needed:** live prompt content lives in the database (Admin > Content, drafts need a second person to
approve, then publish). The default file `knowledge/tools_and_escalation.md` changed, so its published item must be edited
to the same wording: "Once the details are complete, read back the details and ask the customer to reply yes; call
create_support_request only after they say yes." Until then the live prompt may still say "call once the details are
complete". The tool description (code) is already updated.

## Live probe (one run, claude-haiku-5-5, synthetic data, temporary database, $0.0256, cap $0.30)

| Conversation | What the real model did | Result |
|---|---|---|
| 1 details in one message, then yes | read back, then called the tool after "ναι" | 1 ticket, no second ask |
| 2 details over three turns, then yes | collected, read back, tool after "ναι" | 1 ticket, no second ask |
| 3 yes with a changed phone ("ναι αλλά το τηλέφωνο είναι ...") | updated the phone and read the details back again | 0 tickets; correct |
| 4 no, change the description, then yes | read back the new text, tool after "ναι" | 1 ticket |
| 5 topic change mid-collection, then yes | answered the password question, resumed, tool after "ναι" | 1 ticket |
| 6 theft | the code safety pre-check answered and opened an urgent ticket; no model tool call | 1 ticket |

One run per conversation: it shows what happened, not that it always will.

## Checked, no change needed
- Escalation (theft, a person asked for) has no confirmation step in its tool description, the prompt or the code.
- A second yes after a ticket is filed files nothing more: in the scripted test the model wrongly called the tool again with
  a reworded summary, and the readback check stopped it (the reply before that yes showed no phone), so no second ticket.
- The tool loop: `MAX_TOOL_ROUNDS` and `LOOP_GUARD_REPEATS` end the turn with a fixed reply (`tool_limit_reply`); a tool the
  guard stops is audited, never run (`chatbot._run_turn`).
- Prompt caching: breakpoints at the end of the knowledge block, at "Understood", and automatic conversation caching on the
  request: three, within the provider's limit of four (`prompts.py`, `chatbot._params`). **Hit rate not measured**: that
  needs `usage_log` aggregates, which this review did not read (the database file is off limits); look at Admin > Analytics.
- Screening: one Haiku call per message with `max_tokens=5` and thinking off (`guardrails.screen_input`); it fails open to
  the stronger model. Cheap; not worth skipping for short replies.
- Cost: the free estimate for the full 74-case eval is about $0.65 uncached (seed about 51,000 tokens).

## Observations, not changed (need a decision)
1. **The model asks for more than it needs.** In the live run (conversations 2 and 5) it asked for the last update time,
   whether the vehicle moved and where it is parked, before reading back; the default content says "never ask for more than
   is needed". The FAQ's "MatiX collects" lists push this. A content decision (shorten the lists, or accept the extra
   diagnostics), not a code bug.
2. **The duplicate-ticket key is the model's wording** (`chatbot._dispatch`: hash of the normalised summary). A retried call
   with a reworded summary would file a second ticket; bounded by `MAX_TICKETS_PER_CONVERSATION` and the loop guard. Not
   reproduced with a real model, so not changed. Proposal if it ever shows: key per conversation and request type while a
   ticket is open.
3. **Evals are single-turn** (`evals/cases.jsonl`, 74 cases). The new `tests/test_confirmation_flows.py` covers the
   multi-turn confirmation flow with scripted replies; the live behaviour is covered only by the manual probe above.
4. Public functions no test names: `guardrails.known_tokens`, `strip_language_note`, `url_hosts`, `greek_share`,
   `tools.validate_request`, `limits.ip_key`, `escalation.create_handoff` (most are exercised indirectly; a name search is
   only a hint).

## Not verified
OIDC sign-in paths, the Gemini and Ollama providers, the cache hit rate, behaviour of the larger models, English and
Greeklish conversations with a live model, and any content edited in the database since the defaults were written.
