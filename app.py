"""ELCMS application factory and local development entry point."""
import os
import sqlite3

from flask import Flask, g, jsonify, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFProtect

import database
from routes import admin, auth, employee
from services import certification  # <-- 1. Added import here

# Created once at module level, attached to the app inside create_app().
csrf = CSRFProtect()


def create_app(test_config=None):
    """Build and configure the Flask application."""
    app = Flask(__name__, instance_relative_config=True)

    app.config.from_mapping(
        # Secret key comes from the environment, never from source code.
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        DATABASE=os.environ.get("DATABASE_PATH")
            or os.path.join(app.instance_path, "elcms.db"),
        PRODUCTION=os.environ.get("ELCMS_ENV") == "production",
        # --- Session cookie hardening ---
        # HttpOnly: JavaScript cannot read the session cookie.
        SESSION_COOKIE_HTTPONLY=True,
        # SameSite=Lax: the cookie is not sent on cross-site POST requests.
        SESSION_COOKIE_SAMESITE="Lax",
        # Secure=False because local development uses plain http://.
        # Browsers refuse to store Secure cookies over http, so enabling it
        # locally would break login. For an HTTPS deployment, set the
        # environment variable SESSION_COOKIE_SECURE=1 so the cookie is only
        # ever sent over HTTPS.
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
    )

    if test_config:
        app.config.update(test_config)

    if not app.config["SECRET_KEY"]:
        raise RuntimeError(
            "SECRET_KEY environment variable is not set. "
            "In Windows CMD run: set SECRET_KEY=<your-random-value>"
        )

    if app.config["PRODUCTION"]:
        app.config["SESSION_COOKIE_SECURE"] = True
        app.config["DEBUG"] = False

    os.makedirs(app.instance_path, exist_ok=True)

    db_directory = os.path.dirname(
    os.path.abspath(app.config["DATABASE"])
    )
    os.makedirs(db_directory, exist_ok=True)

    csrf.init_app(app)       # CSRF protection for all state-changing requests
    database.init_app(app)   # DB teardown + `flask init-db` command
    certification.init_app(app)  # <-- 2. Added CLI registration here

    # Blueprints. The auth blueprint also registers the function that loads
    # the current user (g.user) before every request.
    app.register_blueprint(auth.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(employee.bp)

    @app.route("/")
    def index():
        """Send each visitor to the right place."""
        if g.user is None:
            return redirect(url_for("auth.login"))
        return redirect(auth.dashboard_url_for(g.user))

    @app.route("/health")
    def health():
        """Report whether the app can reach the database."""
        try:
            db = database.get_db()

            for table in (
            "users", "courses", "enrollments",
            "assessments", "questions", "results",
            "certifications",
            ):
                db.execute(f"SELECT 1 FROM {table} LIMIT 1")

            db.execute(
                "SELECT renewal_started_at FROM enrollments LIMIT 1"
            )
        except sqlite3.Error:
            return jsonify(status="error", database="unavailable"), 503
        return jsonify(status="ok", database="connected")

    @app.after_request
    def no_cache_for_logged_in_pages(response):
        """Stop browsers caching logged-in pages, so the Back button after
        logout does not show a stale dashboard."""
        if g.get("user") is not None and request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(403)
    def forbidden(error):
        """Friendly access-denied page, with a link that suits the visitor."""
        user = g.get("user")
        home_url = auth.dashboard_url_for(user) if user else url_for("auth.login")
        return render_template("errors/403.html", home_url=home_url), 403

    return app


if __name__ == "__main__":
    app = create_app()

    if app.config["PRODUCTION"]:
        raise RuntimeError(
            "Use a production WSGI server instead."
        )

    debug_mode = os.environ.get("FLASK_DEBUG", "0") == "1"

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=debug_mode,
    )
