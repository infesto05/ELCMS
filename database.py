"""SQLite connection handling and non-destructive schema migration for ELCMS."""
import sqlite3

import click
from flask import current_app, g
from flask.cli import with_appcontext
from werkzeug.security import generate_password_hash


def get_db():
    """Return the connection for the current request, creating it if needed."""
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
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


def migrate_db(db=None):
    """Apply non-destructive Phase 10 schema migration idempotently.

    Adds `renewal_started_at DATETIME DEFAULT NULL` to `enrollments` if missing.
    Returns True if the column was added, False if it already existed.
    """
    conn = db if db is not None else get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(enrollments)").fetchall()
        }
        if not cols:
            conn.rollback()
            raise sqlite3.OperationalError("Table 'enrollments' does not exist.")
        if "renewal_started_at" in cols:
            conn.commit()
            return False
        conn.execute(
            "ALTER TABLE enrollments "
            "ADD COLUMN renewal_started_at DATETIME DEFAULT NULL"
        )
        conn.commit()
        return True
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


@click.command("init-db")
def init_db_command():
    """Create database tables if they do not already exist."""
    init_db()
    click.echo("Database initialised. Existing data was not modified.")


@click.command("migrate-db")
@with_appcontext
def migrate_db_command():
    """Run non-destructive schema migrations on an existing database."""
    added = migrate_db()
    if added:
        click.echo("Migration complete: added 'renewal_started_at' to enrollments.")
    else:
        click.echo("Migration skipped: 'renewal_started_at' already exists.")


@click.command("create-admin")
@click.option("--name", prompt="Administrator name")
@click.option("--email", prompt="Administrator email")
@click.password_option()
@with_appcontext
def create_admin_command(name, email, password):
    """Securely provision an administrator account."""
    name = name.strip()
    email = email.strip().lower()
    if not name or len(name) > 100:
        raise click.ClickException("Invalid name.")
    if (
        not email
        or len(email) > 254
        or email.count("@") != 1
        or not all(email.split("@"))
        or any(c.isspace() for c in email)
    ):
        raise click.ClickException("Invalid email.")
    if not 12 <= len(password) <= 128:
        raise click.ClickException(
            "Password must contain 12-128 characters."
        )
    db = get_db()
    try:
        db.execute(
            """
            INSERT INTO users
                (name, email, password_hash, role, department)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                name,
                email,
                generate_password_hash(password),
                "admin",
                "Administration",
            ),
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        raise click.ClickException(
            "Account already exists or violates database constraints."
        )
    except sqlite3.Error:
        db.rollback()
        raise click.ClickException(
            "Database operation failed. Check initialization."
        )
    click.echo("Administrator created successfully.")


def init_app(app):
    """Register database lifecycle handling and CLI commands with Flask."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(migrate_db_command)
    app.cli.add_command(create_admin_command)