"""Advisory lock keys (docs/postgres/DESIGN.md 7.3). Postgres takes pg_advisory_[xact_]lock(EVA_CLASSID, key), so
other software in the same database cannot collide with Eva's keys. Take several in ascending order."""
EVA_CLASSID = 0x45564100  # "EVA\0"
K_MIGRATE = 1   # session lock, migration runner
K_SEED = 2      # import_content, ensure_ui_strings, default items
K_PUBLISH = 3   # publish, _publish
K_LESSONS = 4   # activate_lesson
K_SETTINGS = 5  # set_setting
K_ETL = 6       # session lock, tools/sqlite_to_pg.py (one ETL at a time)
