"""CLAUDE.md: SQL lives in db.py (and, from prompt 3, the dbcore/ package) only. PostgreSQL prompt 2.

Fails when a module outside them holds an SQL statement in a string, or imports sqlite3. Tests are exempt (they
probe the database on purpose), and so is the one-off ETL tool the owner approved (D7, tools/sqlite_to_pg.py).

KNOWN_DEBT is today's list of offenders. It must match exactly: a new offender fails, and so does a cleared one that
is still listed, so the list only ever shrinks. Prompt 3 empties it.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXEMPT_DIRS = {".venv", "venv", "tests", "dbcore", "__pycache__", ".git", "node_modules", "data", "backups"}
EXEMPT_FILES = {"db.py", "tools/sqlite_to_pg.py"}

# Statement shapes, uppercase as the codebase writes SQL, so prose ("update the settings") does not match.
SQL = re.compile(r"\bSELECT\b[\s\S]+?\bFROM\b|\bINSERT\s+(?:OR\s+[A-Z]+\s+)?INTO\b|\bUPDATE\s+\w+\s+SET\b|"
                 r"\bDELETE\s+FROM\b|\bCREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX|TRIGGER|VIEW)\b|\bPRAGMA\s+\w+|"
                 r"\bALTER\s+TABLE\b|\bDROP\s+(?:TABLE|INDEX|TRIGGER)\b")

KNOWN_DEBT = {  # cleared by prompt 3 (db.DBError / db.IntegrityError / db.OperationalError replace these)
    ("app_settings.py", "imports sqlite3"),
    ("staff.py", "imports sqlite3"),
    ("pages/admin.py", "imports sqlite3"),
    ("pages/feedback.py", "imports sqlite3"),
    ("pages/lessons.py", "imports sqlite3"),
    ("pages/review.py", "imports sqlite3"),
    ("pages/translations.py", "imports sqlite3"),
}


def _modules():
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT)
        if set(rel.parts[:-1]) & EXEMPT_DIRS or rel.as_posix() in EXEMPT_FILES:
            continue
        yield rel.as_posix(), path


def offences(rel, source):
    found = set()
    for node in ast.walk(ast.parse(source, filename=rel)):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "sqlite3" for a in node.names):
            found.add((rel, "imports sqlite3"))
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "sqlite3":
            found.add((rel, "imports sqlite3"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL.search(node.value):
            found.add((rel, "SQL in a string: " + SQL.search(node.value).group(0)[:40]))
    return found


def test_no_sql_outside_db():
    found = set()
    for rel, path in _modules():
        found |= offences(rel, path.read_text(encoding="utf-8"))
    new = sorted(found - KNOWN_DEBT)
    cleared = sorted(KNOWN_DEBT - found)
    assert not new, f"SQL or sqlite3 outside db.py/dbcore/: {new}. Move it into db.py."
    assert not cleared, f"cleared debt still listed in KNOWN_DEBT, remove it: {cleared}"


def test_the_detector_sees_what_it_should():
    assert offences("x.py", "import sqlite3\n") == {("x.py", "imports sqlite3")}
    assert offences("x.py", "from sqlite3 import Row\n") == {("x.py", "imports sqlite3")}
    assert offences("x.py", 'q = "SELECT id FROM conversations WHERE id = ?"\n')
    assert offences("x.py", 'q = ("INSERT OR IGNORE INTO t (a) "\n     "VALUES (?)")\n')
    assert offences("x.py", 'q = "UPDATE lessons SET status = ?"\n')
    assert offences("x.py", 'q = "PRAGMA user_version"\n')
    # prose and lowercase do not count
    assert not offences("x.py", 'msg = "Select a category from the list, then update the settings."\n')
    assert not offences("x.py", 'msg = "Please delete from your notes."\n')
