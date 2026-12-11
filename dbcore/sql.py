"""Placeholder translator for Postgres (DESIGN.md 1.6): shared SQL keeps SQLite's ? and :name."""
import re
from functools import lru_cache

# Quoted literals, quoted identifiers and comments keep their ? and :name; only their % is doubled.
_TOKEN = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|::|:([A-Za-z_]\w*)|\?|%")


@lru_cache(maxsize=None)
def to_pyformat(sql):
    """? -> %s, :name -> %(name)s; '::' casts and anything quoted or commented keep their ? and :.
    % -> %% everywhere, literals included: psycopg reads % in the whole text, quotes or not."""
    def swap(m):
        text = m.group(0)
        if m.group(1):
            return f"%({m.group(1)})s"
        return {"?": "%s", "::": "::"}.get(text, text.replace("%", "%%"))
    return _TOKEN.sub(swap, sql)
