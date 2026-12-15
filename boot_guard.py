"""The Streamlit process (chat + staff portal) must not be able to reach the database, even by mistake (API prompt 8).

Its data goes through store/ to the data API, which alone holds DB_PATH / DATABASE_URL. This module refuses to start the
app when a database variable is present in its environment:
- any DATABASE_*URL with a value (DATABASE_URL, DATABASE_MIGRATOR_URL, DATABASE_BACKUP_URL, DATABASE_ADMIN_URL, ...);
- DB_PATH with a value that names a file holding data (an empty or missing file is harmless: nothing can read it).
It reports variable NAMES only, never a value, a path or a URL.

Two places call it: `python -m boot_guard && streamlit run app.py` (the container command: the process never starts), and
app.py / staff.py at the top of every script run (a process started some other way stops on its first page view).
"""
import os
import sys
from pathlib import Path

EXIT_CONFIG = 78  # EX_CONFIG (sysexits.h): a configuration error, not a crash
MESSAGE = ("Eva app refuses to start: database settings are present in its environment ({names}). Only the data API "
           "process may hold them; give the app EVA_API_URL and its tokens instead (docs/api/RUNBOOK.md).")


def _has_data(path):
    try:
        return Path(path).is_file() and Path(path).stat().st_size > 0
    except OSError:  # unreadable: treat as present, the safe side
        return True


def _relevant(name):
    return name == "DB_PATH" or (name.startswith("DATABASE_") and name.endswith("URL"))


def offending_names(environ=None, secrets=None):
    """Sorted names of the database variables present in `environ` (default os.environ) or `secrets` (a name -> value
    mapping: Streamlit's top-level secrets, which it also exposes as environment variables)."""
    view = {**{k: v for k, v in (secrets or {}).items() if _relevant(k)},
            **{k: v for k, v in (os.environ if environ is None else environ).items() if _relevant(k)}}
    found = {name for name, value in view.items() if name != "DB_PATH" and str(value).strip()}
    db_path = str(view.get("DB_PATH", "")).strip()
    if db_path and _has_data(db_path):
        found.add("DB_PATH")
    return sorted(found)


def _streamlit_secrets():
    """The database-relevant top-level keys of .streamlit/secrets.toml. Read here, never printed."""
    try:
        import streamlit as st
        return {str(k): v for k, v in st.secrets.items() if _relevant(str(k)) and isinstance(v, str)}
    except Exception:  # noqa: BLE001  no secrets file, or not under Streamlit: nothing to add
        return {}


_EXIT = os._exit  # Streamlit catches SystemExit in a script run; the process itself must stop


def refuse_database_env(environ=None, exit=None, with_secrets=True):  # noqa: A002
    """Stop the process when offending_names() is not empty."""
    names = offending_names(environ, _streamlit_secrets() if with_secrets else None)
    if not names:
        return
    print(MESSAGE.format(names=", ".join(names)), file=sys.stderr, flush=True)
    (exit or _EXIT)(EXIT_CONFIG)


if __name__ == "__main__":
    import config  # noqa: F401  loads the same .env (or EVA_ENV_FILE) the app will
    refuse_database_env(exit=sys.exit, with_secrets=False)  # before Streamlit starts: its secrets are checked on first run
    print("boot_guard: no database settings in the app environment", flush=True)
