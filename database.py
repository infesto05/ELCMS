"""SQLite connection handling for ELCMS (standard-library sqlite3 only)."""
import sqlite3

import click
from flask import current_app, g


def get_db():
    """Return the connection for the current request, creating it if needed.

    `g` is Flask's per-request storage, so each request gets its own
    connection and reuses it for every query during that request.
    """
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE"])
        conn.row_factory = sqlite3.Row            # access columns by name
        conn.execute("PRAGMA foreign_keys = ON")  # off by default in SQLite!
        g.db = conn
    return g.db


def close_db(exception=None):
    """Close the request's connection (if one was opened)."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Run schema.sql. Safe to repeat: it only creates what is missing."""
    db = get_db()
    with current_app.open_resource("schema.sql") as f:
        db.executescript(f.read().decode("utf-8"))


@click.command("init-db")
def init_db_command():
    """Create database tables if they do not already exist."""
    init_db()
    click.echo("Database initialised. Existing data was not modified.")


def init_app(app):
    """Register database lifecycle handling with the Flask app."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)