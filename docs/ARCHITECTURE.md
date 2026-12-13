# ELCMS Architecture

## Layers
| Layer        | Technology                                  | Location (planned)                   |
|--------------|---------------------------------------------|--------------------------------------|
| Presentation | Jinja2, Bootstrap 5, CSS, JavaScript        | templates/, static/                  |
| Application  | Flask Blueprints, services, decorators      | routes/, services/, utils/, app.py   |
| Data         | SQLite, parameterized SQL (sqlite3)         | database.py, schema.sql, instance/   |

## Current structure (Phase 4)
- `app.py`: application factory `create_app()`, config, CSRF, `/` and `/health`.
- `database.py`: per-request connection, schema init, `init-db` CLI command.
- `schema.sql`: seven tables, constraints, indexes (non-destructive).
- `seed.py`: idempotent demonstration data.
- `routes/`, `services/`, `utils/`: empty packages for later phases.

## Request lifecycle for the database
1. Code calls `get_db()`; a connection is created and stored on `flask.g`.
2. Foreign keys are switched on and rows are returned as `sqlite3.Row`.
3. When the request ends, `close_db()` runs automatically (teardown hook).

## Configuration
- `SECRET_KEY` is read from the environment. The app refuses to start without it.
- `DATABASE` is `instance/elcms.db`, created automatically and ignored by Git.

## Planned later phases (not built)
Authentication, admin and employee Blueprints, assessment/certification/
analytics services, role decorators in `utils/decorators.py`.