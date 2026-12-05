"""Customer-facing text. The customer picks one language; nothing is shown in both."""

LANGUAGE_LABELS = {"el": "Ελληνικά", "en": "English"}

TEXT = {
    "el": {
        "subtitle": "Telematix · Ψηφιακή βοηθός υποστήριξης",
        "new": "Νέα",
        "new_help": "Νέα συνομιλία",
        "new_chat": "Νέα συνομιλία",
        "history": "Ιστορικό",
        "history_empty": "Οι συνομιλίες σας σε αυτή τη σύνδεση θα εμφανίζονται εδώ.",
        "untitled": "Συνομιλία {id}",
        "delete_help": "Διαγραφή συνομιλίας",
        "rate_chat": "Πώς ήταν η συνομιλία;",
        "improve": "Τι να βελτιώσουμε;",
        "end_chat": "Τέλος συνομιλίας",
        "input": "Γράψτε το μήνυμά σας",
        "hero_title": "Γεια σας, είμαι η Eva 👋",
        "hero_body": "Ρωτήστε με για τη συσκευή, την πλατφόρμα, τις ειδοποιήσεις ή τον λογαριασμό σας.",
        "try": "Δοκιμάστε:",
        "request_number": "Αριθμός αιτήματος",
        "plate": "Πινακίδα",
        "phone": "Τηλέφωνο",
        "colleague": "Ένας συνάδελφος θα επικοινωνήσει μαζί σας.",
        "reply_feedback": "Τι ήταν σωστό ή λάθος; (προαιρετικό)",
        "typing": "Η Eva γράφει…",
        "unavailable": "Η Eva δεν είναι διαθέσιμη αυτή τη στιγμή. Δοκιμάστε ξανά σε λίγο.",
        "screened": "Συγγνώμη, μπορώ να βοηθήσω μόνο με θέματα υποστήριξης του συστήματος εντοπισμού.",
    },
    "en": {
        "subtitle": "Telematix · Virtual support assistant",
        "new": "New",
        "new_help": "Start a new chat",
        "new_chat": "New chat",
        "history": "History",
        "history_empty": "Your chats from this visit will appear here.",
        "untitled": "Conversation {id}",
        "delete_help": "Delete this conversation",
        "rate_chat": "How was this chat?",
        "improve": "What could be better?",
        "end_chat": "End chat",
        "input": "Type your message",
        "hero_title": "Hi, I'm Eva 👋",
        "hero_body": "Ask me about your tracker, the platform, alerts or your account.",
        "try": "Try:",
        "request_number": "Request number",
        "plate": "Plate",
        "phone": "Phone",
        "colleague": "A colleague will contact you.",
        "reply_feedback": "What was right or wrong? (optional)",
        "typing": "Eva is typing…",
        "unavailable": "Eva is unavailable right now. Please try again in a moment.",
        "screened": "Sorry, I can only help with support for our tracking service.",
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
