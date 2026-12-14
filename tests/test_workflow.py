import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from relay.service import Relay, RuleError, pickup_code
from relay.setup import add_account
from relay.web import create_app


SECRET = "integration-only-secret-used-for-local-testing"
PASSWORD = "RelayDemo2026!"
START = int(datetime(2026, 1, 15, 12, tzinfo=UTC).timestamp())


class Clock:
    now = START

    def __call__(self):
        return self.now


def post(client, path, data=None, **kwargs):
    with client.session_transaction() as session:
        token = session["csrf"]
    return client.post(path, data={"csrf": token, **(data or {})}, **kwargs)


def login(app, email):
    client = app.test_client()
    assert client.get("/login").status_code == 200
    response = post(client, "/login", {"email": email, "password": PASSWORD})
    assert response.status_code == 302
    assert client.get("/").status_code == 200
    return client


def listings(client):
    return client.get("/api/v1/donations").json["donations"]


def test_shared_listing_and_one_time_pickup(database):
    clock = Clock()
    app = create_app(database, SECRET, clock)
    worker = Relay(database, SECRET, clock)
    donor = login(app, "shop@demo.local")
    first = login(app, "first@demo.local")
    second = login(app, "second@demo.local")
    data = {
        "title": "Packaged bread", "category": "bakery", "units": "8",
        "starts": "2026-01-15T12:00", "ends": "2026-01-15T13:00",
        "details": "Use the side door", "confirmed": "yes",
    }
    assert post(donor, "/donations", data).status_code == 302
    donation_id = listings(donor)[0]["id"]
    assert listings(donor)[0]["state"] == "queued"
    assert worker.tick() == 1
    assert listings(donor)[0]["state"] == "offered"
    first_page = first.get("/").data
    assert b"Packaged bread" in first_page
    assert b"Use the side door" not in first_page
    assert b"Packaged bread" in second.get("/").data
    clock.now += 601
    assert worker.tick() == 0
    claim = f"/donations/{donation_id}/claim"
    assert b"Offer accepted" in post(second, claim, follow_redirects=True).data
    assert b"Riverside Food Network" in donor.get("/").data
    assert b"Packaged bread" not in first.get("/").data
    assert b"was claimed" in post(first, claim, follow_redirects=True).data
    accepted_page = second.get("/").data
    assert b"Use the side door" in accepted_page
    code = re.search(rb"<code>([A-F0-9]{12})</code>", accepted_page)[1].decode()
    path = f"/donations/{donation_id}/collect"
    assert b"incorrect" in post(donor, path, {"code": "BANANA", "units": "7"}, follow_redirects=True).data
    assert b"Collection recorded" in post(donor, path, {"code": code, "units": "7"}, follow_redirects=True).data
    assert b"unavailable" in post(donor, path, {"code": code, "units": "7"}, follow_redirects=True).data
    assert listings(donor)[0]["collected_units"] == 7
    assert b"Packaged bread,bakery,8,7,collected" in donor.get("/reports/donations.csv").data


def test_role_approval_csrf_and_tenant_isolation(database):
    app = create_app(database, SECRET, Clock())
    stranger = app.test_client()
    assert stranger.get("/api/v1/donations").status_code == 401
    assert stranger.post("/login").status_code == 400
    pending = app.test_client()
    pending.get("/login")
    assert post(pending, "/login", {"email": "pending@demo.local", "password": PASSWORD}).status_code == 401
    charity = login(app, "first@demo.local")
    assert charity.get("/api/v1/donations").status_code == 403
    assert post(charity, "/accounts/charity-review/approve").status_code == 403
    admin = login(app, "admin@demo.local")
    assert post(admin, "/accounts/charity-review/approve").status_code == 302
    login(app, "pending@demo.local")
    add_account(database, "secondshop@demo.local", PASSWORD, "Second shop", "donor", 1)
    relay = Relay(database, SECRET, Clock())
    relay.publish("donor-demo", "=SUM(1,2)", "pantry", 3, START, START + 3600, "Staff entrance")
    second_shop = login(app, "secondshop@demo.local")
    assert listings(second_shop) == []
    donor = login(app, "shop@demo.local")
    assert b"'=SUM(1,2)" in donor.get("/reports/donations.csv").data


def test_worker_and_pickup_races(database):
    clock = Clock()
    relay = Relay(database, SECRET, clock)
    donation_id = relay.publish("donor-demo", "Packaged bread", "bakery", 8, START, START + 3600, "Side door")
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda _: relay.tick(), range(2)))

    def claim(account):
        try:
            relay.claim(account, donation_id)
        except RuleError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(claim, ["charity-first", "charity-second"])) == [False, True]
    with database.transaction() as connection:
        offers = database.execute(connection, "SELECT * FROM offers WHERE donation_id = ?", (donation_id,)).fetchall()
    assert len(offers) == 1
    offer = offers[0]
    code = pickup_code(SECRET, offer["id"])

    def collect(_):
        try:
            relay.collect("donor-demo", donation_id, code, 8)
        except RuleError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(collect, range(2))) == [False, True]


def test_worker_runs_in_separate_process(database):
    from time import time

    now = int(time())
    relay = Relay(database, SECRET, lambda: now)
    donation_id = relay.publish("donor-demo", "Pantry bundle", "pantry", 5, now, now + 60, "Staff door")
    subprocess.run([sys.executable, "-m", "relay.worker", "--once"],
                   env={**os.environ, "DATABASE_URL": database.url}, check=True, timeout=20)
    with database.transaction() as connection:
        state = database.execute(connection, "SELECT state FROM donations WHERE id = ?", (donation_id,)).fetchone()
    assert state["state"] == "offered"

def test_previous_invitation_and_real_cutoff(database):
    clock = Clock()
    relay = Relay(database, SECRET, clock)
    item = relay.publish("donor-demo", "Brownie", "pantry", 5, START, START + 3600, "Door")
    relay.tick()
    with database.transaction(write=True) as conn:
        database.execute(conn, "INSERT INTO offers VALUES (?, ?, ?, 'expired', ?, ?)",
                         ("old", item, "charity-first", START, START + 600))
    clock.now += 650
    app = create_app(database, SECRET, clock)
    charity = login(app, "first@demo.local")
    assert b"Accept offer" in charity.get("/").data
    relay.claim("charity-first", item)
    clock.now = START + 3600
    assert b"Expired" in charity.get("/").data
    assert b"<code>" not in charity.get("/").data
    assert relay.tick() == 1
