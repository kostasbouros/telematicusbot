"""Only db.py, dbcore/, eva_api/ and store/ may import db or dbcore (API prompt 3; docs/api/DESIGN.md 9.4).

Allowed for good: ops.py, tools/ and evals/ (decision D9: they run on the database host or against a throw-away database) and
tests/. KNOWN_DEBT listed the other importers while the app moved to store/; API prompt 8 emptied it and it stays empty.
The same places, and no others, may make their process a data process (store.mark_data_process / local_process /
direct): the one door from app modules back to db, which the chat and the portal must never open.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).parent.parent
FORBIDDEN = {"db", "dbcore"}
ALLOWED_FILES = {"db.py", "ops.py"}
ALLOWED_DIRS = ("dbcore/", "eva_api/", "store/", "tools/", "evals/", "tests/")
SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", "data", "reports", "static", "knowledge", ".vscode"}

KNOWN_DEBT = set()  # emptied by API prompt 8 (it held 19 modules at prompt 3); it may not grow again
DATA_PROCESS_DOORS = ("mark_data_process", "local_process", "direct")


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


def test_known_debt_is_empty_after_the_cutover():
    assert KNOWN_DEBT == set()
    assert offenders() == set()


def _opens_a_data_process(path):
    """store.<door>(...) or `from store import <door>` anywhere in the module."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    aliases = {a.asname or a.name for node in ast.walk(tree) if isinstance(node, ast.Import)
               for a in node.names if a.name == "store"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in DATA_PROCESS_DOORS and isinstance(node.value, ast.Name) \
                and node.value.id in aliases:
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "store" and any(a.name in DATA_PROCESS_DOORS for a in node.names):
            return True
    return False


def test_only_the_api_and_the_operator_tools_open_a_data_process():
    found = set()
    for path in ROOT.rglob("*.py"):
        relative = path.relative_to(ROOT).as_posix()
        if SKIP_DIRS & set(path.relative_to(ROOT).parts[:-1]) or relative in ALLOWED_FILES or relative.startswith(ALLOWED_DIRS):
            continue
        if _opens_a_data_process(path):
            found.add(relative)
    assert not found, f"only eva_api/, ops.py, tools/ and evals/ may use store.direct(): {sorted(found)}"


def test_the_door_scanner_sees_each_form(tmp_path):
    for index, source in enumerate(["import store\nwith store.direct():\n    pass\n", "import store\nstore.mark_data_process()",
                                    "from store import local_process",
                                    "import store as data_store\ndata_store.local_process()",
                                    "import store as db\nwith db.direct():\n    pass\n"]):
        path = tmp_path / f"d{index}.py"
        path.write_text(source, encoding="utf-8")
        assert _opens_a_data_process(path), source
    clean = tmp_path / "clean.py"
    clean.write_text("import store as db\ndb.settings_version()\n", encoding="utf-8")
    assert not _opens_a_data_process(clean)


def test_the_scanner_sees_every_import_form(tmp_path):
    for index, source in enumerate(["import db", "import dbcore.errors", "from db import connect", "from dbcore import x",
                                    "def f():\n    import db\n"]):
        path = tmp_path / f"m{index}.py"
        path.write_text(source, encoding="utf-8")
        assert _imports_db(path), source
    clean = tmp_path / "clean.py"
    clean.write_text("import store as db\nfrom store import x\nimport database_utils\n", encoding="utf-8")
    assert not _imports_db(clean)


def test_store_modules_never_call_a_db_function():
    """store/ may use db's exception classes and constants, but no db function: every call goes over HTTP (API prompt 8).
    store/__init__.py is the one exception: its direct() switch, which only a data process may enter."""
    import db
    calls = []
    for path in sorted((ROOT / "store").glob("*.py")):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "db":
                value = getattr(db, node.attr, None)
                if callable(value) and not isinstance(value, type):
                    calls.append(f"{path.name}:{node.lineno} db.{node.attr}")
    assert not calls, calls
