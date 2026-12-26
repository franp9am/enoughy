import os
import sqlite3
from pathlib import Path

DB_PATH = Path(
    os.environ.get("ENOUGHY_DB") or Path(__file__).parent / "data" / "enoughy.sqlite"
)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS families (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS parents (
    id INTEGER PRIMARY KEY,
    login TEXT NOT NULL UNIQUE,
    family_id INTEGER NOT NULL REFERENCES families(id),
    password_hash TEXT NOT NULL  -- bcrypt
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,  -- the cookie's value
    parent_id INTEGER NOT NULL REFERENCES parents(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS children (
    id INTEGER PRIMARY KEY,
    family_id INTEGER NOT NULL REFERENCES families(id),
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    -- the key of the offline extra-time codes: 16 random bytes as hex, the
    -- same as in the install's secret.txt. NULL for a child from before it
    -- existed, until it is put here by hand from that file.
    secret TEXT,
    -- a parent's "Forgot administrator password": 'wanted' until a sync carries
    -- it to the monitor, then 'sent' until the next sync says whether the child
    -- is an administrator now: NULL again if so, 'failed' if not. Added by
    -- hand to the live database.
    make_admin TEXT,
    UNIQUE (family_id, name)
);
-- A setup code: the six digits the page shows when a child is added and
-- the parent types into the installer, which trades it for the child's
-- token and secret. A child has one at a time, a new one replaces it, and
-- it is deleted at the child's first sync. Codes are looked up by `code` alone,
-- so the pending ones are unique across families.
CREATE TABLE IF NOT EXISTS setup_codes (
    child_id INTEGER PRIMARY KEY REFERENCES children(id),
    code TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
-- A token a program of the parent's adds extra time with, at /api/extra-time.
-- A parent has at most one for a child, and none until they make it; a new
-- one replaces it, which is how one is revoked, and leaves the other
-- parents' alone. A grant made with it is by that parent.
CREATE TABLE IF NOT EXISTS api_tokens (
    child_id INTEGER NOT NULL REFERENCES children(id),
    parent_id INTEGER NOT NULL REFERENCES parents(id),
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (child_id, parent_id)
);
CREATE TABLE IF NOT EXISTS grants (
    id INTEGER PRIMARY KEY,
    child_id INTEGER NOT NULL REFERENCES children(id),
    granted_by INTEGER NOT NULL REFERENCES parents(id),
    seconds INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    acked_at TEXT
);
-- `settings` is every setting the parent wants in force, as JSON, never a
-- subset; the newest row for a child is the one that counts.
CREATE TABLE IF NOT EXISTS settings_changes (
    id INTEGER PRIMARY KEY,
    child_id INTEGER NOT NULL REFERENCES children(id),
    changed_by INTEGER NOT NULL REFERENCES parents(id),
    settings TEXT NOT NULL,
    created_at TEXT NOT NULL,
    -- NULL until the child answers, then 'taken' or 'refused'; a change is
    -- sent only while this is NULL
    outcome TEXT
);
CREATE TABLE IF NOT EXISTS status (
    child_id INTEGER NOT NULL REFERENCES children(id),
    date TEXT NOT NULL,
    time_spent_sec INTEGER NOT NULL,
    carryover_sec INTEGER NOT NULL DEFAULT 0,
    granted_sec INTEGER NOT NULL DEFAULT 0,
    remaining_sec INTEGER NOT NULL,
    last_tick TEXT,
    updated_at TEXT NOT NULL,
    reported_settings TEXT,
    -- NULL from a monitor too old to say; added by hand to the live database
    monitor_version TEXT,
    -- how far the child's clock is ahead of UTC; NULL and added the same way
    utc_offset_minutes INTEGER,
    -- whether the child's account is an administrator of its Windows; NULL
    -- from a monitor too old to say and from Linux, and added the same way
    child_is_admin INTEGER,
    PRIMARY KEY (child_id, date)
);
"""


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def create_schema() -> None:
    connection = connect()
    connection.executescript(SCHEMA)
    connection.commit()
    connection.close()
