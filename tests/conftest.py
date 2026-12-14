import os
from urllib.parse import quote
from uuid import uuid4

import pytest

from relay.db import Database
from relay.setup import add_account, seed


@pytest.fixture(params=["sqlite", "postgresql"])
def database(request, tmp_path):
    if request.param == "sqlite":
        db = Database(f"sqlite:///{tmp_path / 'relay.db'}")
        db.initialize()
        seed(db)
        yield db
        return

    import psycopg
    from psycopg import sql

    dsn = os.getenv("RELAY_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set RELAY_TEST_DATABASE_URL for the PostgreSQL integration tests.")
    schema = "relay_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            separator = "&" if "?" in dsn else "?"
            db = Database(dsn + separator + "options=" + quote(f"-csearch_path={schema}"))
            db.initialize()
            for account_id, email, name, role, approved, area in (
                ("donor-demo", "shop@demo.local", "Market Street Bakery", "donor", 1, "Central"),
                ("charity-first", "first@demo.local", "Central Community Pantry", "charity", 1, "Central"),
                ("charity-second", "second@demo.local", "Riverside Food Network", "charity", 1, "Riverside"),
                ("charity-review", "pending@demo.local", "Newtown Community Centre", "charity", 0, "Central"),
                ("admin-demo", "admin@demo.local", "Network administrator", "admin", 1, "Central"),
            ):
                add_account(db, email, "RelayDemo2026!", name, role, approved, area, "bakery,pantry", 50, account_id)
            yield db
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
