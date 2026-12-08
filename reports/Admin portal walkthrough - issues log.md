# Admin portal walkthrough: issues log and fix prompts

Date: 2026-12-08 · Branch: `fix/critical-findings` · Test suite before walkthrough: 838 passed.

## How this was done (and what it does not cover)

- Ran every staff page against a throwaway database (`walk.db` in the scratchpad, never `data/eva.db`) seeded with 6 chats, ratings, feedback, 2 handoff tickets and 1 proposed lesson. Signed in with `STAFF_AUTH=password` as an admin/editor, a viewer and a translator.
- Drove the pages with Streamlit `AppTest` (real page code, real DB, real clicks) and read the code of each page.
- **Not covered:** the Chrome tool hung on page load, so I did not inspect the rendered pixels. Layout, responsive widths, contrast, keyboard order and focus are **unverified**. Also not run: real OIDC sign-in, PDF/DOCX upload, Google pre-translate (no key), Settings "Revert a change", Lessons "Promote to knowledge". Treat the UI/UX items below as code-derived until someone looks at them in a browser.

## Feature status

| Area | Feature | Result |
|---|---|---|
| Sign-in | Password gate, wrong password message, role from allowlist, idle sign-out | Works. See A-02 for the lockout problem |
| Admin > Content | Overview metrics, knowledge preview, publish panel | Works |
| | Edit, save as draft, submit, approve, publish (with reason), history | Works end to end |
| | Instruction-like text held for diff + acknowledgement, Cancel | Works |
| | Empty title/content validation | Works |
| | Two-person rule, expiry/unverified/never-verified tabs | Tabs render. Two-person rule is covered by tests, not exercised here |
| Admin > Categories | Add, duplicate-name refusal, archive | Works. Blank rename is silent (A-05) |
| Admin > Analytics | Period picker, 4 KPI cards, volume/outcome/cost/content sections, low-n marks | Works, numbers match the seed. UTC label problem (A-09) |
| Admin > Settings | Search, validation (`-5` rejected), review, reason, apply, reset to .env, history, locked rows | Works. Confirm panel placement (A-04) |
| Viewer role | Read-only banners, no edit buttons | Works |
| Translator role | Blocked from Admin, opens Translations | Works |
| Inbox | List, pick up, reply, hand back, takeover audit | Works. Plate not redacted (A-01), no auto-refresh (A-11) |
| Usage & audit | Budget, summary, per-model table, reliability, CSV, conversation transcript | Works |
| | Erasure (DSAR): find by number/phone, export, erase checkbox | Works. Raw SQL in the page (A-03), wrong wording (A-06) |
| Feedback | Accuracy, review queue, lesson proposal, instruction warning gating the button, dismiss | Works |
| Weekly review | Week picker, sample, KPIs, judge scores | Renders. Confusing empty default (A-08) |
| Lessons | Link case, approve (not own), activate, expiry caption | Works. No success feedback (A-05) |
| Translations | Filters, edit line, status buttons, languages, role limits | Works for admin and viewer |
| Speed | Admin page rerun 0.13 to 0.16 s, Analytics 0.26 s | Fine at demo size |

## Issues log

Severity: **High** = privacy/security or wrong data. **Medium** = misleads or breaks a stated rule. **Low** = polish or latent risk.

> **Update 2026-12-08 (Prompts 1 to 3 run and A-07 masked for viewers; 864 tests pass; all items closed except those marked open inside A-01/A-02):** A-01 was partly wrong and is corrected below. A-02 is fixed. A-10 is confirmed by the test suite.

### A-01 · Medium (corrected; was High) · IBANs leaked, and the inbox help text overclaimed
- **Correction:** valid Greek plates (`IKX1234`, `ΙΚΧ-1234`) are redacted. My examples `ABC1234` and `ΑΒΓ-1234` use letters that are not Greek plate letters, and `tests/test_guardrails.py` pins that on purpose ("not Greek plate letters"; the code notes "widen if foreign fleets are served"). Not a bug. If foreign-plate customers matter, that is a product decision, and widening risks over-redacting codes like `ABC-1234`.
- **Real gaps found:** an IBAN was half-masked as `[CARD]` and left digits behind (`GR16 [CARD] 2300 695`); the Inbox help said plates and names are redacted, but names only match after a cue phrase.
- **Fixed:** new `[IBAN]` pattern before `[CARD]` in `guardrails.py`; help text in `pages/inbox.py` now states what is redacted; tests added for four IBAN formats and for non-IBAN text.
- **Left open:** names without a cue ("I am Giorgos Papadopoulos"); foreign plates.

### A-01 (original text, kept for the record)
- **Where:** `guardrails.redact_pii`; help text in `pages/inbox.py:51` ("phone numbers, plates and names are redacted").
- **Evidence:** `redact_pii` result: `plate ABC1234` and `plate ΑΒΓ-1234` unchanged; `I am Giorgos Papadopoulos` unchanged; a Greek IBAN unchanged. Only `ΙΝΑ 5678` (letters, space, digits), phones and emails are caught. In the inbox, a staff reply "call me on 6912345678 plate ABC1234" was stored as "call me on [PHONE] plate ABC1234".
- **Impact:** the same function redacts customer text before the model sees it and before it is stored (CLAUDE.md). Unspaced or hyphenated plates, names and IBANs reach the model and the database.
- **Fix direction:** extend plate patterns (Latin and Greek letters, optional space/hyphen, 3 letters + 4 digits), add IBAN; decide what to do about names (a regex cannot find them, so either drop the claim or add a known-name step). Correct every help text that overclaims.

### A-02 · FIXED 2026-12-08 · Sign-in rate limit locks out real staff and can be used to lock them out
- **Fix:** `staff.py` now clears the user's bucket on a successful sign-in (`db.reset_bucket`, new), so only failures count. Three tests added to `tests/test_admin.py` (7 successful sign-ins in a row; failures still lock; unknown username limited the same). Remaining weakness: failures per username can still lock out a known email for up to 15 minutes. Adding an IP limit is a separate decision.
- **Original finding:**
- **Where:** `staff._password_gate`, `staff.py:178`.
- **Evidence:** `db.take_token` runs before the password check, so **successful** sign-ins spend tokens too. 5 tokens refill over 15 minutes. During this walkthrough `ana@example.com` was locked ("Too many sign-in attempts… Wait 15 minutes") after about 5 sign-ins, none of them wrong.
- **Impact:** an editor with a few tabs/devices, or one signing in again after the idle timeout, gets locked out. Anyone who knows a staff email can lock that person out by submitting wrong passwords.
- **Fix direction:** spend a token only on a failed attempt; reset the bucket on success; keep a generic message. Consider also limiting by client IP when available. Add tests for both.

### A-03 · FIXED 2026-12-08 · Raw SQL inside a page
- **Where:** `pages/audit.py:234-237` (`db.connect()` plus `conn.execute(... IN ({}) ...)`).
- **Rule broken:** CLAUDE.md: "SQL anywhere else" is not allowed; persistence only behind `db.py`. The query is parameterised, so this is a structure issue, not an injection.
- **Fix direction:** add `db.verified_customer_ids(conversation_ids)`; call it from the page; add a db test.

### A-04 · FIXED 2026-12-08 (not seen in a browser) · Settings "confirm change" appears far from the button
- **Where:** `staff_settings.render` / `_confirm` (renders above the list), `_row` (button deep in a group).
- **Evidence:** clicking **Review change** on a lower row sets `settings_pending`; the confirm panel (diff, reason, Apply) is drawn at the top of the page, while "Review change" stays visible beside the field. Nothing scrolls or marks the panel. (Code-derived; not seen in a browser.)
- **Impact:** admin may think nothing happened, or click again, or never find the reason box.
- **Fix direction:** show the confirmation in `st.dialog` (or directly under the changed row), hide the row's Review button while pending, move focus to the Reason field.

### A-05 · FIXED 2026-12-08 · Actions give no confirmation, and one fails silently
- **Evidence:** blank category name + Save: no error, no message, name unchanged (`pages/admin.py:361`, `name.strip() or None`). Category save/archive, Lessons (link, approve, activate, retire, promote), Inbox (pick up, hand back), Feedback (propose lesson, dismiss) all `st.rerun()` with no success notice. Only errors are shown. Lessons even stores its notice under the name `lessons_notice` and renders it with `st.error` (`pages/lessons.py:28-29`).
- **Fix direction:** one shared notice helper in `staff.py` (success and error, pop-after-render, `st.toast` or a banner) used by every page; blank name gives "Name is required".

### A-06 · FIXED 2026-12-08 · Sign-in wording is wrong in password mode
- **Where:** `pages/audit.py:219` ("only editors (signed in with OIDC)"), `pages/review.py:109`, `staff.py:62` (company sign-in), `pages/audit.py` docstring.
- **Evidence:** with `STAFF_AUTH=password` the editor sees and uses the erasure form; viewers are told it needs OIDC.
- **Fix direction:** say "editors" only; mention the sign-in method only where it matters.

### A-07 · FIXED 2026-12-08 (decision: mask for viewers) · Medium · Read-only viewers see customers' real contact details
- **Where:** `pages/feedback.py:100-113` (phone, plate, name), `pages/audit.py` (IP column), transcripts for all roles.
- **Evidence:** signed in as viewer `vic`, the Feedback page lists plate and phone in clear. The caption says these are real details, so this looks deliberate, but a viewer is read-only and does not need them.
- **Fix direction (needs a decision from you):** mask phone/plate/name and IP for viewers, show them to editors only. If viewers must see them, record that decision in CLAUDE.md.

### A-08 · FIXED 2026-12-08 · Weekly review opens on an empty week
- **Where:** `pages/review.py:68` (`index=1`, last complete week).
- **Evidence:** with data from today, the page shows "No conversations this week" and every KPI "n/a" while Analytics shows 6 chats. The incomplete current week is the first option in the list.
- **Fix direction:** label options ("this week, in progress", "last week"), and when the default week is empty say which week has data.

### A-09 · FIXED 2026-12-08 · Analytics says UTC but uses the server's local date
- **Where:** `staff_analytics.py:17` (`date.today()`); the Audit page correctly uses `datetime.now(timezone.utc).date()`.
- **Impact:** around midnight the "Last 7 days" window is off by a day against the label and against the Audit page.
- **Fix direction:** use UTC today; add a test with a frozen clock.

### A-10 · FIXED 2026-12-08 (root module renamed to `lesson_policy.py`) · Module name clash `pages/lessons.py` vs `lessons.py`
- **Where:** `pages/feedback.py:12` (`import lessons`).
- **Evidence:** when `pages/` is on `sys.path` (AppTest of a single page, or any runner that adds it), `import lessons` loads the **Lessons page** inside the Feedback page and crashes with `StreamlitDuplicateElementId` ("Sign out"). Not reproduced in the normal `streamlit run app.py`, where it works.
- **Confirmed in the suite:** `pytest tests/test_admin.py tests/test_db.py` fails 2 tests (`test_feedback_page_lists_unsupported_figures_until_reviewed`, `test_cascade_delete_keeps_lessons`) on the unmodified code; the full run passes only because of import order.
- **Fix direction:** rename the module to `lesson_policy.py` (update imports, tests, CLAUDE.md), or rename the page file and its URL.

### A-11 · FIXED 2026-12-08 · Staff screens do not keep up with live work, and some lists are unbounded
- **Evidence:** Inbox has a manual Refresh only; a customer waiting for a human sees no reply while staff look at a stale list. `db.list_tickets()` has no limit and renders into one dataframe on the Feedback page; the review queue is capped at 100 with no "more" notice.
- **Fix direction:** `st.fragment(run_every="15s")` around the inbox list and the open chat; `limit` + "showing latest N" on tickets and feedback.

### A-12 · FIXED 2026-12-08 · Cosmetic and housekeeping
- Done: budget line wording, `staff_nav` label expression. The Admin preview now includes active lessons, as a new chat gets them.
- Budget lines on Usage & audit read `day:2026-12-08: $0.0240 of $1.0000 (2%)` (raw keys). Use "Today" and "This month".
- `staff.py:219` has a long run of spaces before `else role` in the label expression. Reformat.
- `pages/admin.py:99` previews knowledge with `seed_messages(content)` only. CLAUDE.md describes `seed_messages(content, lessons)`; check that the preview matches what a new chat receives, or say "lessons not included".

### Observations (not defects)
- All 19 default knowledge items are "Never verified" and the knowledge block is about 49,000 tokens against a 60,000 warning threshold. That is the go-live pass the page describes, and a cost driver per new chat.
- The local `.env` currently caps spend at 1 USD a day and 5 USD a month (visible on Settings and Audit). Confirm these before real traffic.

## Fix prompts

Run these in order. Each is self-contained. They follow CLAUDE.md: tests mock every model client, SQL only in `db.py`, no new dependencies, locked settings stay locked.

### Prompt 1: privacy and sign-in (A-01, A-02)

```
Fix two verified problems in the staff/customer privacy path. Work test-first and run `pytest -q` at the end.

1) guardrails.redact_pii misses data it is documented to redact. Reproduce with these inputs, which currently come back unchanged: "plate ABC1234", "plate ΑΒΓ-1234", "Greek IBAN GR1601101250000000012300695". Only "ΙΝΑ 5678" and phones/emails are caught today. Extend the patterns so 3 letters (Latin or Greek) + optional space or hyphen + 3-4 digits is redacted as [PLATE], and IBANs as [IBAN], without over-redacting ordinary text or prices (add negative tests: "ISO 9001", "50 euro", "room A12"). Names cannot be found by regex: do not claim it. Change the help text in pages/inbox.py (the reply text area) to say only phone numbers, plates and emails are redacted. Keep stored history append-only; this changes redaction of new text only.

2) staff._password_gate spends a rate-limit token (db.take_token, key "login:<email>") before checking the password, so successful sign-ins use up the 5-per-15-minutes budget and a real editor gets "Too many sign-in attempts". Change it so only FAILED attempts spend tokens, a success resets that user's bucket, and the lockout message stays generic. Add tests: 6 successful sign-ins in a row all work; 5 wrong passwords then the correct one is refused until the window passes; an unknown username is limited the same way. Keep the dummy-hash timing behaviour. Do not weaken any other staff check.

Report which tests you added and the pytest summary line.
```

### Prompt 2: feedback, confirmations and wording (A-04, A-05, A-06, A-08, A-09, A-12)

```
Improve operator feedback on the staff pages without changing any rules. Read CLAUDE.md first. Use only Streamlit features already in requirements (streamlit>=1.68). Run `pytest -q` at the end and then open each touched page in a browser (streamlit run app.py with STAFF_AUTH=password and a temp DB_PATH) to check the rendered result at 1280px and 390px wide.

1) Add one helper in staff.py (for example notify(kind, text) plus show_notices()) that stores a notice in session_state and shows it once after the rerun. Use it for: category save/archive/add (pages/admin.py), Lessons link/approve/activate/retire/promote (pages/lessons.py, which currently shows its notice with st.error even for non-errors), Inbox pick up/hand back, Feedback propose/dismiss. A blank category name must show "Name is required" instead of being ignored (pages/admin.py ~line 361).
2) Settings (staff_settings.py): show the confirm step in an st.dialog, or directly under the changed row, instead of at the top of the page. Hide that row's "Review change" button while a change is pending. Keep the required reason and the Apply/Cancel behaviour and existing tests green.
3) Wording: pages/audit.py erasure info and pages/review.py caption must not say "OIDC"/"company sign-in" (they are wrong in password mode). Budget lines on Usage & audit should read "Today" and "This month". Reformat the long label expression in staff.py staff_nav.
4) Weekly review (pages/review.py): label the week options ("This week (in progress)", "Last week"), and when the selected week has no conversations but another listed week does, say so in one line.
5) staff_analytics._period must use the UTC date (datetime.now(timezone.utc).date()), matching its "UTC" label and the Usage & audit page. Add a test with a frozen clock near midnight.

List what you changed per item and attach a screenshot description of the Settings confirm step.
```

### Prompt 3: rules and structure (A-03, A-07, A-10, A-11)

```
Bring the staff pages back in line with CLAUDE.md. Ask me before deciding item 2. Run `pytest -q` at the end.

1) pages/audit.py (~lines 234-237) runs SQL directly. Move it into db.py as a function (for example verified_customer_ids(conversation_ids)), parameterised queries only, and call it from the page. Add a db test. No other SQL outside db.py (grep pages/ and the root modules to confirm).
2) DECISION FIRST: viewers (read-only) currently see customers' phone, plate, name (pages/feedback.py Support requests) and IP (pages/audit.py). Propose masking them for viewers and showing them only to editors, wait for my yes, then implement it with tests for both roles. If I say keep it as is, record the decision in CLAUDE.md instead.
3) pages/feedback.py does `import lessons`, which collides with pages/lessons.py when pages/ is on sys.path (AppTest of the Feedback page alone crashes with StreamlitDuplicateElementId). Rename the root module to lesson_policy.py, update every import and test and the CLAUDE.md mentions, and add a test that opens pages/feedback.py alone as a viewer with no exception.
4) Inbox (pages/inbox.py): refresh the handoff list and open chat every ~15 s with st.fragment(run_every=...) while keeping the manual Refresh button, and make sure a refresh never discards text typed in the reply box. Give db.list_tickets and the Feedback queue a limit with a "showing latest N of M" caption.
5) pages/admin.py ~line 99: confirm whether the knowledge preview matches what a new conversation receives (lessons included). Either include active lessons in the preview or label it "knowledge only, lessons not included".

Summarise each item with the files touched and the pytest result.
```

## Follow-up prompts (open items after PR #14)

Prompt 4 is verification only. Prompts 5 to 7 are product decisions: each starts by asking you, then builds only what you approve.

### Prompt 4: check the staff pages in a real browser

```
Verify the staff pages in a rendered browser. Change nothing in the app unless a defect is found; report first.

Setup: use a throwaway database, never data/eva.db. In a shell set DB_PATH to a new temp file whose path contains "walk", STAFF_AUTH=password, STAFF_EDITORS/STAFF_ADMINS=ana@example.com, STAFF_VIEWERS=vic@example.com, and STAFF_PASSWORD_HASHES built with `python ops.py hash-password` (do not read .env or print any hash). Seed it with a few chats, a handoff ticket, feedback, and one proposed lesson via db.py functions. Start `streamlit run app.py --server.port 8599 --server.headless true`.

Browser: use the Claude in Chrome tools. In an earlier session the page never reached "document idle" and screenshots timed out. If that happens again after 2 attempts, stop and tell me what you saw; do not install Playwright or any other dependency without asking me.

Check, at 1280px and 390px wide, as editor and as viewer, and report pass/fail with a screenshot description for each:
1. Admin > Settings: change a setting far down the page, click "Review change". The confirm panel (diff, reason, Apply, Cancel) must be visible next to the row without scrolling back to the top; Apply stays disabled until a reason is typed.
2. Admin > Content: edit an item, save, submit, approve, publish; notices appear after each action and disappear on the next.
3. Inbox: pick up a chat, type half a reply, wait 20 seconds; the queue and transcript refresh and the typed text is still there. Sign out in another tab or let the idle timeout pass: the refresh pauses with the warning.
4. Viewer on Feedback and Usage & audit: no phone, plate, name or IP anywhere, including hover text.
5. Keyboard only: Tab through the Admin page and Settings; focus is always visible, order follows the layout, Enter activates buttons.
6. No horizontal scroll at 390px on any staff page; tables scroll inside their own frame.
7. Contrast of disabled buttons and captions looks readable.

Finish with a list of defects (page, steps, expected, actual, severity). Then append them to reports/Admin portal walkthrough - issues log.md as new items B-01, B-02, ... and stop the server.
```

### Prompt 5: names typed without a cue phrase (A-01 leftover)

```
Customer names are redacted only after a cue phrase ("my name is", "ονομάζομαι"), so "I am Giorgos Papadopoulos" or "Γιώργος Παπαδόπουλος here" reaches the model and the database. Ask me first, with a recommendation:

Option A: accept the gap and say so in the customer privacy text and docs/OPEN_ITEMS.md.
Option B: add cues for common patterns ("I am", "this is", "είμαι", "με λένε", signing off with a name) in guardrails._NAME_CUE.
Option C: a model-based name check before storage. This needs a model call per customer message and cost/latency review, so only propose it with numbers.

After I choose, implement it test-first (tests mock every model client). Measure false positives with at least 30 ordinary customer sentences from evals/cases.jsonl: ordinary text such as "I am having trouble", "this is urgent", "είμαι στο αυτοκίνητο" must not become [NAME]. Report the before/after redaction results on a small table. Do not edit stored history; this changes new text only.
```

### Prompt 6: foreign plates (A-01 leftover)

```
Plate redaction only matches the 14 Greek plate letters. tests/test_guardrails.py pins that on purpose ("not Greek plate letters") so codes like "ABC-1234" and "ISO 9001" are left alone. Ask me first: do customers drive foreign-registered vehicles, and which countries?

If yes, propose country-specific patterns (not a blanket "3 letters + 4 digits" rule), for example Cyprus (3 letters + 3 digits), Bulgaria, Albania, Germany, UK. For each give the format, an example, and the false-positive risk against product codes in knowledge/*.md. Wait for my choice.

Then implement only the chosen countries in guardrails.py, keep plate_key() matching for ticket lookup (db.find_conversations), and add tests: each format redacted, the existing negative cases still unchanged, and numbered tokens ([PLATE_1], [PLATE_2]) still map back correctly for tickets. Run pytest -q and report the result.
```

### Prompt 7: IP-based sign-in limit (A-02 leftover)

```
Failed password attempts are limited per username only (5 per 15 minutes), so anyone who knows a staff email can lock that person out. Ask me first how the app is deployed: is it behind a reverse proxy (and how many hops, config TRUSTED_PROXY_HOPS), or directly exposed? The client IP is only trustworthy when I confirm that.

Propose one of:
A) Keep per-username limiting, and add a second per-IP bucket (higher limit, e.g. 20 failures per 15 minutes) so one source cannot lock many accounts and a lockout needs the attacker's IP to stay clean.
B) Per-IP only for unknown usernames, per-username for known ones.
C) Leave as is and add an admin-visible lockout notice plus an email-free unlock (an admin clears the bucket from the Settings page).

After I choose, implement it with tests (db.take_token and db.reset_bucket exist; reuse them): a locked username does not block a different username from another IP, 6 failures from one IP across usernames are limited, successful sign-ins still reset only that user's bucket, and the generic error message does not reveal which limit fired. Never log passwords or full IPs. Run pytest -q.
```
