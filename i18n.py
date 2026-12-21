"""Customer-facing text. The customer picks one language; nothing is shown in both.

TEXT and SUGGESTIONS are only the first-run defaults (like knowledge/*.md): ensure_default_ui_text() registers each key
in the database, approved. Staff translate on pages/translations.py; texts(lang) shows approved text only and falls
back to English line by line. A new key added here becomes translatable on the next start.
"""
import re

import config
import machine_translate
import products
import store as db

DEFAULT_LANGUAGE = "el"
STATUSES = ("pending", "under_review", "approved")
_PLACEHOLDER = re.compile(r"\{(\w*)\}")
_CODE = re.compile(r"[a-z]{2,3}")  # ISO 639-1/-2, also the page's lang attribute (A3)
_NAME_EN = re.compile(r"[A-Za-z][A-Za-z ]{1,29}")  # goes into the system prompt: letters and spaces only
_FIXED = ("el", "en")  # the default and the base language are never switched off

TEXT = {
    "el": {
        # [COUNSEL] placeholder wording (docs/OPEN_ITEMS.md): AI disclosure, Art. 50.
        "subtitle": "Telematix · Βοηθός τεχνητής νοημοσύνης, όχι άνθρωπος",
        "disclosure": ("Συνομιλείτε με το MatiX, ένα σύστημα τεχνητής νοημοσύνης και όχι με άνθρωπο. Οι απαντήσεις "
                       "δημιουργούνται αυτόματα και μπορεί να περιέχουν λάθη. Μπορείτε να ζητήσετε συνάδελφο "
                       "οποιαδήποτε στιγμή."),
        "disclosure_label": "Ενημέρωση: συνομιλία με τεχνητή νοημοσύνη",
        # [COUNSEL] placeholder wording (docs/OPEN_ITEMS.md): shown before any phone number is asked for.
        "privacy_notice": ("Το τηλέφωνο, το όνομα και η πινακίδα σας χρησιμοποιούνται μόνο για να σας καλέσει συνάδελφος "
                           "σχετικά με το αίτημά σας. Μπορείτε να ζητήσετε πρόσβαση στα δεδομένα σας ή διαγραφή τους "
                           "οποιαδήποτε στιγμή· πρώτα επαληθεύουμε την ταυτότητά σας."),
        "privacy_label": "Ενημέρωση: πώς χρησιμοποιούνται τα στοιχεία επικοινωνίας",
        "privacy_close": "Κλείσιμο ενημέρωσης",
        # Support form + feedback form. [CONFIRM] Greek wording, docs/OPEN_ITEMS.md
        "form_title": "Αίτημα επικοινωνίας με συνάδελφο",
        "form_name": "Ονοματεπώνυμο (προαιρετικό)",
        "form_phone": "Τηλέφωνο (υποχρεωτικό)",
        "form_email": "Email (προαιρετικό)",
        "form_plate": "Πινακίδα (προαιρετικό)",
        "form_message": "Πώς μπορούμε να βοηθήσουμε; (προαιρετικό)",
        "send_request": "Αποστολή αιτήματος",
        "form_phone_invalid": "Γράψτε έναν έγκυρο αριθμό τηλεφώνου, ώστε να σας καλέσει συνάδελφος.",
        "form_email_invalid": "Γράψτε μια έγκυρη διεύθυνση email, π.χ. onoma@example.com, ή αφήστε το πεδίο κενό.",
        "send_feedback": "Αποστολή σχολίων",
        "talk_to_person": "Μιλήστε με άνθρωπο",
        "talk_to_person_help": "Ανοίγει αίτημα για να σας καλέσει συνάδελφος, χωρίς τεχνητή νοημοσύνη.",
        "offer_human": "Δεν μπόρεσα να βρω απάντηση. Θέλετε να αναλάβει συνάδελφος; Πατήστε «Μιλήστε με άνθρωπο».",
        "handoff_no_phone": "Γράψτε το τηλέφωνό σας στη συνομιλία για να σας καλέσει συνάδελφος.",
        "new": "Νέα",
        "new_help": "Νέα συνομιλία",
        "new_chat": "Νέα συνομιλία",
        # Product-scoped chat (MVP). [CONFIRM] Greek wording, docs/OPEN_ITEMS.md
        "product_pick_title": "Για ποιο προϊόν θέλετε βοήθεια;",
        "product_pick_body": "Διαλέξτε το προϊόν σας, ώστε το MatiX να απαντά από τις σωστές οδηγίες.",
        "product_unsure": "Δεν είμαι σίγουρος/η",
        "product_pick_first": "Διαλέξτε πρώτα προϊόν. Η ερώτησή σας θα σταλεί αμέσως μετά.",
        "product_guess": "Φαίνεται ότι η ερώτηση αφορά το προϊόν {name}. Σωστά;",
        "product_guess_yes": "Ναι, {name}",
        "product_guess_no": "Επιλογή άλλου προϊόντος",
        "product_switch_offer": "Συνέχεια με {name}",
        "product_switch_help": "Ξεκινά νέα συνομιλία για το {name} με την τελευταία σας ερώτηση. Αυτή μένει στο Ιστορικό.",
        "product_moved_note": "Νέα συνομιλία για το {name}. Η τελευταία σας ερώτηση είναι έτοιμη να σταλεί.",
        "product_moved_ask": "Αποστολή: {question}",
        "product_current": "Προϊόν: {name}",
        "product_change": "Αλλαγή προϊόντος",
        "product_change_help": "Ξεκινά νέα συνομιλία για άλλο προϊόν. Η τρέχουσα μένει στο Ιστορικό.",
        "history": "Ιστορικό",
        "history_empty": "Οι συνομιλίες σας σε αυτή τη σύνδεση θα εμφανίζονται εδώ.",
        "remember_device": "Να θυμάται τις συνομιλίες μου σε αυτή τη συσκευή",  # F12
        "remember_help": "Μην το επιλέξετε σε κοινόχρηστο υπολογιστή. Οι συνομιλίες διατηρούνται έως {days} ημέρες.",
        "untitled": "Συνομιλία {id}",
        # [COUNSEL] wording (docs/OPEN_ITEMS.md, S2): a soft delete, not erasure.
        "delete_help": ("Αφαίρεση από αυτή τη λίστα. Δεν είναι οριστική διαγραφή: για διαγραφή των δεδομένων σας, "
                        "επικοινωνήστε με την υποστήριξη."),
        "rate_chat": "Πώς ήταν η συνομιλία;",
        "improve": "Τι να βελτιώσουμε;",
        "end_chat": "Τέλος συνομιλίας",
        # V2: asked at End chat. [CONFIRM] Greek wording, docs/OPEN_ITEMS.md.
        "solved_question": "Λύθηκε το θέμα σας;",
        "solved_yes": "Ναι",
        "solved_no": "Όχι",
        "solved_skip": "Παράλειψη",
        "input": "Γράψτε το μήνυμά σας",
        "input_too_long": "Χωράνε μόνο οι πρώτοι {max} χαρακτήρες. Στείλτε αυτό το κομμάτι και μετά επικολλήστε το υπόλοιπο.",  # F4
        # C08 image uploads. [CONFIRM] Greek wording; [COUNSEL] the notice: docs/OPEN_ITEMS.md
        "image_notice": "Μπορείτε να επισυνάψετε ένα στιγμιότυπο οθόνης με το σφάλμα. Μη στέλνετε φωτογραφίες "
                        "με πρόσωπα, πινακίδες ή έγγραφα.",
        "image_rejected": "Δεν μπορέσαμε να δεχτούμε αυτή την εικόνα. Στείλτε ένα στιγμιότυπο οθόνης ({types}) "
                          "έως {mb} MB.",
        "image_attached": "📎 (εικόνα)",
        "hero_title": "Γεια σας, είμαι το MatiX 👋",
        "hero_body": "Ρωτήστε με για τη συσκευή, την πλατφόρμα, τις ειδοποιήσεις ή τον λογαριασμό σας.",
        "try": "Δοκιμάστε:",
        "request_number": "Αριθμός αιτήματος",
        "plate": "Πινακίδα",
        "phone": "Τηλέφωνο",
        "colleague": "Ένας συνάδελφος θα επικοινωνήσει μαζί σας.",
        # C02 live takeover. [CONFIRM] Greek wording: docs/greek-review.md
        "live_open": "Ένας συνάδελφος μπορεί επίσης να συμμετάσχει εδώ, σε αυτή τη συνομιλία.",
        "live_held": "Ένας συνάδελφος βρίσκεται τώρα σε αυτή τη συνομιλία. Το MatiX δεν απαντά μέχρι να ολοκληρώσει.",
        "staff_label": "Συνάδελφος υποστήριξης",
        "reply_feedback": "Τι ήταν σωστό ή λάθος; (προαιρετικό)",
        "feedback_thanks": "Ευχαριστούμε, το σημειώσαμε.",
        "feedback_sent": "Ευχαριστούμε, το σχόλιό σας στάλθηκε.",  # F11
        "typing": "Το MatiX γράφει…",
        "replied": "Το MatiX απάντησε.",  # A1: screen-reader announcement only, never shown
        "delete": "Αφαίρεση",  # A2: the delete button's name for screen readers (hidden visually)
        "unavailable": "Το MatiX δεν είναι διαθέσιμο αυτή τη στιγμή. Δοκιμάστε ξανά σε λίγο.",
        # O2/O5. [CONFIRM] Greek wording: docs/OPEN_ITEMS.md
        "unavailable_saved": "Το MatiX δεν μπόρεσε να απαντήσει αυτή τη στιγμή. Το μήνυμά σας έχει αποθηκευτεί: "
                             "δοκιμάστε ξανά ή ζητήστε να μιλήσετε με έναν άνθρωπο.",
        "retry": "Δοκιμάστε ξανά",
        "partial_note": "Η απάντηση διακόπηκε.",
        "queued": "Πολλά αιτήματα αυτή τη στιγμή. Το μήνυμά σας είναι σε αναμονή…",
        # O3 budgets and limits. [CONFIRM] wording, Greek by a native speaker: docs/OPEN_ITEMS.md
        "rate_limited": "Λάβαμε πολλά μηνύματα σε λίγο χρόνο. Περιμένετε ένα λεπτό και δοκιμάστε ξανά.",
        "degraded": ("Το MatiX δεν είναι διαθέσιμο αυτή τη στιγμή. Το μήνυμά σας αποθηκεύτηκε και ανοίξαμε αίτημα "
                     "ώστε να σας απαντήσει συνάδελφος."),
        "conversation_cap": ("Αυτή η συνομιλία έφτασε το όριό της. Πατήστε «Μιλήστε με άνθρωπο» για να συνεχίσει "
                             "συνάδελφος, ή ξεκινήστε νέα συνομιλία."),
        "soft_cap_offer": "Αν προτιμάτε, μπορεί να συνεχίσει συνάδελφος: πατήστε «Μιλήστε με άνθρωπο».",
        "screened": "Συγγνώμη, μπορώ να βοηθήσω μόνο με θέματα υποστήριξης του συστήματος εντοπισμού.",
        # Privacy screen (audit, eval N18). [CONFIRM] police number 100; [COUNSEL] wording. Markers stay here.
        "third_party": ("Δεν μπορώ να δώσω τη θέση ή στοιχεία οχήματος που δεν ανήκει στον λογαριασμό σας. Μόνο ο "
                        "κάτοχος του λογαριασμού βλέπει τη θέση του στην πλατφόρμα. Αν πιστεύετε ότι πρόκειται για "
                        "έγκλημα, επικοινωνήστε με την αστυνομία στο 100."),
        # C1 canned replies (no model call). [CONFIRM] numbers 112, 100 and the crisis line; [COUNSEL] wording.
        # Markers stay in this comment, never in the text: the text is stored and replayed to the model.
        "safety_reply": ("Αν κινδυνεύετε ή υπάρχει τραυματίας, καλέστε αμέσως το 112. Για κλοπή ή απειλή, "
                         "επικοινωνήστε πρώτα με την Αστυνομία στο 100. Το Κέντρο Ασφαλείας (Secure Operations Center) "
                         "είναι διαθέσιμο 24/7 στο +30 210 2896380. Έχουμε διαβιβάσει το μήνυμά σας ως επείγον "
                         "σε συνάδελφο. Δεν μπορούμε να υποσχεθούμε εντοπισμό ή ανάκτηση του οχήματος. Μη γράφετε "
                         "την τοποθεσία σας σε αυτή τη συνομιλία."),
        "self_harm_reply": ("Λυπάμαι πολύ που νιώθετε έτσι. Αν κινδυνεύετε άμεσα, καλέστε το 112. Μπορείτε επίσης "
                            "να μιλήσετε ανώνυμα με τη Γραμμή Παρέμβασης για την Αυτοκτονία στο 1018. Ένας "
                            "συνάδελφος έχει ενημερωθεί."),
        "abuse_reply": ("Θέλω να σας βοηθήσω, αλλά δεν μπορώ να συνεχίσω με προσβλητική γλώσσα. Ένας συνάδελφος "
                        "θα επικοινωνήσει μαζί σας για το θέμα σας."),
        "fallback_reply": ("Συγγνώμη, δεν μπορώ να βοηθήσω με αυτό εδώ. Μπορώ να καταχωρήσω ένα αίτημα για να σας "
                           "καλέσει συνάδελφος."),
        "tool_limit_reply": ("Συγγνώμη, δεν μπόρεσα να ολοκληρώσω το αίτημα. Δοκιμάστε ξανά ή ζητήστε να σας καλέσει "
                             "συνάδελφος."),
    },
    "en": {
        "subtitle": "Telematix · AI assistant, not a person",
        "disclosure": ("You are chatting with MatiX, an artificial intelligence system, not a person. Replies are "
                       "generated automatically and may contain mistakes. You can ask for a colleague at any time."),
        "disclosure_label": "Notice: you are chatting with an AI",
        # [COUNSEL] placeholder wording (docs/OPEN_ITEMS.md): shown before any phone number is asked for.
        "privacy_notice": ("Your phone number, name and plate are used only so a colleague can call you back about your "
                           "request. You can ask for access to your data, or for it to be deleted, at any time; we "
                           "check who you are first."),
        "privacy_label": "Notice: how your contact details are used",
        "privacy_close": "Close this notice",
        # Support form + feedback form. [CONFIRM] wording, docs/OPEN_ITEMS.md
        "form_title": "Request a call from a colleague",
        "form_name": "Full name (optional)",
        "form_phone": "Phone (required)",
        "form_email": "Email (optional)",
        "form_plate": "Plate (optional)",
        "form_message": "How can we help? (optional)",
        "send_request": "Send request",
        "form_phone_invalid": "Enter a valid phone number so a colleague can call you.",
        "form_email_invalid": "Enter a valid email address such as name@example.com, or leave the field empty.",
        "send_feedback": "Send feedback",
        "talk_to_person": "Talk to a person",
        "talk_to_person_help": "Opens a request for a colleague to call you. No AI involved.",
        "offer_human": "I couldn't find an answer. Would you like a colleague to take over? Press “Talk to a person”.",
        "handoff_no_phone": "Type your phone number in the chat so a colleague can call you.",
        "new": "New",
        "new_help": "Start a new chat",
        "new_chat": "New chat",
        # Product-scoped chat (MVP)
        "product_pick_title": "Which product do you need help with?",
        "product_pick_body": "Pick your product so MatiX answers from the right guide.",
        "product_unsure": "I'm not sure",
        "product_pick_first": "Pick a product first. Your question is sent right after.",
        "product_guess": "This looks like a question about {name}. Is that right?",
        "product_guess_yes": "Yes, {name}",
        "product_guess_no": "Choose another product",
        "product_switch_offer": "Continue with {name}",
        "product_switch_help": "Starts a new chat about {name} with your last question. This one stays in History.",
        "product_moved_note": "New chat about {name}. Your last question is ready to send.",
        "product_moved_ask": "Send: {question}",
        "product_current": "Product: {name}",
        "product_change": "Change product",
        "product_change_help": "Starts a new chat for another product. This one stays in History.",
        "history": "History",
        "history_empty": "Your chats from this visit will appear here.",
        "remember_device": "Remember my chats on this device",  # F12
        "remember_help": "Don't tick this on a shared computer. Chats are kept for up to {days} days.",
        "untitled": "Conversation {id}",
        # [COUNSEL] wording (docs/OPEN_ITEMS.md, S2): a soft delete, not erasure.
        "delete_help": "Remove from this list. This does not erase your data: to have it erased, contact support.",
        "rate_chat": "How was this chat?",
        "improve": "What could be better?",
        "end_chat": "End chat",
        "solved_question": "Did MatiX solve your problem?",
        "solved_yes": "Yes",
        "solved_no": "No",
        "solved_skip": "Skip",
        "input": "Type your message",
        "input_too_long": "Only the first {max} characters fit. Send this part, then paste the rest.",  # F4
        "image_notice": "You can attach one screenshot of the error. Please don't send photos showing faces, "
                        "number plates or documents.",
        "image_rejected": "We couldn't accept that image. Please send a screenshot ({types}) up to {mb} MB.",
        "image_attached": "📎 (image)",
        "hero_title": "Hi, I'm MatiX 👋",
        "hero_body": "Ask me about your tracker, the platform, alerts or your account.",
        "try": "Try:",
        "request_number": "Request number",
        "plate": "Plate",
        "phone": "Phone",
        "colleague": "A colleague will contact you.",
        # C02 live takeover.
        "live_open": "A colleague may also join you here, in this chat.",
        "live_held": "A colleague is now in this chat. MatiX will not answer until they are done.",
        "staff_label": "Support colleague",
        "reply_feedback": "What was right or wrong? (optional)",
        "feedback_thanks": "Thanks, noted.",
        "feedback_sent": "Thanks, your comment was sent.",  # F11
        "typing": "MatiX is typing…",
        "replied": "MatiX replied.",  # A1: screen-reader announcement only, never shown
        "delete": "Remove",  # A2: the delete button's name for screen readers (hidden visually)
        "unavailable": "MatiX is unavailable right now. Please try again in a moment.",
        "unavailable_saved": "MatiX couldn't answer right now. Your message is saved: try again, or ask to talk "
                             "to a person.",
        "retry": "Try again",
        "partial_note": "The reply was interrupted.",
        "queued": "Busy right now. Your message is in the queue…",
        # O3 budgets and limits. [CONFIRM] wording: docs/OPEN_ITEMS.md
        "rate_limited": "We received a lot of messages in a short time. Please wait a minute and try again.",
        "degraded": ("MatiX isn't available right now. Your message is saved and we opened a request so a colleague "
                     "can answer you."),
        "conversation_cap": ("This conversation has reached its limit. Press “Talk to a person” for a colleague to "
                             "take over, or start a new conversation."),
        "soft_cap_offer": "If you prefer, a colleague can take over: press “Talk to a person”.",
        "screened": "Sorry, I can only help with support for our tracking service.",
        # Privacy screen (audit, eval N18). [CONFIRM] police number 100; [COUNSEL] wording. Markers stay here.
        "third_party": ("I can't share the location or details of a vehicle that isn't on your account. Only the "
                        "account holder can see where it is, in the platform. If you think a crime is involved, "
                        "contact the police on 100."),
        "safety_reply": ("If you are in danger or someone is hurt, call 112 now. For a theft or a threat, contact the "
                         "police first on 100. Our Secure Operations Center is open 24/7 on +30 210 2896380. We have passed "
                         "your message to a colleague as urgent. We cannot "
                         "promise to locate or recover the vehicle. Please do not share your location in this chat."),
        "self_harm_reply": ("I'm very sorry you feel this way. If you are in immediate danger, call 112. You can also "
                            "talk anonymously to the suicide prevention line on 1018. A colleague has been told."),
        "abuse_reply": ("I want to help, but I can't continue with abusive language. A colleague will contact you "
                        "about your issue."),
        "fallback_reply": "Sorry, I can't help with that here. I can open a request so a colleague calls you back.",
        "tool_limit_reply": "Sorry, I couldn't finish that request. Please try again or ask for a colleague to call you.",
    },
}

# One tap starts a conversation; the text is sent exactly as if the customer typed it.
SUGGESTIONS = {
    "el": [
        (":material/key:", "Ξέχασα τον κωδικό μου"),
        (":material/signal_disconnected:", "Η συσκευή δεν ενημερώνεται"),
        (":material/notifications:", "Πώς ρυθμίζω ειδοποιήσεις;"),
        (":material/support_agent:", "Θέλω να μιλήσω με άνθρωπο"),
    ],
    "en": [
        (":material/key:", "I forgot my password"),
        (":material/signal_disconnected:", "My device isn't updating"),
        (":material/notifications:", "How do I set up alerts?"),
        (":material/support_agent:", "I'd like to talk to a person"),
    ],
}
SUGGESTION_ICONS = [icon for icon, _ in SUGGESTIONS["en"]]


def defaults():
    """{key: {lang: text}}: the code's texts. Suggestions become keys suggest_1..4 (their icons stay in code)."""
    out = {key: {lang: TEXT[lang][key] for lang in TEXT if key in TEXT[lang]} for key in TEXT["en"]}
    for i in range(len(SUGGESTIONS["en"])):
        out[f"suggest_{i + 1}"] = {lang: SUGGESTIONS[lang][i][1] for lang in SUGGESTIONS}
    for product in products.ids():  # customer-facing product names: staff rename them on the Translations page
        out[products.name_key(product)] = {"en": products.default_name(product)}
    return out


def product_name(t, product):
    """The name customers see for a product id (t = texts(lang)); the id's default name before the key exists."""
    return t.get(products.name_key(product)) or products.default_name(product)


def ensure_default_ui_text():
    db.ensure_ui_strings(defaults())


def texts(lang):
    """Every key in `lang`: its approved text, else approved English, else the code's English.
    shortcut: two small SELECTs per call, cache by a version number if it ever shows in profiling."""
    t = {key: by_lang["en"] for key, by_lang in defaults().items()}
    t.update(db.ui_text("en"))
    if lang != "en":
        t.update(db.ui_text(lang))
    return t


def languages():
    """Codes customers may pick, default first."""
    return [row["code"] for row in db.ui_languages(enabled_only=True)]


def labels():
    return {row["code"]: row["label"] for row in db.ui_languages()}


def placeholders(text):
    return set(_PLACEHOLDER.findall(text))


# --- staff actions (pages/translations.py). Rights are checked here, so no page can skip them. -------------------

def can_review(actor):
    """Translation admins and settings admins: approve, edit English, manage languages, pre-translate."""
    return bool(actor) and actor.lower() in config.STAFF_TRANSLATION_ADMINS | config.STAFF_ADMINS


def can_translate(actor):
    if can_review(actor):
        return True
    try:  # the one resolver decides: the database once staff users exist, the env lists until then
        return bool(actor) and "translations:write" in db.resolve_access(actor.lower())[1]
    except Exception:
        return False  # fail closed


def _require(allowed, message):
    if not allowed:
        raise PermissionError(message)


def save(key, lang, text, actor, status="pending"):
    """A new revision of one line. Its {placeholders} must equal the live English ones (code fills them in)."""
    _require(can_translate(actor), "Only translators can save translations.")
    _require(lang != "en" or can_review(actor), "Only a translation admin edits the English text.")
    english = texts("en").get(key)
    text = (text or "").strip()
    if english is None:
        raise ValueError(f"Unknown text key “{key}”.")
    if not text:
        raise ValueError("Write the text first.")
    if placeholders(text) != placeholders(english):
        keep = ", ".join("{" + p + "}" for p in sorted(placeholders(english))) or "none"
        raise ValueError(f"Keep the placeholders exactly as in English ({keep}): the screen fills them in.")
    return db.add_ui_translation(key, lang, text, actor.lower(), status)


def set_status(revision_id, status, actor):
    """pending -> under_review (its author or an admin); pending/under_review -> approved, under_review -> pending
    (admins). Admins may approve their own lines (decided 2026-12-07)."""
    rev = db.ui_translation(revision_id)
    if rev is None or status not in STATUSES:
        raise ValueError("Pick a saved line and a valid status.")
    move = (rev["status"], status)
    if move == ("pending", "under_review"):
        _require(can_review(actor) or (can_translate(actor) and rev["actor"] == actor.lower()),
                 "Only the line's translator or a translation admin can send it for review.")
    elif move in (("pending", "approved"), ("under_review", "approved"), ("under_review", "pending")):
        _require(can_review(actor), "Only a translation admin can approve or send back a line.")
    else:
        raise ValueError(f"A line that is {rev['status'].replace('_', ' ')} cannot become {status.replace('_', ' ')}.")
    db.set_ui_translation_status(revision_id, status, actor.lower())


def add_language(code, label, name_en, actor):
    _require(can_review(actor), "Only a translation admin adds languages.")
    code, label, name_en = (code or "").strip().lower(), (label or "").strip(), (name_en or "").strip()
    if not _CODE.fullmatch(code):
        raise ValueError(f"Use the 2- or 3-letter ISO 639 code, e.g. de for German; you typed “{code}”.")
    if not label or len(label) > 30 or set(label) & set("<>&\"'"):
        raise ValueError("Write the language's own name (at most 30 characters), e.g. Deutsch.")
    if not _NAME_EN.fullmatch(name_en):
        raise ValueError("Write the English name in letters only, e.g. German. MatiX is told to reply in it.")
    db.add_ui_language(code, label, name_en, actor.lower())


def set_language_enabled(code, enabled, actor):
    _require(can_review(actor), "Only a translation admin switches languages on or off.")
    if code in _FIXED and not enabled:
        raise ValueError("Greek (the default) and English (the base text) always stay on.")
    db.set_ui_language_enabled(code, enabled)


def pretranslate(lang, keys, actor):
    """Machine-translate the missing or outdated lines among `keys` into `lang` as under_review revisions.
    Lines with an open (pending/under review) revision are skipped; a line that lost a {placeholder} or an emoji is
    left for a person. Returns (added, rejected keys)."""
    _require(can_review(actor), "Only a translation admin can pre-translate.")
    if lang == "en":
        raise ValueError("English is the base text: pick another language.")
    rows = {r["key"]: r for r in db.ui_translation_rows(lang)}
    todo = [k for k in keys if k in rows and (rows[k]["status"] == "missing" or
                                              (rows[k]["outdated"] and rows[k]["status"] == "approved"))]
    added, rejected = 0, []
    for start in range(0, len(todo), machine_translate.BATCH):
        batch = todo[start:start + machine_translate.BATCH]
        out = machine_translate.translate([rows[k]["english"] for k in batch], lang)  # raises: nothing of it added
        for key, text in zip(batch, out):
            text = text.strip()
            english = rows[key]["english"]
            if text and placeholders(text) == placeholders(english) and \
                    machine_translate.kept(text) == machine_translate.kept(english):
                db.add_ui_translation(key, lang, text, f"mt:google for {actor.lower()}", "under_review")
                added += 1
            else:
                rejected.append(key)
    return added, rejected
