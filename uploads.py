"""Text from files staff upload on the Content admin page (.md, .txt, .pdf, .docx)."""
import io
from pathlib import Path

TYPES = ["md", "txt", "pdf", "docx"]


def extract_text(name, data):
    """Uploaded file -> its text. Raises ValueError with a message for staff when there is no usable text."""
    suffix = Path(name).suffix.lower()
    if suffix in (".md", ".txt"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError(f"{name}: save the file as UTF-8 text and upload it again.") from None
    elif suffix == ".pdf":
        from pypdf import PdfReader
        try:
            text = "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        except Exception as exc:  # pypdf raises several error types for damaged or encrypted files
            raise ValueError(f"{name}: could not read the PDF ({exc}).") from None
    elif suffix == ".docx":
        import docx
        try:
            document = docx.Document(io.BytesIO(data))
        except Exception as exc:
            raise ValueError(f"{name}: could not read the Word file ({exc}).") from None
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for table in document.tables for row in table.rows]
        text = "\n\n".join([p.text for p in document.paragraphs if p.text.strip()] + rows)
    else:
        raise ValueError(f"{name}: upload a .md, .txt, .pdf or .docx file.")
    if not text.strip():
        raise ValueError(f"{name}: no text found (a scanned PDF has only images; paste its text instead).")
    return text.strip()
