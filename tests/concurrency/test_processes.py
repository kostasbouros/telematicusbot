"""PostgreSQL prompt 6: rules that span app instances (DESIGN 7 rows 20, 25, 26). PROCS processes start the app
together on the same database, once per round; each round gets its own database. Row 24 (schema built once) is
tests/test_pg_migrations.py::test_parallel_start_applies_each_migration_once."""
import pytest

import config
import db
import dbcore
import i18n
import prompts
from tests.conftest import BACKEND
from tests.support.race import ROUNDS, in_processes, start_worker

PROCS = 4


@pytest.fixture
def targets(request, tmp_path, monkeypatch):
    """make(prepare) -> a new database, migrated, with prepare() run in it; yields (make, use)."""
    made, server = [], request.getfixturevalue("pg_server") if BACKEND == "postgres" else None

    def use(target):
        dbcore.close_all()
        monkeypatch.setattr(config, "DATABASE_URL", target[0])
        monkeypatch.setattr(config, "DB_PATH", target[1])

    def make(prepare):
        if server:
            name, url = server.clone(request.getfixturevalue("pg_template"))
            made.append(name)
            target = (url, "")
        else:
            target = ("", str(tmp_path / f"r{len(made)}.db"))
            made.append(target[1])
        use(target)
        db.init_db()
        prepare()
        return target
    yield make, use
    dbcore.close_all()
    for name in made if server else ():
        server.drop(name)


def _upgrade_from_older_defaults():
    """A database first started by an older release: each category is missing its newest default item."""
    db.import_content([(category, [(t, prompts._default_body(f)) for t, f in items[:-1]])
                       for category, items in prompts.DEFAULT_CONTENT])


@pytest.mark.parametrize("prepare", [lambda: None, _upgrade_from_older_defaults], ids=["first_start", "upgrade"])
def test_processes_start_together(targets, prepare):
    """Rows 25 (defaults imported once), 26 (each default item once per category) and 20 (UI strings once)."""
    make, use = targets
    dbs = [make(prepare) for _ in range(ROUNDS)]
    in_processes(start_worker, (dbs,), PROCS)  # a duplicate UI key or category would raise in a worker
    expected = sorted((c, t) for c, items in prompts.DEFAULT_CONTENT for t, _ in items)
    for target in dbs:
        use(target)
        names = {c["id"]: c["name"] for c in db.list_categories()}
        titles = sorted((names[cid], i["title"]) for cid in names for i in db.list_items(cid))
        assert titles == expected  # each default exactly once
        assert len(db.list_publications()) == 1  # one import, one publish
        assert sorted(db.ui_text("en")) == sorted(i18n.defaults())
