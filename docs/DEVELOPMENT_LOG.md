# Development Log

## Phase 4: Project initialization and database setup  (COMPLETE, verified)

**Created:** project folders and package files; `app.py`; `database.py`;
`schema.sql`; `seed.py`; `requirements.txt`; `.gitignore`; `README.md`;
`docs/PROJECT_SPEC.md`; `docs/ARCHITECTURE.md`; this log.

**Implemented:** application factory with environment-based SECRET_KEY and
CSRFProtect; `/health`; request-scoped SQLite connection (sqlite3.Row, foreign
keys ON); non-destructive `flask --app app init-db`; seven-table schema with
CHECK constraints and indexes; idempotent seed.

**Verified on Windows:** init-db, idempotent seed, home page, /health,
`PRAGMA foreign_keys = 1`, table list, Git staging excludes venv/cache/db.

**Manual exercise:** David Lee (david@example.com, Sales) and one Data Privacy
enrollment were added to `seed.py` and seeded. First run: users 1,
enrollments 1; second run: all zeros.

**Current local database counts:**
users 5, courses 4, enrollments 11, assessments 4, questions 20,
results 0, certifications 0.
(A fresh seed from the current seed.py also gives 5 users and 11 enrollments,
because David is now part of seed.py.)

## Phase 5: Authentication and role-based access control

**Created:** `routes/auth.py`, `routes/admin.py`, `routes/employee.py`,
`utils/decorators.py`, `templates/base.html`, `templates/_flashes.html`,
`templates/login.html`, `templates/admin/dashboard.html`,
`templates/employee/dashboard.html`, `templates/errors/403.html`,
`static/css/style.css`, `static/js/main.js`, `tests/__init__.py`,
`tests/test_auth.py`.

**Modified:** `app.py` (Blueprints, auth-aware `/`, session cookie settings,
403 handler, no-store header); `seed.py` (printed login list now derived from
EMPLOYEES, includes David); `README.md`; this log.

**Implemented**
- Login (GET/POST) with trimmed, lower-cased email, parameterized lookup,
  `check_password_hash`, generic error for bad email or password, session
  cleared before login, only `user_id` stored in the session.
- Logout as POST only, CSRF-protected, with a flash message.
- `before_app_request` loader sets `g.user` (no password hash); stale sessions
  are cleared. The database role is the source of truth.
- `login_required`, `admin_required`, `employee_required`: anonymous users are
  redirected to /login, wrong-role users get HTTP 403.
- Admin and employee dashboard shells with real name/role/department and
  "Coming soon" placeholders (no fake statistics).
- Enterprise layout: navy sidebar, role-specific navigation, only implemented
  routes linked, flash messages, password visibility toggle, responsive layout.
- 25 automated tests (unittest + Flask test client, temporary database, CSRF
  left enabled).

**Decisions / deviations (see Phase 5 response):** extra partial
`_flashes.html`; new `tests/` package; `SESSION_COOKIE_SECURE` is opt-in via
environment variable; `Cache-Control: no-store` on logged-in pages; failed
login returns 401 (invalid) or 400 (empty).

**Known limitations**
- No login rate limiting or account lockout.
- Bootstrap loads from a CDN without Subresource Integrity hashes; offline,
  the pages fall back to `style.css` only.
- Only a custom 403 page exists; 404/500 and CSRF failures use default pages.
- Sessions end when the browser closes; no "remember me" by design.
- No post-login "next" redirect (avoids open-redirect risk).
- Demo credentials are for local use only.

**Verification status:** **Verification status:** VERIFIED on Windows. 25/25 unittest tests pass
(temporary database, CSRF enabled). curl checks passed (unauthenticated
redirects, /health, missing CSRF token rejected with 400). Browser checks
passed (admin/employee login, 403 page, logout, Back button, generic login
error). Database counts unchanged: users 5, courses 4, enrollments 11,
assessments 4, questions 20, results 0, certifications 0.

**Not done (by design):** employee management, course management, learning
progress, assessments, certification, analytics.

**Open decisions still pending (needed before later phases):** renewal
representation, learning re-completion per renewal cycle, compliance status
categories, compliance for courses without certificates, certificate
eligibility definition, behaviour for courses without an assessment.