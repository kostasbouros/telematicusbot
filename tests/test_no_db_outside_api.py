"""Only db.py, dbcore/, eva_api/ and store/ may import db or dbcore (API prompt 3; docs/api/DESIGN.md 9.4).

Allowed for good: ops.py, tools/ and evals/ (decision D9: they run on the database host or against a throw-away database) and
tests/. Every other module that imports db or dbcore today is on KNOWN_DEBT. The list may only SHRINK: a module that stops
importing them must leave it (the test below fails until it does), and a new importer fails at once. Prompt 8 empties it.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).parent.parent
FORBIDDEN = {"db", "dbcore"}
ALLOWED_FILES = {"db.py", "ops.py"}
ALLOWED_DIRS = ("dbcore/", "eva_api/", "store/", "tools/", "evals/", "tests/")
SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", "data", "reports", "static", "knowledge", ".vscode"}

# Today's offenders (API prompt 3). Shrink only.
KNOWN_DEBT = {
    "analytics.py", "app_settings.py", "i18n.py", "kpi.py", "lesson_policy.py", "prompts.py", "staff.py", "staff_settings.py",
    "pages/admin.py", "pages/audit.py", "pages/feedback.py", "pages/inbox.py", "pages/lessons.py", "pages/review.py",
    "pages/translations.py",
}
KNOWN_DEBT_AT_PROMPT_3 = 19  # API prompt 4 moved app.py, chatbot.py, limits.py and escalation.py to store  # the ceiling: the set may not grow beyond what it was when it was created


def _imports_db(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] in FORBIDDEN for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").split(".")[0] in FORBIDDEN:
            return True
    return False


def offenders():
    found = set()
    for path in ROOT.rglob("*.py"):
        relative = path.relative_to(ROOT).as_posix()
        if SKIP_DIRS & set(path.relative_to(ROOT).parts[:-1]) or relative in ALLOWED_FILES or relative.startswith(ALLOWED_DIRS):
            continue
        if _imports_db(path):
            found.add(relative)
    return found


def test_no_new_module_imports_db_outside_the_api():
    new = offenders() - KNOWN_DEBT
    assert not new, f"import store instead of db (or add a route): {sorted(new)}"


def test_known_debt_only_shrinks():
    assert len(KNOWN_DEBT) <= KNOWN_DEBT_AT_PROMPT_3
    stale = KNOWN_DEBT - offenders()
    assert not stale, f"these no longer import db or dbcore: remove them from KNOWN_DEBT: {sorted(stale)}"


def test_the_scanner_sees_every_import_form(tmp_path):
    for index, source in enumerate(["import db", "import dbcore.errors", "from db import connect", "from dbcore import x",
                                    "def f():\n    import db\n"]):
        path = tmp_path / f"m{index}.py"
        path.write_text(source, encoding="utf-8")
        assert _imports_db(path), source
    clean = tmp_path / "clean.py"
    clean.write_text("import store as db\nfrom store import x\nimport database_utils\n", encoding="utf-8")
    assert not _imports_db(clean)
