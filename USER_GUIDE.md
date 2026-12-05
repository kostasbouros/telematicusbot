# Eva: how to use the support assistant

Eva is a chat assistant for our tracking customers. She answers questions in Greek or English, explains the
tracking platform from its user manual, and opens support requests for the team to follow up.

## 1. Start Eva
1. Put the Anthropic API key in a file named `.env`. Copy `.env.example` and fill in `ANTHROPIC_API_KEY`.
2. Run `streamlit run app.py`.
3. Eva opens in your browser. Customers see a welcome card with four one-tap questions, or can type their own.

To use the staff pages, also set `STAFF_PASSWORD` in `.env`.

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
  - **History** reopens or deletes an earlier chat from this visit. Each customer sees only their own chats; a new browser session starts with an empty history.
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
1. Open the staff page at `/feedback` (for example http://localhost:8501/feedback) and enter the staff password.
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
- **To review** lists rated answers. If an answer was wrong, write a short instruction, for example "We do not sell dashcams; pass the lead to Sales", and click **Approve as lesson**. Every new conversation follows approved lessons.
- **Active lessons** lets you retire a lesson that is no longer right.

## 5. Changing what Eva knows (Content admin)
Open `/admin` (for example http://localhost:8501/admin) and enter the staff password.

- **Content** tab: pick a category (General, FAQ, Manuals, Products, Examples, Guardrails, Escalation policy, or
  one you added). Each item opens to show its title and text (markdown).
  - **Save** stores a new version. **Version history** shows earlier versions; **Restore this version** brings one back.
  - **Archive** takes an item out of Eva's knowledge without deleting it; **Restore** puts it back.
  - **Add item** creates a new one: type the text, or upload a `.md` or `.txt` file.
- **Categories** tab: add, rename, reorder or archive categories. A category with active items cannot be archived.
- The top of the page shows the size of Eva's knowledge and a preview of exactly what she receives.

Changes apply to **new** conversations; a conversation already open keeps the knowledge it started with.
The Guardrails and Escalation policy categories hold Eva's safety rules: the page warns if either is empty.

On first start the content is imported from the `knowledge/` folder. After that, edit it on this page; the
files are only used for a brand-new database.

Text marked `[CONFIRM: ...]` is not yet verified. Eva will not state it as fact, and customers never see the marker. Replace each one with the confirmed answer when you have it.

## 6. Good to know
- **Privacy:** phone numbers, plates, emails and VINs are hidden from the AI model. The real phone and plate are saved only in the support request, so staff can call back. Conversations are deleted after `RETENTION_DAYS` (90 by default).
- **After a restart:** Eva no longer knows numbers typed before the restart. If she needs one again, she asks the customer to retype it.
- **Messages Eva refuses:** off-topic messages and attempts to trick Eva get a short polite refusal.
- **Cost:** each answer is a paid API call. The knowledge and manual are cached, so repeat questions cost much less.
