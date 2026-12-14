
import argparse
import getpass
from uuid import uuid4

from werkzeug.security import generate_password_hash

from .db import Database


def add_account(db, email, password, name, role, approved=0, area="Central",
                categories="", capacity=0, account_id=None, available_from=0, available_until=1440):
    with db.transaction(write=True) as connection:
        db.execute(connection, """
            INSERT INTO accounts (id, email, password_hash, name, role, approved, area, categories, max_units,
                                  available_from, available_until)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (email) DO NOTHING
            """, (account_id or uuid4().hex, email.strip().lower(), generate_password_hash(password), name,
                  role, approved, area.strip(), categories, capacity, available_from, available_until))


def seed(db):
    if db.postgres:
        raise SystemExit("Use a disposable SQLite database for the seeded demo.")
    for account_id, email, name, role, approved, area in (
        ("donor-demo", "shop@demo.local", "Market Street Bakery", "donor", 1, "Central"),
        ("charity-first", "first@demo.local", "Central Community Pantry", "charity", 1, "Central"),
        ("charity-second", "second@demo.local", "Riverside Food Network", "charity", 1, "Riverside"),
        ("charity-review", "pending@demo.local", "Newtown Community Centre", "charity", 0, "Central"),
        ("admin-demo", "admin@demo.local", "Network administrator", "admin", 1, "Central"),
    ):
        add_account(db, email, "RelayDemo2026!", name, role, approved, area, "bakery,pantry", 50, account_id)


def parse_time(value):
    try:
        hours, minutes = map(int, value.split(":"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use HH:MM in UTC.") from exc
    if not (0 <= hours <= 23 and 0 <= minutes <= 59) and (hours, minutes) != (24, 0):
        raise argparse.ArgumentTypeError("Use a time between 00:00 and 24:00.")
    return hours * 60 + minutes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    modes.add_parser("init")
    modes.add_parser("demo")
    account = modes.add_parser("account")
    account.add_argument("--email", required=True)
    account.add_argument("--name", required=True)
    account.add_argument("--role", choices=("donor", "charity", "admin"), required=True)
    account.add_argument("--area", required=True)
    account.add_argument("--category", action="append", choices=("bakery", "pantry"), default=[])
    account.add_argument("--capacity", type=int, default=0)
    account.add_argument("--from-utc", type=parse_time, default=0)
    account.add_argument("--until-utc", type=parse_time, default=1440)
    args = parser.parse_args()
    db = Database()
    db.initialize()
    if args.command == "demo":
        seed(db)
    elif args.command == "account":
        if not 0 <= args.from_utc < args.until_utc <= 1440:
            parser.error("Set a collection schedule within one UTC day.")
        if args.role == "charity" and (not args.category or args.capacity < 1):
            parser.error("Set at least one category and a positive capacity for a charity.")
        password = getpass.getpass("Account password: ")
        if not 12 <= len(password) <= 256:
            parser.error("Use a password of 12 to 256 characters.")
        add_account(db, args.email, password, args.name, args.role, int(args.role == "admin"),
                    args.area, ",".join(args.category), args.capacity,
                    available_from=args.from_utc, available_until=args.until_utc)


if __name__ == "__main__":
    main()
