import sqlite3
from contextlib import closing
from pathlib import Path

from trading_system.domain.trading import RunMode
from trading_system.infrastructure.settings import Settings

SCHEMA_VERSION = 1


class StateError(RuntimeError):
    """A state database cannot be initialized for this run."""


def ensure_run_metadata(connection: sqlite3.Connection, path: Path, mode: RunMode) -> None:
    (version,) = connection.execute("PRAGMA user_version").fetchone()
    if version == 0:
        existing = connection.execute(
            "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone()
        if existing is not None:
            raise StateError(f"unrecognized state database: {path}")
        connection.execute("CREATE TABLE run_metadata (mode TEXT PRIMARY KEY NOT NULL)")
        connection.execute("INSERT INTO run_metadata (mode) VALUES (?)", (mode.value,))
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return

    if version != SCHEMA_VERSION:
        raise StateError(f"unsupported database schema {version}: {path}")
    modes = connection.execute("SELECT mode FROM run_metadata").fetchall()
    if [row[0] for row in modes] != [mode.value]:
        raise StateError(f"state database does not belong to {mode.value}: {path}")


def initialize_state(settings: Settings) -> None:
    path = settings.state_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        ensure_run_metadata(connection, path, settings.mode)
