# Eva: how to use the support assistant

Eva is a chat assistant for our tracking customers. She answers questions in Greek or English, explains the
tracking platform from its user manual, and opens support requests for the team to follow up.

## 1. Start Eva
1. Put the Anthropic API key in a file named `.env`. Copy `.env.example` and fill in `ANTHROPIC_API_KEY`.
2. Run `streamlit run app.py`.
3. Eva opens in your browser.

To use the staff page, also set `STAFF_PASSWORD` in `.env`.

## 2. Chatting with Eva (customer view)
- Type a message in Greek or English. Eva answers in the same language.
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
- **Sidebar:**
  - **New chat** starts a fresh conversation.
  - **Past conversations** reopens or deletes an earlier one.
  - **End chat** closes the current conversation.
- **Ratings:** customers can rate each answer and the whole conversation (thumbs up or down, with an optional comment).

Eva never asks for passwords or card numbers. She does not promise dates, prices or refunds, and she will not discuss other customers or competitors.

## 3. Handling requests (staff)
1. Open the **feedback** page from the sidebar and enter the staff password.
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

## 5. Changing what Eva knows
Eva's knowledge lives in the `knowledge/` folder as plain text:

| File | What it holds |
|---|---|
| `faq.md` | Answers to common questions |
| `platform_manual.md` | The 3Dtracking platform user manual |
| `guardrails.md` | Rules Eva must follow |
| `tools_and_escalation.md` | When to open a request |
| `examples.md` | Sample conversations |

Edit a file and restart the app; no code changes are needed.

Text marked `[CONFIRM: ...]` is not yet verified. Eva will not state it as fact, and customers never see the marker. Replace each one with the confirmed answer when you have it.

## 6. Good to know
- **Privacy:** phone numbers, plates, emails and VINs are hidden from the AI model. The real phone and plate are saved only in the support request, so staff can call back. Conversations are deleted after `RETENTION_DAYS` (90 by default).
- **After a restart:** Eva no longer knows numbers typed before the restart. If she needs one again, she asks the customer to retype it.
- **Messages Eva refuses:** off-topic messages and attempts to trick Eva get a short polite refusal.
- **Cost:** each answer is a paid API call. The knowledge and manual are cached, so repeat questions cost much less.
