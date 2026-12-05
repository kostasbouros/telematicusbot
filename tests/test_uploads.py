import io

import docx
import pytest

from uploads import extract_text


def test_text_files():
    assert extract_text("faq.md", "﻿# FAQ\nΓεια".encode("utf-8")) == "# FAQ\nΓεια"
    assert extract_text("notes.TXT", b"  hello  ") == "hello"


def test_docx_paragraphs_and_tables():
    document = docx.Document()
    document.add_paragraph("Tracker X1")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Battery", "8 hours"
    buffer = io.BytesIO()
    document.save(buffer)
    assert extract_text("products.docx", buffer.getvalue()) == "Tracker X1\n\nBattery | 8 hours"


@pytest.mark.parametrize("name, data, message", [
    ("latin.txt", "caf\xe9".encode("latin-1"), "UTF-8"),
    ("empty.md", b"   ", "no text found"),
    ("broken.pdf", b"not a pdf", "could not read the PDF"),
    ("sheet.xlsx", b"x", "upload a .md"),
])
def test_errors_are_readable(name, data, message):
    with pytest.raises(ValueError, match=message):
        extract_text(name, data)
