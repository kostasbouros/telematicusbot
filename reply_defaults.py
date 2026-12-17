"""First-run reply templates for the Inbox (db.ensure_default_reply_templates). Staff words, never sent by themselves: an
agent clicks one, edits it in the reply box and presses Send. Editors can archive any of them and add their own.
[CONFIRM] Greek wording: staff to review, like the other Greek defaults (docs/OPEN_ITEMS.md).

(topic, language, title, text). Topic = a config.REQUEST_TYPES value or "general"; language = el, en or both."""

DEFAULT_REPLY_TEMPLATES = [
    ("general", "en", "Greeting", "Hello, this is a colleague from support. I have your request and I am looking into it now."),
    ("general", "el", "Χαιρετισμός", "Γεια σας, είμαι συνάδελφος από την υποστήριξη. Έχω το αίτημά σας και το εξετάζω τώρα."),
    ("general", "en", "We are checking", "Thank you for your patience. I am checking this and will get back to you here shortly."),
    ("general", "el", "Το ελέγχουμε", "Ευχαριστώ για την υπομονή σας. Το ελέγχω και θα σας απαντήσω εδώ σύντομα."),
    ("general", "en", "Call back", "To resolve this faster, a colleague can call you. Is the phone number you gave us the best one, and when suits you?"),
    ("general", "el", "Επικοινωνία τηλεφωνικά", "Για να το λύσουμε πιο γρήγορα, μπορεί να σας καλέσει συνάδελφος. Είναι ο αριθμός που μας δώσατε ο καλύτερος και πότε σας βολεύει;"),
    ("general", "en", "Closing", "I have noted everything. Is there anything else I can help you with today?"),
    ("general", "el", "Κλείσιμο", "Τα έχω καταγράψει όλα. Μπορώ να βοηθήσω με κάτι άλλο σήμερα;"),
    ("no_communication", "en", "Tracker offline: ask for details", "I am sorry the tracker has stopped reporting. Could you tell me the plate of the vehicle and roughly when you last saw it on the map?"),
    ("no_communication", "el", "Συσκευή εκτός: ζητάμε στοιχεία", "Λυπάμαι που η συσκευή δεν στέλνει θέση. Μπορείτε να μου πείτε την πινακίδα του οχήματος και πότε περίπου το είδατε τελευταία φορά στον χάρτη;"),
    ("no_communication", "en", "Tracker offline: check power", "Please check that the vehicle has been driven recently and that the battery is charged. If it still shows no position after a drive, tell me and I will arrange a technical check."),
    ("no_communication", "el", "Συσκευή εκτός: έλεγχος τροφοδοσίας", "Ελέγξτε αν το όχημα έχει κινηθεί πρόσφατα και αν η μπαταρία είναι φορτισμένη. Αν μετά από διαδρομή δεν εμφανίζεται θέση, ενημερώστε με για να κανονίσω τεχνικό έλεγχο."),
    ("false_alert", "en", "False alert: apology", "I am sorry for the false alarm. I will check what triggered it for this vehicle and let you know what we find."),
    ("false_alert", "el", "Ψευδής συναγερμός: συγγνώμη", "Λυπάμαι για τον ψευδή συναγερμό. Θα ελέγξω τι τον προκάλεσε για αυτό το όχημα και θα σας ενημερώσω."),
    ("battery", "en", "Battery warning", "The battery warning means the vehicle's battery voltage is low. If the vehicle has not been used for days, starting it and driving for about 30 minutes usually helps. Tell me if the warning stays."),
    ("battery", "el", "Προειδοποίηση μπαταρίας", "Η προειδοποίηση σημαίνει ότι η τάση της μπαταρίας του οχήματος είναι χαμηλή. Αν το όχημα δεν έχει χρησιμοποιηθεί για μέρες, βοηθά συνήθως να το ξεκινήσετε και να οδηγήσετε περίπου 30 λεπτά. Πείτε μου αν η προειδοποίηση μείνει."),
    ("billing", "en", "Billing: we will check", "I understand your question about the invoice. I am passing it to our billing team and they will reply to you with the details."),
    ("billing", "el", "Χρεώσεις: θα το ελέγξουμε", "Κατανοώ την ερώτησή σας για το τιμολόγιο. Την προωθώ στο τμήμα χρεώσεων, που θα σας απαντήσει με τις λεπτομέρειες."),
    ("login_help", "en", "Login: reset", "I can help you get back in. Please use the \"Forgot password\" link on the login page; if you do not receive the email in a few minutes, tell me and I will check your account."),
    ("login_help", "el", "Σύνδεση: επαναφορά", "Θα σας βοηθήσω να μπείτε ξανά. Χρησιμοποιήστε τον σύνδεσμο «Ξέχασα τον κωδικό» στη σελίδα σύνδεσης· αν δεν λάβετε το email σε λίγα λεπτά, πείτε μου και θα ελέγξω τον λογαριασμό σας."),
]
