# Go-live checklist

Tick each box in order. "Settings" means Admin > Settings in the staff portal; you need an account listed in
`STAFF_ADMINS`. Details for each step are in the guide named in brackets. Use real data only on the live system:
every rehearsal in this repository used synthetic data.

## 1. Deploy and secure the system

- [ ] Choose where it runs and deploy it [docs/DEPLOY_GCP.md: Cloud Run + Cloud SQL, or one VM with docker compose].
- [ ] The data API (`eva_api`) is the **only** program with `DATABASE_URL` (or `DB_PATH`). The chat and staff portal
      (Streamlit) have neither; if one is set there, the app refuses to start [docs/api/RUNBOOK.md §1].
- [ ] The API is not reachable from the internet: only the app talks to it.
- [ ] Separate env files: `.env.api` for the API, `.env.app` for Streamlit (copy from the `.env.*.example` files).
- [ ] `ENVIRONMENT=production` on the API. With PostgreSQL this turns on TLS `verify-full` and needs the CA file;
      otherwise the database connection never opens.
- [ ] Generate the chat and admin API tokens; put only their SHA-256 hashes in `.env.api` and the tokens in `.env.app`
      [RUNBOOK §4]. Never commit either file.
- [ ] Staff sign-in works: the company sign-in (`STAFF_AUTH=oidc`) with your `STAFF_ADMINS`, `STAFF_EDITORS`,
      `STAFF_VIEWERS` and `STAFF_TRANSLATORS` lists. At least one admin and two editors (content changes need a
      second person to approve).
- [ ] The site is served over HTTPS.
- [ ] If you run on Cloud Run: do the 2-minute visitor-IP check, so the per-visitor limits work [DEPLOY_GCP.md A9].

## 2. Provider keys

- [ ] Settings > the provider key fields: paste the Anthropic key (and the Gemini and Google Translate keys if you
      use them). A key saved here overrides `.env.app` within seconds; **Reset** returns to the `.env.app` key.
- [ ] Keys are stored in plain text in the database and so are in every backup. Restrict who can read the database
      and the backups, and replace the keys after any leak [RUNBOOK §4].
- [ ] Send one test chat message and confirm the reply arrives.

## 3. Products

- [ ] Settings > **Products**: replace `product-a,product-b` with your real product ids (lowercase letters, digits and
      hyphens; at most 12; `unsure` is reserved). Leaving it empty switches the picker off.
- [ ] Translations page: give each product a customer-facing name in every enabled language (key
      `product_name_<id>`) and get it reviewed. Check the picker texts too (title, "I'm not sure", "Change product").
- [ ] Optional: Settings > `PRODUCT_KEYWORDS` (format `id: word, word; id2: word`), so a typed question can suggest
      a product. The customer always confirms; nothing switches silently.
- [ ] Decide what the "I'm not sure" choice should see: it gets the shared content only.

## 4. Content

- [ ] Admin > Content: write or import the knowledge. Mark what is shared by every product as "All products" and
      each manual under its product.
- [ ] Create a **Starter questions** category (its "Used for" cannot be changed later) and add up to 4 questions per
      product, per language. They need approval by a second person like any content.
- [ ] Review, approve (a different person from the author) and **publish**. Chats see only published content.
- [ ] Admin > Overview: check each product's knowledge size. Anything flagged above the threshold needs trimming.
- [ ] Use "Preview what a new conversation receives" for each product and for "not sure", and read it once.
- [ ] Remove or resolve every `[CONFIRM: ...]` note, such as the product list in `knowledge/faq.md`. The chat must not
      repeat unconfirmed facts to customers.

## 5. Handoff email

- [ ] Settings > **Notifications**: enter the staff recipient address(es) in `HANDOFF_NOTIFY_EMAILS`, plus the mail
      server (`SMTP_HOST`, `SMTP_PORT`, `SMTP_TLS`), `SMTP_FROM`, `SMTP_USERNAME` and `SMTP_PASSWORD`.
      Zoho Desk ticket mirror: `HANDOFF_MCP_URL` (secret, the evabotticketing address from Zoho MCP), `HANDOFF_MCP_DEPARTMENT_ID`,
      `HANDOFF_MCP_CONTACT_ID` (a shared "MatiX bot" contact) and optionally `HANDOFF_MCP_ORG_ID`. Empty URL = no Desk ticket.
      **Do not put the address in the repository or in a file that is committed**; it is public. Nothing is sent
      until recipients, server and sender are all set.
- [ ] Ask your IT to allow the sending account to sign in over SMTP and to send as the `SMTP_FROM` address.
- [ ] Create a test "talk to a person" request and confirm the email arrives with the details. If it does not,
      see the "no email arrives" row in RUNBOOK §7. The chat is never delayed by a failed send.
- [ ] The mailbox holds customer names, phone numbers and plates: limit who can read it.

## 6. Quality and cost

- [ ] Add a few golden eval cases per product to `evals/cases.jsonl` (with `"product": "<id>"`, and one for
      `unsure`). `python evals/run_evals.py` is free and shows the estimated cost.
- [ ] Ask for approval of the cost, then run `python evals/run_evals.py --yes` once and read the failures.
- [ ] Settings: set `DAILY_BUDGET_USD` and `MONTHLY_BUDGET_USD` (Budget & limits) for your expected traffic; they are empty until you set them.
- [ ] Try each product as a customer in Greek and English. Ask a question about another product: MatiX should offer
      "Continue with ...", which starts a new linked chat.

## 7. Website widget

- [ ] On each product page add the widget script with `data-product="<id>"`, or link to the chat with
      `?product=<id>`; the picker is then skipped. An id not on the list shows the picker [static/demo.html].
- [ ] Check it on a phone.

## 8. Backups, monitoring and rollback

- [ ] Schedule `ops.py backup` on the API host and run `restore-test` once; check `health` shows a recent backup
      [RUNBOOK §5, DEPLOY_GCP.md A10]. Backup files are named by the UTC date.
- [ ] Know the rollback: run the previous image against the same database; migration 31 only adds columns and a
      trigger [RUNBOOK §6].
- [ ] Know the incident steps and who is on call [RUNBOOK §7].
- [ ] Privacy: `RETENTION_DAYS` (old chats are purged after this many days, default 90), the notice shown to customers, and who may see customer contact
      details (editors only) are set the way your data-protection contact approved [docs/DATA_MAP.md].

## 9. Launch day

- [ ] Confirm the target checks are green on the deployed version: `GET /healthz` on the API and a test chat.
- [ ] Watch Usage & audit for the first day: errors, cost by product, and the handoff queue in the Inbox.
- [ ] Review the first real conversations and feedback; turn good corrections into lessons (a lesson can apply to one
      product or all).
