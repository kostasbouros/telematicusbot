"""API prompt 8: the Streamlit process refuses to start with a database variable in its environment. Names only, never values."""
import subprocess
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import boot_guard

ROOT = Path(__file__).parent.parent
SECRET_URL = "postgresql://eva_app:hunter2@db.internal.example/eva"


def test_no_database_variable_is_fine(tmp_path):
    assert boot_guard.offending_names({"EVA_API_URL": "http://127.0.0.1:8000", "EVA_API_TOKEN": "t"}) == []
    assert boot_guard.offending_names({"DATABASE_URL": "", "DATABASE_MIGRATOR_URL": "  "}) == []  # empty = unset (config)
    assert boot_guard.offending_names({"DB_PATH": str(tmp_path / "missing.db")}) == []
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert boot_guard.offending_names({"DB_PATH": str(empty)}) == []  # nothing to read in it
    assert boot_guard.offending_names({"DATABASE_URL_TEST": SECRET_URL}) == []  # a test-only name, not a DATABASE_*URL


def test_every_database_url_and_a_db_path_with_data_are_refused(tmp_path):
    data = tmp_path / "eva.db"
    data.write_bytes(b"SQLite format 3\x00 synthetic")
    environ = {name: SECRET_URL for name in ("DATABASE_URL", "DATABASE_MIGRATOR_URL", "DATABASE_BACKUP_URL",
                                             "DATABASE_ADMIN_URL")} | {"DB_PATH": str(data)}
    assert boot_guard.offending_names(environ) == sorted(environ)


def test_streamlit_secrets_count_too():
    assert boot_guard.offending_names({}, {"DATABASE_URL": SECRET_URL, "OTHER": "x"}) == ["DATABASE_URL"]


def test_refusal_names_the_variables_and_never_a_value(tmp_path, capsys):
    data = tmp_path / "eva.db"
    data.write_bytes(b"synthetic")
    codes = []
    boot_guard.refuse_database_env({"DATABASE_URL": SECRET_URL, "DB_PATH": str(data)}, exit=codes.append,
                                   with_secrets=False)
    assert codes == [boot_guard.EXIT_CONFIG]
    err = capsys.readouterr().err
    assert "DATABASE_URL" in err and "DB_PATH" in err
    assert "hunter2" not in err and "db.internal" not in err and str(tmp_path) not in err


def test_nothing_happens_without_a_database_variable(capsys):
    codes = []
    boot_guard.refuse_database_env({"EVA_API_URL": "http://127.0.0.1:8000"}, exit=codes.append, with_secrets=False)
    assert codes == [] and capsys.readouterr().err == ""


def _run_cli(env_extra, tmp_path):
    import os
    env = {k: v for k, v in os.environ.items() if not boot_guard._relevant(k)} | env_extra
    env["EVA_ENV_FILE"] = str(tmp_path / "none.env")  # never the developer's .env
    return subprocess.run([sys.executable, "-m", "boot_guard"], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=60)


def test_the_container_pre_check_exits_non_zero_before_streamlit_starts(tmp_path):
    refused = _run_cli({"DATABASE_URL": SECRET_URL}, tmp_path)
    assert refused.returncode == boot_guard.EXIT_CONFIG
    assert "DATABASE_URL" in refused.stderr and "hunter2" not in refused.stderr + refused.stdout
    allowed = _run_cli({}, tmp_path)
    assert allowed.returncode == 0


class Stopped(Exception):
    """Stands in for os._exit: the script must not go on past the guard."""


def _stop(stopped):
    def fake_exit(code):
        stopped.append(code)
        raise Stopped(code)
    return fake_exit


def test_the_app_script_stops_the_process_on_its_first_run(monkeypatch):
    stopped = []
    monkeypatch.setattr(boot_guard, "_EXIT", _stop(stopped))
    monkeypatch.setenv("DATABASE_URL", SECRET_URL)
    at = AppTest.from_file(str(ROOT / "app.py")).run(timeout=30)
    assert stopped == [boot_guard.EXIT_CONFIG]
    assert at.exception and not at.chat_input  # nothing after the guard ran: no chat was drawn


def test_a_staff_page_opened_first_stops_it_too(monkeypatch):
    import staff
    stopped = []
    monkeypatch.setattr(boot_guard, "_EXIT", _stop(stopped))
    monkeypatch.setenv("DATABASE_URL", SECRET_URL)
    with pytest.raises(Stopped):
        staff.boot_guard.refuse_database_env(with_secrets=False)
    assert stopped == [boot_guard.EXIT_CONFIG]
    assert "boot_guard.refuse_database_env()" in (ROOT / "staff.py").read_text(encoding="utf-8")


def test_the_image_runs_the_pre_check_before_streamlit():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python -m boot_guard && exec streamlit run app.py" in dockerfile
