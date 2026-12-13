"""ELCMS application factory and local development entry point."""
import os
import sqlite3

from flask import Flask, jsonify
from flask_wtf.csrf import CSRFProtect

import database

# Created once at module level, attached to the app inside create_app().
csrf = CSRFProtect()


def create_app(test_config=None):
    """Build and configure the Flask application."""
    # instance_relative_config=True -> instance/ folder sits next to app.py
    app = Flask(__name__, instance_relative_config=True)

    app.config.from_mapping(
        # Secret key comes from the environment, never from source code.
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        DATABASE=os.path.join(app.instance_path, "elcms.db"),
    )

    if test_config:
        app.config.update(test_config)

    if not app.config["SECRET_KEY"]:
        raise RuntimeError(
            "SECRET_KEY environment variable is not set. "
            "In Windows CMD run: set SECRET_KEY=<your-random-value>"
        )

    # Make sure the instance folder (which holds elcms.db) exists.
    os.makedirs(app.instance_path, exist_ok=True)

    csrf.init_app(app)       # CSRF protection for all state-changing requests
    database.init_app(app)   # DB teardown + `flask init-db` command

    @app.route("/")
    def home():
        return (
            "<h1>ELCMS</h1>"
            "<p>Employee Learning and Compliance Management System "
            "is running.</p>"
        )

    @app.route("/health")
    def health():
        """Report whether the app can reach the database."""
        try:
            database.get_db().execute("SELECT 1").fetchone()
        except sqlite3.Error:
            return jsonify(status="error", database="unavailable"), 503
        return jsonify(status="ok", database="connected")

    return app


if __name__ == "__main__":
    # Local development only. Debug mode is opt-in: set FLASK_DEBUG=1
    debug_mode = os.environ.get("FLASK_DEBUG", "0") == "1"
    create_app().run(host="127.0.0.1", port=5000, debug=debug_mode)