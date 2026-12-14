"""Authentication: current-user loading, login and logout."""
import sqlite3

from flask import (Blueprint, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import database

bp = Blueprint("auth", __name__)

MAX_EMAIL_LENGTH = 254
MAX_PASSWORD_LENGTH = 128   # stops absurdly long inputs reaching the hasher

# Checked when the email is unknown, so "unknown email" and "wrong password"
# take about the same time and cannot be told apart by timing.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def dashboard_url_for(user):
    """Return the dashboard URL that matches the user's role."""
    if user["role"] == "admin":
        return url_for("admin.dashboard")
    return url_for("employee.dashboard")


@bp.before_app_request
def load_current_user():
    """Runs before EVERY request. Sets g.user to a user row or None.

    The session holds only user_id. Name and role are read from the database
    each time, so the database is always the source of truth.
    password_hash is deliberately NOT selected here.
    """
    g.user = None
    user_id = session.get("user_id")
    if user_id is None:
        return

    try:
        user = database.get_db().execute(
            "SELECT id, name, email, role, department FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    except sqlite3.Error:
        # Database trouble: treat the visitor as logged out for this request
        # (without touching the session) so /health can still answer.
        return

    if user is None:
        session.clear()     # stale session: the user no longer exists
        return

    g.user = user


def _invalid_login(email):
    """One generic failure response, whatever the real reason was."""
    flash("Invalid email or password.", "danger")
    return render_template("login.html", email=email), 401


@bp.route("/login", methods=("GET", "POST"))
def login():
    if g.user is not None:
        return redirect(dashboard_url_for(g.user))

    if request.method == "GET":
        return render_template("login.html")

    # --- POST: read and normalise input ---
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    if not email or not password:
        flash("Please enter both your email and password.", "danger")
        return render_template("login.html", email=email), 400

    if len(email) > MAX_EMAIL_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
        return _invalid_login(email)

    # Parameterized query: the ? placeholder keeps input as data, not SQL.
    user = database.get_db().execute(
        "SELECT id, role, password_hash FROM users WHERE email = ?", (email,)
    ).fetchone()

    stored_hash = user["password_hash"] if user else _DUMMY_HASH
    password_ok = check_password_hash(stored_hash, password)
    if user is None or not password_ok:
        return _invalid_login(email)

    # Success. Clear the old session first (prevents session fixation), then
    # store ONLY the user id.
    session.clear()
    session["user_id"] = user["id"]
    return redirect(dashboard_url_for(user))


@bp.route("/logout", methods=("POST",))
def logout():
    """POST only. CSRFProtect rejects the request if the token is missing."""
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))