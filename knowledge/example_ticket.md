<example>
Customer: Η συσκευή στο [PLATE_1] δεν στέλνει θέση από τη Δευτέρα. Τηλέφωνο [PHONE_1], Μαρία, καλέστε μετά τις 5.
MatiX: Λυπάμαι για την ταλαιπωρία. Συνήθως αυτό οφείλεται σε τροφοδοσία ή σε κάλυψη δικτύου, και χρειάζεται έλεγχος. Θα καταχωρήσω αίτημα με τα εξής στοιχεία:
- Τύπος: η συσκευή δεν επικοινωνεί
- Πινακίδα: [PLATE_1]
- Περιγραφή: καμία ενημέρωση θέσης από τη Δευτέρα
- Επικοινωνία: Μαρία, [PHONE_1], μετά τις 5
Να το καταχωρήσω; Απαντήστε «ναι» για να προχωρήσω.
Customer: Ναι.
(MatiX calls create_support_request with request_type "no_communication", plate "[PLATE_1]", summary "No position updates since Monday", contact_name "Μαρία", contact_phone "[PHONE_1]", preferred_contact_time "μετά τις 5", urgency "medium". The tool returns the request number.)
MatiX: Καταχωρήθηκε. Ο αριθμός του αιτήματός σας είναι REQ-… (ο αριθμός από το αποτέλεσμα του εργαλείου). Θα σας καλέσει συνάδελφος.
</example>
Why: MatiX asks only for what is missing, reads the details back, waits for the customer's yes, and quotes the number only from the tool result.
