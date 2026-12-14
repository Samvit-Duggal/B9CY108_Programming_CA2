import pytest

from relay.web import create_app
from test_workflow import Clock, SECRET, login, post


@pytest.mark.parametrize("kind", ["shop", "charity"])
def test_self_registration_requires_approval(database, kind):
    app = create_app(database, SECRET, Clock())
    client = app.test_client()
    email = "new@example.test"
    password = "NewUserDemo2026!"
    fields = dict(name="Partner", email=email, password=password, area="Central",
                  approved="1", role="admin", categories="bakery", capacity="12",
                  opens="09:00", closes="17:00")
    assert client.get("/signup/admin").status_code == 404
    assert client.get("/signup/" + kind).status_code == 200
    assert post(client, "/signup/" + kind, fields).status_code == 302
    assert post(client, "/signup/" + kind, dict(fields, password="Replacement123!")).status_code == 302
    assert post(client, "/login", dict(email=email, password=password)).status_code == 401
    with database.transaction() as connection:
        row = database.execute(connection, "SELECT * FROM accounts WHERE email = ?", (email,)).fetchone()
    assert row["approved"] == 0
    assert row["role"] == ("donor" if kind == "shop" else "charity")
    admin = login(app, "admin@demo.local")
    assert post(admin, "/accounts/" + row["id"] + "/approve").status_code == 302
    assert post(client, "/login", dict(email=email, password=password)).status_code == 302
