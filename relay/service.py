
import hashlib
import hmac
import time
from uuid import uuid4


CATEGORIES = {"bakery": "Shelf-stable bakery", "pantry": "Packaged pantry food"}


class RuleError(ValueError):
    pass


def pickup_code(secret, offer_id):
    return hmac.new(secret.encode(), offer_id.encode(), hashlib.sha256).hexdigest()[:12].upper()


def eligible(donation, charity, now):
    """Check the remaining collection window against daily UTC hours."""
    if now >= donation["ends_at"] or donation["units"] > charity["max_units"]:
        return False
    if donation["category"] not in charity["categories"].split(","):
        return False
    if charity["available_from"] == 0 and charity["available_until"] == 1440:
        return True
    start = max(now, donation["starts_at"])
    midnight = start - start % 86400
    return (start >= midnight + charity["available_from"] * 60
            and donation["ends_at"] <= midnight + charity["available_until"] * 60)


class Relay:
    def __init__(self, database, secret, clock=time.time):
        self.db = database
        self.secret = secret
        self.clock = clock

    def event(self, connection, donation_id, now, message, actor=None):
        self.db.execute(connection, "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                        (uuid4().hex, donation_id, actor, now, message))

    def publish(self, donor, title, category, units, starts, ends, details):
        if not 1 <= len(title) <= 100 or not 1 <= len(details) <= 500:
            raise RuleError("Provide a title and handover details within the allowed lengths.")
        if category not in CATEGORIES or not 1 <= units <= 500:
            raise RuleError("Choose a food type and enter between 1 and 500 units.")
        with self.db.transaction(write=True) as connection:
            now = int(self.clock())
            if not now - 60 <= starts < ends <= now + 7 * 86400 or ends <= now:
                raise RuleError("Set a future deadline within seven days and a valid start time.")
            donation_id = uuid4().hex
            self.db.execute(connection, """
                INSERT INTO donations (id, donor_id, title, category, units, starts_at,
                    ends_at, details, state, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)
                """, (donation_id, donor, title, category, units, starts, ends, details, now))
            self.event(connection, donation_id, now, "Surplus published", donor)
        return donation_id

    def tick(self):
        """Publish queued batches and close uncollected pickups at the shop deadline."""
        execute = self.db.execute
        with self.db.transaction(write=True) as connection:
            now = int(self.clock())
            rows = execute(connection, """
                SELECT id, ends_at FROM donations WHERE state = 'queued'
                OR (state IN ('offered','accepted') AND ends_at <= ?)
                """, (now,)).fetchall()
            for row in rows:
                donation_id = row["id"]
                if row["ends_at"] <= now:
                    execute(connection, """UPDATE offers SET state = 'expired'
                        WHERE donation_id = ? AND state IN ('pending','accepted')""", (donation_id,))
                    state, message = "expired", "Pickup window closed"
                else:
                    state, message = "offered", "Available to all approved charities"
                execute(connection, "UPDATE donations SET state = ? WHERE id = ?", (state, donation_id))
                self.event(connection, donation_id, now, message)
        return len(rows)

    def claim(self, charity_id, donation_id):
        with self.db.transaction(write=True) as connection:
            now = int(self.clock())
            execute = self.db.execute
            donation = execute(connection, """SELECT * FROM donations
                WHERE id = ? AND state IN ('queued','offered') AND ends_at > ?""",
                (donation_id, now)).fetchone()
            charity = execute(connection, """SELECT * FROM accounts
                WHERE id = ? AND role = 'charity' AND approved = 1""", (charity_id,)).fetchone()
            if not donation or not charity or not eligible(donation, charity, now):
                raise RuleError("This pickup has closed, was claimed or falls outside your collection limits.")
            # Retire pending invitations from the previous single-recipient workflow.
            execute(connection, """UPDATE offers SET state = 'expired'
                WHERE donation_id = ? AND state = 'pending'""", (donation_id,))
            execute(connection, """
                INSERT INTO offers (id, donation_id, charity_id, state, created_at, expires_at)
                VALUES (?, ?, ?, 'accepted', ?, ?)
                ON CONFLICT (donation_id, charity_id) DO UPDATE SET
                    state = 'accepted', created_at = excluded.created_at, expires_at = excluded.expires_at
                """, (uuid4().hex, donation_id, charity_id, now, donation["ends_at"]))
            execute(connection, "UPDATE donations SET state = 'accepted' WHERE id = ?", (donation_id,))
            self.event(connection, donation_id, now, "Pickup accepted by " + charity["name"], charity_id)

    def collect(self, donor, donation_id, code, units):
        with self.db.transaction(write=True) as connection:
            now = int(self.clock())
            execute = self.db.execute
            row = execute(connection, """
                SELECT d.*, o.id AS offer_id FROM donations d JOIN offers o ON o.donation_id = d.id
                WHERE d.id = ? AND d.donor_id = ? AND d.state = 'accepted' AND o.state = 'accepted'
                """, (donation_id, donor)).fetchone()
            if not row or not row["starts_at"] <= now < row["ends_at"]:
                raise RuleError("This pickup is unavailable outside its collection window.")
            code = code.strip().upper()
            if not code.isascii() or not hmac.compare_digest(code, pickup_code(self.secret, row["offer_id"])):
                raise RuleError("The pickup code is incorrect.")
            if not 1 <= units <= row["units"]:
                raise RuleError("Collected quantity must be between 1 and the listed quantity.")
            execute(connection, "UPDATE offers SET state = 'collected' WHERE id = ?", (row["offer_id"],))
            execute(connection, "UPDATE donations SET state = 'collected', collected_units = ? WHERE id = ?",
                    (units, donation_id))
            self.event(connection, donation_id, now, f"Collected {units} units", donor)
