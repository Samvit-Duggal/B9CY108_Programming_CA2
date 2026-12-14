
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Database:
    def __init__(self, url=None):
        self.url = url or os.getenv("DATABASE_URL", "sqlite:///instance/relay.db")
        self.postgres = self.url.startswith(("postgresql://", "postgres://"))
        if not self.postgres and not self.url.startswith("sqlite:///"):
            raise ValueError("Use a PostgreSQL URL or sqlite:///path.")

    def connect(self):
        if self.postgres:
            import psycopg
            from psycopg.rows import dict_row

            return psycopg.connect(self.url, row_factory=dict_row)
        path = Path(self.url.removeprefix("sqlite:///"))
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def execute(self, connection, query, parameters=()):
        if self.postgres:
            query = query.replace("?", "%s")
        return connection.execute(query, parameters)

    @contextmanager
    def transaction(self, write=False):
        connection = self.connect()
        try:
            if write:
                if self.postgres:
                    # Serialise assignments and acceptance across API and workers.
                    connection.execute("SELECT id FROM transition_lock WHERE id = 1 FOR UPDATE")
                else:
                    connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        with self.transaction() as connection:
            if self.postgres:
                connection.execute(schema)
            else:
                connection.executescript(schema)
                connection.execute("PRAGMA journal_mode = WAL").fetchone()
