# Eva: how to use the support assistant

Eva is a chat assistant for our tracking customers. She answers questions in Greek or English, explains the
tracking platform from its user manual, and opens support requests for the team to follow up.

## 1. Start Eva
1. Put the Anthropic API key in a file named `.env`. Copy `.env.example` and fill in `ANTHROPIC_API_KEY`.
2. Run `streamlit run app.py`.
3. Eva opens in your browser. Customers see a welcome card with four one-tap questions, or can type their own.

Staff sign in with their company account. An administrator sets up the sign-in once (README, "Staff sign-in")
and lists who may use the staff pages: `STAFF_EDITORS` (can change content and approve lessons) and `STAFF_VIEWERS`
(read-only) in `.env`. **Without the sign-in set up, the staff pages (`/admin`, `/audit`, `/feedback`) stay closed.**
You are signed out after 30 minutes without a click (`STAFF_IDLE_MINUTES`). Restart Eva after changing `.env`.

Staff pages are not linked from the customer chat. Open one by its address (for example
http://localhost:8501/admin), sign in, and use the links at the top of the page
(**Admin · Usage & audit · Feedback · Weekly review · Lessons**) to move between them.

## 2. Chatting with Eva (customer view)
- Pick **Ελληνικά** or **English** at the top right (Greek by default). The whole screen and Eva's answers use only that language. The choice is saved with the conversation.
- Tap a suggested question or type a message.
- While Eva is working, "Eva is typing…" shows (in the chosen language).
- **Questions she answers herself:**
  - logging in;
  - what an alert means;
  - how to do something on the platform (reports, alerts, geofences, users, drivers and more);
  - what to check when a device stops updating.
- **Problems that need a person:** faults, false alerts, battery drain, installs, removals, cancellations, billing or new services. Eva collects the details and opens a **support request**. She asks for:
  - the vehicle plate (one vehicle per request);
  - a short description;
  - the customer's name and phone number;
  - the best time to call.
- **Urgent cases:** if the customer asks for a person, reports a theft, or is upset, Eva opens an **urgent request** straight away.
- **After a request is opened:** a blue banner shows the request number (for example **REQ-12**) with the plate and phone number, and Eva tells the customer that a colleague will call.
- **New** (top right) starts a fresh conversation.
- **Sidebar** (the » arrow, top left):
  - **New chat** also starts a fresh conversation.
  - **History** reopens or deletes an earlier chat from this visit. A deleted chat disappears for the customer;
    staff can still read it on the audit page until it is purged after `RETENTION_DAYS`. Each customer sees only their own chats; a new browser session starts with an empty history.
  - **End chat** closes the current conversation.
- **Ratings:** customers can rate each answer and the whole conversation (thumbs up or down, with an optional comment).

Eva never asks for passwords or card numbers. She does not promise dates, prices or refunds, and she will not discuss other customers or competitors.

## 2b. Eva on your website (chat widget)
Eva can sit on any web page as a round chat button at the bottom right. After a few seconds a short greeting
appears beside it. A click opens a chat panel with Eva's name, an "Online" status and the normal chat inside.
Closing and reopening the panel keeps the conversation while the visitor stays on the page.

- **See it:** with Eva running, open http://localhost:8501/app/static/demo.html (a sample company page).
- **Add it to a site:** paste this line before `</body>`, with the address where Eva runs:

  ```html
  <script src="https://YOUR-EVA-HOST/app/static/eva-widget.js" defer
          data-lang="el" data-color="#2563EB" data-position="right"></script>
  ```

  Options: `data-lang` (`el` or `en`), `data-color`, `data-position` (`right` or `left`),
  `data-teaser="off"` to hide the greeting, `data-teaser-delay` (milliseconds).
- Inside the panel the layout is compact: language switch, **New**, the chat and the suggested questions.
  Chat history and the whole-chat rating are only on the full page (the panel's ↗ button opens it).

## 3. Handling requests (staff)
1. Open the staff page at `/feedback` (for example http://localhost:8501/feedback) and sign in.
   It is not linked from the customer chat.
2. Under **Support requests** you see every request:
   - number, type and urgency;
   - the customer's **real plate and phone number**, name and preferred call time;
   - language and a summary.
3. Call the customer and handle the request as usual.

The summary is written by Eva and has personal details removed (emails, VINs, extra numbers). Read the
conversation for context: the request lists its conversation number.

## 4. Making Eva better (staff)
On the same page:
- **Accuracy** shows the share of answers customers rated helpful.
- **To review** lists rated answers. Under each rating you see:
  - the AI model that wrote the answer and when (UTC);
  - the customer's IP address and browser (hover over the line for the full browser details);
  - the answer's tokens and estimated cost ("estimated" when the provider didn't report token counts);
  - **Why this model:** how Eva picked it. For example: the message was rated complex, so a capable model was
    needed; Claude Sonnet was cheaper than Gemini because its cache was warm; Haiku wasn't eligible (simple
    messages only); Ollama is off. If the first model failed and another took over, that is noted too.

  If an answer was wrong, write a short instruction in your own words, for example "We do not sell dashcams;
  pass the lead to Sales", and click **Propose lesson**. Do not paste the customer's text or any personal data:
  the page refuses both. A proposed lesson does not reach any customer yet.
- **Lessons** (the `/lessons` page) is where a lesson goes live:
  1. Pick the test case from the golden set that checks it, and click **Link case**.
  2. A **different** editor clicks **Approve**. You cannot approve your own lesson.
  3. Click **Activate**. Only a few lessons can be active at once (5 lessons, about 400 tokens). If the page
     refuses, retire one first.
  4. An active lesson stops reaching new conversations 90 days after activation. To keep it, propose it again.

  **Retire** takes a lesson out of new conversations. Chats that already started keep it. Retired lessons are
  kept, never deleted.

  Better still, **Promote to knowledge**. It copies the lesson into a draft knowledge item, which you then review
  and publish in Admin > Content. When a lesson and the knowledge disagree, Eva follows the knowledge.

## 5. Changing what Eva knows (Admin > Content)
Open `/admin` (for example http://localhost:8501/admin) and sign in. Viewers can read the content; only editors
can change it, and every saved version records who saved it.

If a save looks like an instruction to Eva rather than information (for example "ignore previous instructions",
a line starting `system:`, or a link to a website no other content mentions), Eva holds it back and shows what
looked wrong and exactly what changed. Knowledge should describe facts, not give Eva orders. If the text is
really fine, tick the acknowledgement and click **Save anyway**; otherwise click **Cancel** and rewrite it.

### Upload files (manuals, price lists, FAQs)
1. Open `/admin`, sign in as an editor, and stay on the **Content** tab.
2. In the **Upload files** box at the top, choose the category (for example Manuals or Products).
3. Drag in one or more files: `.md`, `.txt`, `.pdf` or `.docx` (Word).
4. Click **Import**. Each file becomes one draft item, named after the file. A green message lists what was imported.
5. Check the item: pick the category below the box and open it to read or fix the extracted text. Then submit,
   approve and publish it (see Edit content).

A scanned PDF holds only pictures of text, so nothing can be extracted: copy the text and use **Add item**
instead. Large files make every conversation's prompt bigger; the size is shown at the top of the page.

### Edit content
- **Content** tab: pick a category (General, FAQ, Manuals, Products, Examples, Guardrails, Escalation policy, or
  one you added). Each item opens to show its title and text (markdown).
  - **Save** stores a new **draft**. Eva does not see drafts.
  - **Submit for review**, then an editor clicks **Approve**. They can set a review date, an expiry date, the
    confidence (verified or unverified) and the source. If the two-person rule is on, the author cannot approve
    their own version. **Send back to draft** returns it to the author. **Retire this version** takes it out of Eva's
    knowledge straight away.
  - **Version history** shows earlier versions. **Restore this version** copies one back as a new draft, which then
    needs approval and publishing like any edit. This is how you roll back.
  - **Archive** takes an item out of Eva's knowledge straight away, without deleting it. **Restore** puts it back.
  - **Add item** creates a new draft from text you type or paste.
- **Publish** box (top of the page): lists what a publish would change. Type a reason and click **Publish** to send
  all approved versions to new conversations. The table below it shows who published what, when and why.
- **Categories** tab: add, rename, reorder or archive categories. A category with active items cannot be archived.
- **Expiry queue** tab: approved versions that have expired, expire soon, or are past their review date. An expired
  version leaves new conversations by itself. Re-verify it (new dates) or publish a new version.
- **Unverified** tab: versions marked unverified, for example text that still holds `[CONFIRM]`.
- The top of the page shows the size of Eva's published knowledge and a preview of exactly what she receives.

Published changes apply to **new** conversations. A conversation already open keeps the knowledge it started with.
The Guardrails and Escalation policy categories hold Eva's safety rules: the page warns if either is empty.

On first start the content is imported from the `knowledge/` folder. After that, edit it on this page; the
files are only used for a brand-new database.

Text marked `[CONFIRM: ...]` is not yet verified. Eva will not state it as fact, and customers never see the marker. Replace each one with the confirmed answer when you have it.

## 6. Usage, cost and conversation audit (staff)
Open `/audit` (for example http://localhost:8501/audit) and sign in.

- **Period (UTC):** the last 30 days by default. Pick any start and end date.
- **Estimated cost, Tokens, API calls** for the period.
- **Per model:** calls, input, output, cache read and cache write tokens, and estimated cost for each model
  (Claude, Gemini, Ollama). "Estimated rows" counts calls where the provider reported no token counts.
- **Cost per day:** a chart by model.
- **Download usage log (CSV):** every model call with its millisecond timestamp, conversation, model, tokens
  and cost, for accounting.
- **Conversations:** every chat started in the period, with start and end times, language, outcome, whether
  the customer deleted it, the customer's IP address and browser, models used, tokens and cost. Choose one
  under **Open a conversation** to read the whole transcript. Each message shows its time and the model that
  answered; each answer also shows the IP and browser, its tokens and cost, and **Why this model**. Tool
  calls (support requests) and screened messages are marked.

Costs are estimates at the prices set in `.env` and `config.py` when each call was made. Your provider's
invoice is the final figure. Customer details stay redacted here, as they are everywhere outside the
support request.

## 6b. Analytics and settings (Admin page)
**Analytics tab** (all staff): choose a period at the top (last 7, 30 or 90 days, or your own dates). The four
cards show conversations, confirmed resolved, handoff rate and cost per conversation, with the change against the
period just before. "low n" means too few chats to compare. Hover the ⓘ next to any number to see what it counts.
Below are charts for volume, outcomes, cost and models, and the knowledge Eva cites most.

**Settings tab** (administrators only; others can look): every adjustable setting, grouped (budgets, rate limits,
models, providers, ...). Hover the ⓘ for what a setting does, its default and the allowed range.
1. Change the value. If it is not allowed, a red message under the field says why and what to type instead.
2. Click **Review change**, check old → new, write a short reason, click **Apply**.
3. It works from the next customer message, no restart needed.

**Use .env value** undoes your change; **Revert a change** under History puts back an earlier value. API keys are
never shown again after saving (only their last four characters). Settings with a lock (who may sign in, privacy
safeguards, the database location) can only be changed by engineering in `.env`.

## 7. Good to know
- **Privacy:** phone numbers, plates, emails and VINs are hidden from the AI model. The real phone and plate are saved only in the support request, so staff can call back. Each conversation also records the customer's IP address and browser for staff (never sent to the AI); include this in your privacy notice. Conversations, with their IP and browser, are deleted after `RETENTION_DAYS` (90 by default).
- **After a restart:** Eva no longer knows numbers typed before the restart. If she needs one again, she asks the customer to retype it.
- **Messages Eva refuses:** off-topic messages and attempts to trick Eva get a short polite refusal.
- **Cost:** each answer is a paid API call, except answers from a local Ollama model. The knowledge and manual are cached for Claude, so repeat questions cost much less. Eva picks the cheapest model that can handle each message (see the README); the audit page shows what was spent.
