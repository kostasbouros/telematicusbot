"""The support form's phone and email checks (contact_check.py): a phone with or without an international code, and
something that really looks like an email address."""
import pytest

import contact_check

GOOD_PHONES = [
    "6912345678", "691 234 5678", "691-234-5678", "691.234.5678",       # Greek mobile, no country code
    "2101234567", "210 123 4567", "(210) 123 4567", "210/1234567",       # Greek landline
    "+30 691 234 5678", "+306912345678", "+30-691-234-5678",             # with the + country code
    "0030 691 234 5678", "00306912345678",                               # with the 00 prefix
    "+44 20 7946 0958", "+1 (415) 555-2671", "+357 99 123456",           # other countries
    "1234567", "  +30 691 234 5678  ",                                   # shortest allowed; spaces around
]
BAD_PHONES = [
    "", "   ", "call me", "maria@example.com", "123456",                 # not a number, an email, too short
    "6912345678 ext 4", "69123abc78", "+",                               # letters, a lone plus
    "++306912345678", "30+6912345678", "+30+6912345678",                 # the plus only once, only first
    "(210 1234567", "210) 1234567", "()()()1234567",                     # unbalanced or empty brackets
    "0000000000", "1111111111", "+00 000 000 0000",                      # no real digits
    "1234567890123456",                                                  # 16 digits: longer than any phone
    "+30 691 234 5678 +30 691 234 5679", "691--234--5678",               # two numbers; doubled separators
]


@pytest.mark.parametrize("phone", GOOD_PHONES)
def test_phone_numbers_with_or_without_an_international_code_pass(phone):
    assert contact_check.valid_phone(phone), phone


@pytest.mark.parametrize("phone", BAD_PHONES)
def test_things_that_are_not_phone_numbers_fail(phone):
    assert not contact_check.valid_phone(phone), phone


GOOD_EMAILS = ["maria@example.com", "maria.k@example.co.uk", "maria+eva@example.com", "m_k-1@sub.example.gr",
               "ΜΑΡΙΑ@example.gr", "maria@παράδειγμα.gr", "a@b.io"]
BAD_EMAILS = ["", "maria", "maria@", "@example.com", "maria@example", "maria@example.", "maria@.com",
              "maria@@example.com", "ma ria@example.com", "maria@exa mple.com", "maria..k@example.com",
              ".maria@example.com", "maria.@example.com", "maria@-example.com", "maria@example..com",
              "maria@example.c", "maria@example.com,joe@example.com", "<maria@example.com>",
              "x" * 121 + "@example.com", "maria@" + "a" * 64 + ".com"]


@pytest.mark.parametrize("email", GOOD_EMAILS)
def test_real_looking_emails_pass(email):
    assert contact_check.valid_email(email), email


@pytest.mark.parametrize("email", BAD_EMAILS)
def test_things_that_are_not_emails_fail(email):
    assert not contact_check.valid_email(email), email
