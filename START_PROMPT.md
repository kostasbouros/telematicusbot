# START_PROMPT.md

Paste this into Claude Code in plan mode (Shift+Tab until it shows plan mode on).

```text
Read SUPPORT_PLAN.md. Build "Eva", a customer support chatbot for Acme Insurance, following the
architecture of Anthropic's "Customer support agent" use-case guide, plus streaming.

Stack: Python 3.11+, Streamlit (>=1.68), anthropic SDK (>=2.0), python-dotenv, pytest, and the standard
library sqlite3 module for ALL persistence (no ORM, no extra dependency).

Files:
- config.py: MODEL (default "claude-opus-5-5"), FAST_MODEL (default "claude-haiku-5-5"),
  MAX_TOKENS=2048, EFFORT (optional), MAX_TOOL_ROUNDS=5, MAX_HISTORY=30, MAX_INPUT_CHARS=2000,
  COMPETITORS list, DB_PATH (default data/eva.db), REDACT_STORED=true, RETENTION_DAYS=90,
  SEED_DEMO_DATA=true, and TOOLS: JSON schemas for get_quote(make, model, year, mileage, driver_age),
  lookup_customer(customer_id, email), get_order_status(order_id), escalate_to_human(reason,
  summary, urgency). All overridable from .env.
- knowledge/*.md: greetings_general, car_insurance, electric_car_insurance, examples, guardrails,
  tools_and_escalation (content from SUPPORT_PLAN.md).
- prompts.py: IDENTITY (short role prompt only, used as the system prompt); loads each knowledge
  file into STATIC_GREETINGS_AND_GENERAL, STATIC_CAR_INSURANCE, STATIC_ELECTRIC_CAR_INSURANCE,
  EXAMPLES, ADDITIONAL_GUARDRAILS, TOOL_AND_ESCALATION_POLICY, each wrapped in an XML tag; joins
  them with spaces into TASK_SPECIFIC_INSTRUCTIONS; seed_messages() returns
  [user: TASK_SPECIFIC_INSTRUCTIONS, assistant: "Understood"].
- db.py: the only module that touches SQLite. connect(write=False) context manager (new connection per
  call, foreign_keys=ON, WAL, busy_timeout, BEGIN/COMMIT/ROLLBACK), init_db() applying MIGRATIONS via
  PRAGMA user_version, seed_demo_data(), parameterized queries ONLY. Tables: customers, orders,
  conversations, messages (role + content_json, which may hold tool_use / tool_result blocks),
  handoff_tickets, ratings. Functions: create/get/list/delete_conversation, append_messages (atomic per
  turn), load_messages, set_verified, create_ticket, list_tickets, save_rating, end_conversation,
  outcome_stats, purge_older_than. The knowledge seed turn is never stored.
- tools.py: get_quote sleeps 1s, returns 100. lookup_customer and get_order_status read the demo
  customers/orders tables through db.py.
- chatbot.py: class ChatBot(session_state, client=None) with generate_message(messages, max_tokens)
  (non-streaming, returns response or {"error": ...}), stream_reply(user_input) (a generator that
  streams text with client.messages.stream, then checks get_final_message().stop_reason; on
  "tool_use" runs every tool_use block via handle_tool_use, appends the assistant turn and one user
  turn of tool_result blocks, and loops up to MAX_TOOL_ROUNDS), process_user_input(user_input)
  (joins stream_reply for non-UI callers), handle_tool_use(func_name, func_params). History trimming
  always keeps the two seed messages and never starts the tail with a tool_result.
  get_order_status uses session_state.verified_customer, never a model-supplied customer id.
  ChatBot saves each finished turn to SQLite in one transaction (PII-redacted when REDACT_STORED),
  and has new_conversation(), load_conversation(id) (rebuilds seed + stored messages + display list +
  verified_customer + handoff) and save_hidden_turn() for screened-out messages.
- guardrails.py: redact_pii(), filter_competitors(), screen_input() (a Haiku Y/N jailbreak screen).
- escalation.py: create_handoff() writes a PII-redacted ticket to the handoff_tickets table (no more
  handoffs.jsonl) and returns an id.
- app.py: title "Chat with Eva, Acme Insurance Company's Assistant"; seeds session_state with
  seed_messages() and hides them; keeps a separate display list; st.chat_input; streams with
  st.write_stream inside an st.empty() placeholder, then replaces the text if filter_competitors
  changed it; rolls history back on API errors; shows a banner when a handoff ticket exists.
  Sidebar: "New chat", a list of past conversations (click to resume, trash icon to delete), a thumbs
  rating saved to the ratings table and an "End chat" button that records the outcome.
- tests/: mocked-client tests for the tool loop, history trimming, PII redaction, and the rule
  that order status requires verification. conftest.py gives EVERY test a fresh tmp_path SQLite file.
  test_db.py (schema, migrations, JSON round trip incl. tool blocks, cascade delete, parameterized
  queries) and test_persistence.py (save, resume, handoff, redaction round trips, client mocked). evals/cases.jsonl + evals/run_evals.py (live, opt-in).
- requirements.txt, .env.example, README.md (setup, run, Streamlit Community Cloud deploy).

Rules: system prompt = IDENTITY only; never put knowledge in the system prompt. Always set
max_tokens. Never hardcode or log the key. SQL only in db.py, always parameterized.

Done means: pytest -q passes with the client mocked; streamlit run app.py serves the chat page;
asking "Can I get a quote for a 2022 Tesla Model 3, 15000 miles, driver aged 34?" triggers
get_quote and returns "$100.00 per month"; restarting Streamlit and clicking that conversation in the sidebar
restores it; the .db file is git-ignored. Make a plan first; no code until I approve.
```
