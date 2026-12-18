"""Evaluation 2026-12-18 #4: which language a customer message is in, decided in code (no model). Greek script and
Greeklish are Greek; typo-ridden English is English; a message with no clear signal returns None (keep the previous
language): very short replies, numbers, plates, request ids, urls, product names, gibberish."""
import pytest

import language


@pytest.mark.parametrize("text, expected", [
    ("hw do i instal teh trakcer in my car", "en"),               # typos, still plainly English
    ("What products do you have?", "en"),
    ("Is the tracker waterproof?", "en"),
    ("tracker not reporting", "en"),                              # three words, one clear English word, no Greek signal
    ("my ρούτερ is not working", "en"),                           # an embedded Greek word does not decide
    ("Το G4S Mobility app δεν ανοίγει", "el"),                    # embedded terms do not decide
    ("Mobility app δεν ανοίγει", "el"),
    ("τι προϊόντα έχετε", "el"),
    ("Μπορείτε να με βοηθήσετε με τον πλοηγό;", "el"),
    ("kalimera, to gps mou den douleuei", "el"),                  # Greeklish is Greek
    ("den mou erxontai ta alerts", "el"),
    ("ναι ευχαριστώ", "el"),
])
def test_detects_the_language_when_the_signal_is_clear(text, expected):
    assert language.detect(text) == expected


@pytest.mark.parametrize("text", [
    "", "   ", "ok", "yes", "Yes!", "ναι", "οκ", "ok thanks", "yes please",   # very short replies keep the language
    "6912345678", "123", "ΙΚΧ-1234", "IKX1234", "REQ-A2SN7K", "https://example.com/a/b", "name@example.com",
    "asdfghjkl", "Mobility", "G4S WithU", "GPS LED",                          # gibberish, product names, acronyms
])
def test_no_clear_signal_returns_none(text):
    assert language.detect(text) is None


@pytest.mark.parametrize("text, expected", [
    ("answer in Greek please", "el"),
    ("Please reply in English", "en"),
    ("can you speak English?", "en"),
    ("in English please", "en"),
    ("απάντησε στα ελληνικά", "el"),
    ("Μπορείς να μιλάς αγγλικά;", "en"),
    ("γράψε μου στα Αγγλικά", "en"),
])
def test_an_explicit_request_for_a_language(text, expected):
    assert language.requested(text) == expected


@pytest.mark.parametrize("text", [
    "what is greek yoghurt", "I live in Greece", "translate this to English", "my tracker stopped", "", "ελληνικά"])
def test_no_request_in_ordinary_text(text):
    assert language.requested(text) is None
