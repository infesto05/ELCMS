# Development Log

## Phase 4: Project initialization and database setup

**Created:** project folders and package files; `app.py`; `database.py`;
`schema.sql`; `seed.py`; `requirements.txt`; `.gitignore`; `README.md`;
`docs/PROJECT_SPEC.md`; `docs/ARCHITECTURE.md`; this log.

**Implemented**
- Application factory with environment-based SECRET_KEY and CSRFProtect.
- `/` home page and `/health` JSON endpoint (checks database connectivity).
- Request-scoped SQLite connection with sqlite3.Row and foreign keys ON.
- `flask --app app init-db` (non-destructive).
- Seven-table schema with CHECK constraints, defaults and indexes.
- Idempotent seed: 1 admin, 3 employees, 4 courses, 4 assessments,
  20 questions, 10 enrollments.

**Decisions:** see "Decisions made in Phase 4" in PROJECT_SPEC.md.

**Not done (by design):** login, dashboards, assessment submission,
certificates, analytics, any Blueprints.

**Status of verification:** pending. Code has not been executed by the
assistant. Run the Phase 4 verification steps and record the outcome here.

**Known limitation:** `CREATE TABLE IF NOT EXISTS` does not alter existing
tables. If the schema changes later, the dev database must be recreated or a
migration written. Delete `instance/elcms.db` and re-run init and seed.