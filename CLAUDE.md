# CLAUDE.md
- Run: `streamlit run app.py` | Tests: `pytest -q` (Anthropic client always mocked) | Live evals: `python evals/run_evals.py` (costs money; ask first)
- Python 3.11+. Deps pinned with minimums in requirements.txt. No new deps without asking.
- Prompt architecture (from Anthropic's customer support guide): system prompt = short IDENTITY only.
  All knowledge, examples and guardrails live in knowledge/*.md, are assembled in prompts.py into
  TASK_SPECIFIC_INSTRUCTIONS, and are sent as the FIRST USER TURN followed by an assistant "Understood".
- All model calls go through chatbot.ChatBot. app.py never imports anthropic for generation.
- Tool schemas live in config.TOOLS; implementations in tools.py; dispatch in ChatBot.handle_tool_use.
- Tools that touch customer data take identity from session state, never from model-supplied input.
- Persistence is SQLite (stdlib sqlite3) behind db.py ONLY. No SQL anywhere else. Parameterized queries only,
  never f-strings or string concatenation into SQL. One short-lived connection per call (Streamlit runs
  scripts in threads), WAL + foreign_keys on. Schema changes = append a new migration string to
  db.MIGRATIONS (tracked by PRAGMA user_version); never edit an old one.
- DB file is DB_PATH (default data/eva.db). Never read, print, commit or paste its contents. Tests use a
  tmp_path database (autouse fixture), never the real file.
- The seed turn (knowledge + "Understood") is NOT stored. Rebuild it from prompts.seed_messages() on load.
- Customer text is redacted (guardrails.redact_pii, REDACT_STORED) BEFORE the model sees it. Stored history
  must equal what was sent, thinking blocks included, and stays append-only: never edit or filter an earlier
  message (replayed thinking blocks are bound to the exact prior history). Filter only what is displayed.
- Secrets in .env / .streamlit/secrets.toml. Never read, print, log or commit them.
