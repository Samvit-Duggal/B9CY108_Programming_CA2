
import csv
import hmac
import io
import os
import re
import secrets
import time
from datetime import UTC, datetime
from functools import wraps

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .setup import add_account, parse_time
from argparse import ArgumentTypeError
from .db import Database
from .service import CATEGORIES, Relay, RuleError, eligible, pickup_code


def utc_epoch(value):
    try:
        return int(datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=UTC).timestamp())
    except (ValueError, OverflowError) as exc:
        raise RuleError("Enter a valid collection date and time in UTC.") from exc


def spreadsheet_text(value):
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def create_app(database=None, secret=None, clock=time.time):
    app = Flask(__name__)
    secret = secret or os.getenv("RELAY_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("Set RELAY_SECRET to at least 32 random characters.")
    app.config.update(
        SECRET_KEY=secret,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("RELAY_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=8 * 3600,
        MAX_CONTENT_LENGTH=16_384,
    )
    db = database or Database()
    relay = Relay(db, secret, clock=clock)
    dummy_hash = generate_password_hash("invalid account placeholder")
    app.jinja_env.globals.update(categories=CATEGORIES)
    app.jinja_env.filters["utc"] = lambda value: datetime.fromtimestamp(value, UTC).strftime("%d %b %Y · %H:%M UTC")

    def read(query, parameters=()):
        with db.transaction() as connection:
            return db.execute(connection, query, parameters).fetchall()

    @app.before_request
    def load_session():
        if request.method == "POST":
            expected = session.get("csrf", "")
            submitted = request.form.get("csrf", "")
            if not expected or not submitted.isascii() or not hmac.compare_digest(expected, submitted):
                abort(400, "Invalid form session. Reload the page and try again.")
        g.account = None
        if session.get("uid"):
            accounts = read("SELECT * FROM accounts WHERE id = ? AND approved = 1", (session["uid"],))
            g.account = accounts[0] if accounts else None
        if not session.get("csrf"):
            session["csrf"] = secrets.token_urlsafe(32)

    @app.after_request
    def secure_headers(response):
        response.headers.update({
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        })
        return response

    def require(role=None):
        def decorate(handler):
            @wraps(handler)
            def guarded(*args, **kwargs):
                if g.account is None:
                    if request.path.startswith("/api/"):
                        abort(401)
                    return redirect(url_for("login"))
                if role and g.account["role"] != role:
                    abort(403)
                return handler(*args, **kwargs)
            return guarded
        return decorate

    def donor_rows():
        rows = read("""
            SELECT d.*, a.name AS recipient FROM donations d
            LEFT JOIN offers o ON o.donation_id = d.id AND o.state IN ('accepted','collected')
            LEFT JOIN accounts a ON a.id = o.charity_id
            WHERE d.donor_id = ? ORDER BY d.created_at DESC, d.id
            """, (g.account["id"],))
        return [dashboard_row(row, int(clock())) for row in rows]

    def dashboard_row(row, now):
        result = dict(row)
        if result["state"] != "collected" and now >= result["ends_at"]:
            result["state"] = "expired"
        return result

    def charity_rows(now):
        rows = read("""
            SELECT d.*, a.name AS donor_name, a.area, o.id AS offer_id
            FROM donations d JOIN accounts a ON a.id = d.donor_id
            LEFT JOIN offers o ON o.donation_id = d.id AND o.charity_id = ?
            WHERE (d.state IN ('queued','offered') AND d.ends_at > ?)
               OR o.state IN ('accepted','collected')
               OR (d.state = 'expired' AND o.state = 'expired')
            ORDER BY CASE WHEN d.state IN ('queued','offered') THEN 0 ELSE 1 END,
                     d.created_at DESC, d.id
            """, (g.account["id"], now))
        return [dashboard_row(row, now) for row in rows]

    @app.route("/signup/<kind>", methods=["GET", "POST"])
    def signup(kind):
        if kind not in {"shop", "charity"}:
            abort(404)
        if g.account:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            form = request.form
            name = form.get("name", "").strip()
            area = form.get("area", "").strip()
            email = form.get("email", "").strip().lower()
            password = form.get("password", "")
            categories = sorted(set(form.getlist("categories")))
            capacity, opens, closes = 0, 0, 1440
            try:
                if not (1 <= len(name) <= 100 and 1 <= len(area) <= 100):
                    raise RuleError("Enter an organisation name and area, up to 100 characters each.")
                if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
                    raise RuleError("Enter a valid email address.")
                if not 12 <= len(password) <= 256:
                    raise RuleError("Choose a password of 12 to 256 characters.")
                if kind == "charity":
                    capacity = int(form.get("capacity", ""))
                    opens = parse_time(form.get("opens", ""))
                    closes = parse_time(form.get("closes", ""))
                    if not categories or not set(categories) <= CATEGORIES.keys():
                        raise RuleError("Select at least one supported food category.")
                    if not 1 <= capacity <= 500 or opens >= closes:
                        raise RuleError("Choose a capacity of 1 to 500 and a closing time after opening.")
            except (ValueError, ArgumentTypeError) as exc:
                flash(str(exc) if isinstance(exc, RuleError) else "Check capacity and pickup hours (HH:MM).", "error")
                return render_template("signup.html", kind=kind), 400
            add_account(db, email, password, name, "donor" if kind == "shop" else "charity",
                        area=area, categories=",".join(categories) if kind == "charity" else "",
                        capacity=capacity, available_from=opens, available_until=closes)
            flash("New accounts require administrator approval before sign-in. If you already have an account, use your existing password.", "success")
            return redirect(url_for("login"))
        return render_template("signup.html", kind=kind)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            accounts = read("SELECT * FROM accounts WHERE email = ?", (email,))
            account = accounts[0] if accounts else None
            valid = len(password) <= 256 and check_password_hash(
                account["password_hash"] if account else dummy_hash, password)
            if valid and account and account["approved"]:
                session.clear()
                session["uid"] = account["id"]
                session.permanent = True
                return redirect(url_for("dashboard"))
            flash("Check your credentials or contact your organisation administrator.", "error")
            return render_template("login.html"), 401
        if g.account:
            return redirect(url_for("dashboard"))
        return render_template("login.html")

    @app.post("/logout")
    @require()
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    @require()
    def dashboard():
        role = g.account["role"]
        now = int(clock())
        if role == "donor":
            rows = donor_rows()
            events = read("""
                SELECT e.*, d.title FROM events e JOIN donations d ON d.id = e.donation_id
                WHERE d.donor_id = ? ORDER BY e.occurred_at DESC, e.id LIMIT 8
                """, (g.account["id"],))
            return render_template("donor.html", rows=rows, events=events, now=now,
                                   default_start=datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M"),
                                   default_end=datetime.fromtimestamp(now + 3600, UTC).strftime("%Y-%m-%dT%H:%M"))
        if role == "charity":
            return render_template("charity.html", rows=charity_rows(now), now=now, eligible=eligible,
                                   code=lambda offer: pickup_code(secret, offer))
        accounts = read("SELECT id, email, name, role, approved, area FROM accounts ORDER BY approved, name")
        return render_template("admin.html", accounts=accounts)

    @app.post("/donations")
    @require("donor")
    def publish():
        form = request.form
        try:
            if form.get("confirmed") != "yes":
                raise RuleError("Confirm that the listed quantity is surplus and ready for handover.")
            relay.publish(g.account["id"], form.get("title", "").strip(), form.get("category", ""),
                          int(form.get("units", "")), utc_epoch(form.get("starts", "")),
                          utc_epoch(form.get("ends", "")), form.get("details", "").strip())
            flash("Surplus listed. The worker will look for an eligible charity.", "success")
        except ValueError as exc:
            flash(str(exc) if isinstance(exc, RuleError) else "Enter a whole number of units.", "error")
        return redirect(url_for("dashboard"))

    @app.post("/donations/<donation_id>/claim")
    @require("charity")
    def claim(donation_id):
        try:
            relay.claim(g.account["id"], donation_id)
            flash("Offer accepted.", "success")
        except RuleError as exc:
            flash(str(exc), "error")
        return redirect(url_for("dashboard"))

    @app.post("/donations/<donation_id>/collect")
    @require("donor")
    def collect(donation_id):
        try:
            relay.collect(g.account["id"], donation_id, request.form.get("code", ""),
                          int(request.form.get("units", "")))
            flash("Collection recorded.", "success")
        except ValueError as exc:
            flash(str(exc) if isinstance(exc, RuleError) else "Enter a whole number of units.", "error")
        return redirect(url_for("dashboard"))

    @app.post("/accounts/<account_id>/approve")
    @require("admin")
    def approve(account_id):
        with db.transaction(write=True) as connection:
            changed = db.execute(connection, """
                UPDATE accounts SET approved = 1 WHERE id = ? AND role IN ('donor', 'charity') AND approved = 0
                """, (account_id,)).rowcount
        if not changed:
            abort(404)
        flash("Organisation approved.", "success")
        return redirect(url_for("dashboard"))

    @app.get("/api/v1/donations")
    @require("donor")
    def donation_api():
        rows = donor_rows()
        columns = ("id", "title", "category", "units", "starts_at", "ends_at", "state", "collected_units")
        return jsonify({"donations": [{key: row[key] for key in columns} for row in rows]})

    @app.get("/reports/donations.csv")
    @require("donor")
    def export():
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(("title", "category", "listed_units", "collected_units", "state", "pickup_end_utc"))
        for row in donor_rows():
            writer.writerow((spreadsheet_text(row["title"]), row["category"], row["units"],
                             row["collected_units"], row["state"],
                             datetime.fromtimestamp(row["ends_at"], UTC).isoformat()))
        return app.response_class(output.getvalue(), mimetype="text/csv",
                                  headers={"Content-Disposition": "attachment; filename=donations.csv"})

    return app


if __name__ == "__main__":
    from waitress import serve

    serve(create_app(), host="127.0.0.1", port=int(os.getenv("PORT", "8000")))

