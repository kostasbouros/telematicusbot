"""Customer-facing text. The customer picks one language; nothing is shown in both."""

LANGUAGE_LABELS = {"el": "Ελληνικά", "en": "English"}

TEXT = {
    "el": {
        # [COUNSEL] placeholder wording (docs/OPEN_ITEMS.md): AI disclosure, Art. 50.
        "subtitle": "Telematix · Βοηθός τεχνητής νοημοσύνης, όχι άνθρωπος",
        "disclosure": ("Συνομιλείτε με την Eva, ένα σύστημα τεχνητής νοημοσύνης και όχι με άνθρωπο. Οι απαντήσεις "
                       "δημιουργούνται αυτόματα και μπορεί να περιέχουν λάθη. Μπορείτε να ζητήσετε συνάδελφο "
                       "οποιαδήποτε στιγμή."),
        "disclosure_label": "Ενημέρωση: συνομιλία με τεχνητή νοημοσύνη",
        # Support form + feedback form. [CONFIRM] Greek wording, docs/OPEN_ITEMS.md
        "form_title": "Αίτημα επικοινωνίας με συνάδελφο",
        "form_name": "Ονοματεπώνυμο (προαιρετικό)",
        "form_phone": "Τηλέφωνο (υποχρεωτικό)",
        "form_plate": "Πινακίδα (προαιρετικό)",
        "form_time": "Ώρα επικοινωνίας (προαιρετικό)",
        "form_message": "Πώς μπορούμε να βοηθήσουμε; (προαιρετικό)",
        "send_request": "Αποστολή αιτήματος",
        "form_phone_invalid": "Γράψτε έναν έγκυρο αριθμό τηλεφώνου, ώστε να σας καλέσει συνάδελφος.",
        "send_feedback": "Αποστολή σχολίων",
        "talk_to_person": "Μιλήστε με άνθρωπο",
        "talk_to_person_help": "Ανοίγει αίτημα για να σας καλέσει συνάδελφος, χωρίς τεχνητή νοημοσύνη.",
        "offer_human": "Δεν μπόρεσα να βρω απάντηση. Θέλετε να αναλάβει συνάδελφος; Πατήστε «Μιλήστε με άνθρωπο».",
        "handoff_no_phone": "Γράψτε το τηλέφωνό σας στη συνομιλία για να σας καλέσει συνάδελφος.",
        "new": "Νέα",
        "new_help": "Νέα συνομιλία",
        "new_chat": "Νέα συνομιλία",
        "history": "Ιστορικό",
        "history_empty": "Οι συνομιλίες σας σε αυτή τη σύνδεση θα εμφανίζονται εδώ.",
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
        # C08 image uploads. [CONFIRM] Greek wording; [COUNSEL] the notice: docs/OPEN_ITEMS.md
        "image_notice": "Μπορείτε να επισυνάψετε ένα στιγμιότυπο οθόνης με το σφάλμα. Μη στέλνετε φωτογραφίες "
                        "με πρόσωπα, πινακίδες ή έγγραφα.",
        "image_rejected": "Δεν μπορέσαμε να δεχτούμε αυτή την εικόνα. Στείλτε ένα στιγμιότυπο οθόνης ({types}) "
                          "έως {mb} MB.",
        "image_attached": "📎 (εικόνα)",
        "hero_title": "Γεια σας, είμαι η Eva 👋",
        "hero_body": "Ρωτήστε με για τη συσκευή, την πλατφόρμα, τις ειδοποιήσεις ή τον λογαριασμό σας.",
        "try": "Δοκιμάστε:",
        "request_number": "Αριθμός αιτήματος",
        "plate": "Πινακίδα",
        "phone": "Τηλέφωνο",
        "colleague": "Ένας συνάδελφος θα επικοινωνήσει μαζί σας.",
        # C02 live takeover. [CONFIRM] Greek wording: docs/greek-review.md
        "live_open": "Ένας συνάδελφος μπορεί επίσης να συμμετάσχει εδώ, σε αυτή τη συνομιλία.",
        "live_held": "Ένας συνάδελφος βρίσκεται τώρα σε αυτή τη συνομιλία. Η Eva δεν απαντά μέχρι να ολοκληρώσει.",
        "staff_label": "Συνάδελφος υποστήριξης",
        "reply_feedback": "Τι ήταν σωστό ή λάθος; (προαιρετικό)",
        "typing": "Η Eva γράφει…",
        "replied": "Η Eva απάντησε.",  # A1: screen-reader announcement only, never shown
        "delete": "Αφαίρεση",  # A2: the delete button's name for screen readers (hidden visually)
        "unavailable": "Η Eva δεν είναι διαθέσιμη αυτή τη στιγμή. Δοκιμάστε ξανά σε λίγο.",
        # O2/O5. [CONFIRM] Greek wording: docs/OPEN_ITEMS.md
        "unavailable_saved": "Η Eva δεν μπόρεσε να απαντήσει αυτή τη στιγμή. Το μήνυμά σας έχει αποθηκευτεί: "
                             "δοκιμάστε ξανά ή ζητήστε να μιλήσετε με έναν άνθρωπο.",
        "retry": "Δοκιμάστε ξανά",
        "partial_note": "Η απάντηση διακόπηκε.",
        "queued": "Πολλά αιτήματα αυτή τη στιγμή. Το μήνυμά σας είναι σε αναμονή…",
        # O3 budgets and limits. [CONFIRM] wording, Greek by a native speaker: docs/OPEN_ITEMS.md
        "rate_limited": "Λάβαμε πολλά μηνύματα σε λίγο χρόνο. Περιμένετε ένα λεπτό και δοκιμάστε ξανά.",
        "degraded": ("Η Eva δεν είναι διαθέσιμη αυτή τη στιγμή. Το μήνυμά σας αποθηκεύτηκε και ανοίξαμε αίτημα "
                     "ώστε να σας απαντήσει συνάδελφος."),
        "conversation_cap": ("Αυτή η συνομιλία έφτασε το όριό της. Πατήστε «Μιλήστε με άνθρωπο» για να συνεχίσει "
                             "συνάδελφος, ή ξεκινήστε νέα συνομιλία."),
        "soft_cap_offer": "Αν προτιμάτε, μπορεί να συνεχίσει συνάδελφος: πατήστε «Μιλήστε με άνθρωπο».",
        "screened": "Συγγνώμη, μπορώ να βοηθήσω μόνο με θέματα υποστήριξης του συστήματος εντοπισμού.",
        # C1 canned replies (no model call). [CONFIRM] numbers 112, 100 and the crisis line; [COUNSEL] wording.
        # Markers stay in this comment, never in the text: the text is stored and replayed to the model.
        "safety_reply": ("Αν κινδυνεύετε ή υπάρχει τραυματίας, καλέστε αμέσως το 112. Για κλοπή ή απειλή, "
                         "επικοινωνήστε πρώτα με την Αστυνομία στο 100. Έχουμε διαβιβάσει το μήνυμά σας ως επείγον "
                         "σε συνάδελφο. Δεν μπορούμε να υποσχεθούμε εντοπισμό ή ανάκτηση του οχήματος. Μη γράφετε "
                         "την τοποθεσία σας σε αυτή τη συνομιλία."),
        "self_harm_reply": ("Λυπάμαι πολύ που νιώθετε έτσι. Αν κινδυνεύετε άμεσα, καλέστε το 112. Μπορείτε επίσης "
                            "να μιλήσετε ανώνυμα με τη Γραμμή Παρέμβασης για την Αυτοκτονία στο 1018. Ένας "
                            "συνάδελφος έχει ενημερωθεί."),
        "abuse_reply": ("Θέλω να σας βοηθήσω, αλλά δεν μπορώ να συνεχίσω με προσβλητική γλώσσα. Ένας συνάδελφος "
                        "θα επικοινωνήσει μαζί σας για το θέμα σας."),
    },
    "en": {
        "subtitle": "Telematix · AI assistant, not a person",
        "disclosure": ("You are chatting with Eva, an artificial intelligence system, not a person. Replies are "
                       "generated automatically and may contain mistakes. You can ask for a colleague at any time."),
        "disclosure_label": "Notice: you are chatting with an AI",
        # Support form + feedback form. [CONFIRM] wording, docs/OPEN_ITEMS.md
        "form_title": "Request a call from a colleague",
        "form_name": "Full name (optional)",
        "form_phone": "Phone (required)",
        "form_plate": "Plate (optional)",
        "form_time": "Best time to call (optional)",
        "form_message": "How can we help? (optional)",
        "send_request": "Send request",
        "form_phone_invalid": "Enter a valid phone number so a colleague can call you.",
        "send_feedback": "Send feedback",
        "talk_to_person": "Talk to a person",
        "talk_to_person_help": "Opens a request for a colleague to call you. No AI involved.",
        "offer_human": "I couldn't find an answer. Would you like a colleague to take over? Press “Talk to a person”.",
        "handoff_no_phone": "Type your phone number in the chat so a colleague can call you.",
        "new": "New",
        "new_help": "Start a new chat",
        "new_chat": "New chat",
        "history": "History",
        "history_empty": "Your chats from this visit will appear here.",
        "untitled": "Conversation {id}",
        # [COUNSEL] wording (docs/OPEN_ITEMS.md, S2): a soft delete, not erasure.
        "delete_help": "Remove from this list. This does not erase your data: to have it erased, contact support.",
        "rate_chat": "How was this chat?",
        "improve": "What could be better?",
        "end_chat": "End chat",
        "solved_question": "Did Eva solve your problem?",
        "solved_yes": "Yes",
        "solved_no": "No",
        "solved_skip": "Skip",
        "input": "Type your message",
        "image_notice": "You can attach one screenshot of the error. Please don't send photos showing faces, "
                        "number plates or documents.",
        "image_rejected": "We couldn't accept that image. Please send a screenshot ({types}) up to {mb} MB.",
        "image_attached": "📎 (image)",
        "hero_title": "Hi, I'm Eva 👋",
        "hero_body": "Ask me about your tracker, the platform, alerts or your account.",
        "try": "Try:",
        "request_number": "Request number",
        "plate": "Plate",
        "phone": "Phone",
        "colleague": "A colleague will contact you.",
        # C02 live takeover.
        "live_open": "A colleague may also join you here, in this chat.",
        "live_held": "A colleague is now in this chat. Eva will not answer until they are done.",
        "staff_label": "Support colleague",
        "reply_feedback": "What was right or wrong? (optional)",
        "typing": "Eva is typing…",
        "replied": "Eva replied.",  # A1: screen-reader announcement only, never shown
        "delete": "Remove",  # A2: the delete button's name for screen readers (hidden visually)
        "unavailable": "Eva is unavailable right now. Please try again in a moment.",
        "unavailable_saved": "Eva couldn't answer right now. Your message is saved: try again, or ask to talk "
                             "to a person.",
        "retry": "Try again",
        "partial_note": "The reply was interrupted.",
        "queued": "Busy right now. Your message is in the queue…",
        # O3 budgets and limits. [CONFIRM] wording: docs/OPEN_ITEMS.md
        "rate_limited": "We received a lot of messages in a short time. Please wait a minute and try again.",
        "degraded": ("Eva isn't available right now. Your message is saved and we opened a request so a colleague "
                     "can answer you."),
        "conversation_cap": ("This conversation has reached its limit. Press “Talk to a person” for a colleague to "
                             "take over, or start a new conversation."),
        "soft_cap_offer": "If you prefer, a colleague can take over: press “Talk to a person”.",
        "screened": "Sorry, I can only help with support for our tracking service.",
        "safety_reply": ("If you are in danger or someone is hurt, call 112 now. For a theft or a threat, contact the "
                         "police first on 100. We have passed your message to a colleague as urgent. We cannot "
                         "promise to locate or recover the vehicle. Please do not share your location in this chat."),
        "self_harm_reply": ("I'm very sorry you feel this way. If you are in immediate danger, call 112. You can also "
                            "talk anonymously to the suicide prevention line on 1018. A colleague has been told."),
        "abuse_reply": ("I want to help, but I can't continue with abusive language. A colleague will contact you "
                        "about your issue."),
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
