# Development Log

Historical entries describe the state at the end of each phase, not the current feature set. See PROJECT_SPEC.md for current rules.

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

**Local database counts at this phase:**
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

**Verification status:** VERIFIED on Windows. 25/25 unittest tests pass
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

## Architecture review after Phase 5
Phase 5 approved. Six open decisions finalized (see PROJECT_SPEC.md,
"Finalized decisions"). Planned, NOT implemented: `enrollments.renewal_started_at`
(non-destructive migration in the renewal phase).

## Phase 6: Administrator module
**Created:** templates/admin/{_macros,employees,employee_form,courses,
course_form,course_detail,assessments,assessment_form,question_form,
assignments}.html; tests/test_admin.py.
**Replaced:** routes/admin.py, templates/admin/dashboard.html,
templates/base.html (admin sidebar links), static/js/main.js.
**Appended:** static/css/style.css.

**Routes (all @admin_required)**
| Route | Methods |
|---|---|
| /admin/dashboard | GET |
| /admin/employees, /admin/employees/add, /admin/employees/<id>/edit | GET; GET+POST; GET+POST |
| /admin/courses, /admin/courses/add, /admin/courses/<id>, /admin/courses/<id>/edit | GET; GET+POST; GET; GET+POST |
| /admin/assessments, /admin/assessments/<course_id> | GET; GET+POST |
| /admin/assessments/<course_id>/questions/add | POST |
| /admin/questions/<id>/edit, /admin/questions/<id>/delete | GET+POST; POST |
| /admin/assignments | GET+POST |

**Key rules:** server-side role/ownership checks; role fixed to employee on
create; email trimmed, lower-cased, unique case-insensitively; password 8-128
chars, hashed; admin accounts return 404 on employee routes; no deletion of
accounts or courses; course/assessment locking rules in PROJECT_SPEC.md;
assignment requires a ready course and a non-past ISO deadline; duplicates are
blocked by a check and by the UNIQUE constraint.

**Verification status:** VERIFIED on Windows. 60/60 unittest tests pass
(25 auth + 35 admin, temporary databases, CSRF enabled). Manual demo done
through the admin UI: Emma Wilson (Operations), Workplace Safety Awareness
(compliance, certificate, 365 days), Workplace Safety Assessment (pass 70,
5 MCQs), assigned to Emma with a deadline 30 days out. Final database counts:
users 6, courses 5, enrollments 12, assessments 5, questions 25,
results 0, certifications 0.
Issues found and fixed: (1) VS Code CSS warning on a Jinja expression inside a
style attribute, replaced by a <progress> element; (2) assessment_form.html
saved incompletely, causing a blank page; re-saving the full file fixed it.

**Known limitations**
- Validation errors re-render the form with HTTP 400.
- Titles are compared with SQLite lower(), which is ASCII-only.
- Dashboard "recent assignments" is the latest 5; no pagination on lists.
- Employees cannot be deactivated or deleted (out of scope).
- A course with enrollments but no assessment can never gain one (rule from
  the spec); only the non-certificate case can arise.
- Only the 403 page is custom; 404/400/405 use default pages.
- Bootstrap still loads from a CDN without SRI.

## Phase 6 approval and decisions
Phase 6 VERIFIED (60/60 tests; counts users 6, courses 5, enrollments 12,
assessments 5, questions 25, results 0, certifications 0). Late-completion
decisions recorded in PROJECT_SPEC.md. Renewal migration still NOT implemented.

## Phase 7: Employee learning module
**Created:** templates/employee/{courses,course_detail,_macros}.html;
tests/test_employee.py.
**Replaced:** routes/employee.py, templates/employee/dashboard.html,
templates/admin/course_form.html.
**Edited:** routes/admin.py (_course_lock_reason replaces _course_locked;
course_edit now runs in BEGIN IMMEDIATE; course_detail and
_render_course_form pass lock_reason), templates/admin/course_detail.html,
templates/base.html (My Learning link), static/css/style.css.

**Routes (all @employee_required)**
| Route | Methods |
|---|---|
| /employee/dashboard | GET |
| /employee/courses | GET (filters: category, status incl. overdue) |
| /employee/courses/<enrollment_id> | GET (read-only) |
| /employee/courses/<enrollment_id>/start | POST |
| /employee/courses/<enrollment_id>/complete | POST |

**Ownership:** every query includes `e.user_id = g.user["id"]`; foreign or
missing ids return 404. Status, user_id and course_id are never read from forms.

**Transitions:** conditional UPDATEs (see PROJECT_SPEC.md). Complete runs in
BEGIN IMMEDIATE so configuration reads and the update are consistent; the
admin course edit takes the same lock before checking whether the course is
locked.

**Verification status:** VERIFIED on Windows. 97/97 unittest tests pass
(25 auth + 35 admin + 37 employee), run twice (39.1s and 39.0s), via both
`discover` and explicit module commands. Manual workflow: Emma Wilson started
and completed learning for Workplace Safety Awareness (enrollment 12); status
is learning_completed, completed_at NULL, due 2027-01-13. Counts unchanged:
users 6, courses 5, enrollments 12, assessments 5, questions 25, results 0,
certifications 0. No 5xx errors in the manual session.
Note: Emma's password was reset directly in SQLite (hash via Werkzeug) and her
name and department were corrected to "Emma Wilson" / "Operations", because
the first login failed (most likely a typing mismatch at creation). No code
defect found.

**Known limitations**
- Assessment configuration is still editable while an employee is in
  learning_completed (Phase 8 refinement).
- Overdue flag treats any non-completed enrollment with a past due_date as
  overdue (Phase 10 will adjust for renewal).
- Late-completion indicator and compliance status are not built yet.
- Employee templates import tag macros from admin/_macros.html.
- Learning content is plain text only.

## Phase 8 — Assessment Module and Automatic Grading

Routes added: GET /employee/assessments, GET/POST /employee/assessment/<int:enrollment_id>, GET /employee/results, GET /employee/results/<int:result_id>, and GET /admin/results.

Grading & transaction design: server-side validation via services/assessment.py, unrounded float score comparison (score >= passing_score), BEGIN IMMEDIATE transaction wrapping result insertion and conditional UPDATE enrollments ... SET status = 'completed', completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP).

Locking refinement: administrator assessment settings and questions lock under BEGIN IMMEDIATE once any enrollment for the course reaches learning_completed or completed or any result exists.

Known limitations / MVP decisions: unlimited retries on failed attempts before passing; certificates are not issued until Phase 9 ("Assessment passed — certificate issuance pending" displayed for certificate-enabled courses); renewal cycle re-attempts deferred to Phase 10.

Verification: 127/127 tests passed. Emma completed the Workplace Safety assessment with 5/5 correct answers (100%).

## Phase 9 — Certificate Issuance and Tracking

Added services/certification.py with 8-point relational eligibility verification, ELCMS-<UUID4> code generation, UTC date calculation (issued_date = UTC completion/attempt date, expiry_date = issued_date + validity_days or NULL), and shared status calculation (non_expiring, expired, expiring_soon 0–30 days inclusive, valid >30 days).

Integrated certificate issuance atomically into services/assessment.py (BEGIN IMMEDIATE), rolling back result, enrollment update, and certificate insertion together on failure.

Added explicit idempotent CLI command flask --app app backfill-certificates without startup side effects.

Added employee routes (GET /employee/certifications, GET /employee/certifications/<int:certificate_id>) and read-only admin routes (GET /admin/certifications, GET /admin/certifications/<int:certificate_id>), plus browser @media print Save-as-PDF support.

Known limitations: renewal cycles (renewal_started_at), renewal reminders, and compliance analytics are deferred to Phase 10.

Verification: 153/153 tests passed (25 auth + 35 admin + 37 employee + 30 assessment + 26 certification). The local database contained one certificate for Emma's completed enrollment.

## Phase 10 — Renewal Reminders, Compliance Management and Performance Analytics

**Status:** Completed and verified (`132d4d8 — Phase 10 : done`)

### Summary of Implementation
- **Non-Destructive Database Migration (`schema.sql`, `database.py`):**
  - Added nullable column `renewal_started_at DATETIME DEFAULT NULL` to `enrollments` to isolate active renewal cycles without deleting historical `results` or `certifications`.
  - Added explicit idempotent CLI command `flask --app app migrate-db` using `PRAGMA table_info(enrollments)` and transactional `ALTER TABLE`.
- **Certificate Renewal Lifecycle (`services/renewal.py`, `routes/employee.py`):**
  - Implemented `POST /employee/renew/<int:certificate_id>` protected by `@employee_required`, ownership checks, and CSRF tokens.
  - Eligibility requires: owned by employee, latest certificate for the enrollment, non-NULL `expiry_date`, `<= 30` days remaining (including expired), `certificate_enabled = 1`, `status = 'completed'`, and `renewal_started_at IS NULL`.
  - Runs inside `BEGIN IMMEDIATE`: transitions `status` to `'not_started'`, records microsecond-precision UTC `renewal_started_at`, and preserves `assigned_at`, `due_date`, `completed_at`, and all historical results and certificates.
- **Cycle-Aware Assessment & Certification (`services/assessment.py`, `services/certification.py`):**
  - Scoped assessment eligibility and duplicate-pass prevention to the current cycle (`attempted_at > renewal_started_at` when renewing; entire enrollment when `renewal_started_at IS NULL`), resolving same-second UTC timestamp edge cases.
  - Updated passing threshold check to exact integer arithmetic (`correct_answers * 100 >= passing_score * total_questions`) while retaining percentage score storage and display.
  - Atomic passing transaction inserts the passing result, issues a new unique `ELCMS-<UUID4>` certificate (when `certificate_enabled = 1`), preserves original `completed_at` via `COALESCE`, and clears `renewal_started_at = NULL`.
  - Updated `backfill-certificates` to skip incomplete renewal cycles (`renewal_started_at IS NOT NULL`) and already-certified cycles.
- **Dynamic Reminders & Overdue Correction (`services/compliance.py`, `routes/employee.py`, `routes/admin.py`):**
  - Implemented `GET /employee/reminders` to dynamically compute in-application alerts (expired certificates, certificates expiring within 30 days, overdue mandatory training, upcoming mandatory deadlines within 30 days, and active renewals) from the latest certificate per enrollment without a separate notifications table.
  - Updated overdue calculations (`completed_at IS NULL AND status != 'completed' AND due_date < today`) so reopened renewals are never falsely flagged overdue against previously satisfied deadlines, while preserving `Completed Late` (`DATE(completed_at) > due_date`) separately.
- **Compliance & Performance Analytics (`services/compliance.py`, `services/analytics.py`, `routes/admin.py`):**
  - Implemented `GET /admin/compliance` with dynamic mandatory (`category = 'compliance'`) classification (`COMPLIANT`, `AT_RISK`, `PENDING`, `NON_COMPLIANT`, `NOT_APPLICABLE`), employee-level precedence (`NON_COMPLIANT > AT_RISK > PENDING > COMPLIANT`), filters, per-employee course breakdowns, and organizational compliance rate (`compliant / applicable_employees * 100`, excluding `NOT_APPLICABLE`).
  - Implemented `GET /admin/analytics` with attempt-based assessment metrics, latest-certificate status distribution, department-wise completion rates, Chart.js visualizations via safe `tojson` serialization, and static fallback tables.
  - Enhanced `/employee/dashboard` and `/admin/dashboard` with ownership-scoped KPIs, compliance status, renewal counts, and operational alert summaries.

### Verification Results
- **Database Migration (`instance/elcms.db`):**
  - Backed up primary database to `instance/elcms_before_phase10.db` before migrating.
  - Executed `flask --app app migrate-db` twice: Run 1 added `renewal_started_at`; Run 2 skipped idempotently.
  - Primary counts preserved: `users=6`, `courses=5`, `enrollments=12`, `assessments=5`, `questions=25`, `results=1`, `certifications=1`.
  - The original uploaded log ended mid-entry; the incomplete sentence has been removed rather than reconstructed as a quotation.
- Regression suite: 203/203 tests passed. Phase 10 implementation commit `132d4d8`; documentation commit `47f691e`.

## Phase 11 — Final refinements and submission preparation

### 11.1 Code corrections
- Corrected UTC attempt timestamp overflow using timedelta microsecond arithmetic.
- Corrected active renewal reminder severity according to certificate status.
- Commit `3da0268` includes assessment, compliance and employee route changes.

### 11.2 Regression tests
- Added tests for timestamp rollover into the next year and active renewal reminder severity.
- Commit `a02b4df`: 42 insertions in tests/test_renewal.py. Full suite: 205 tests passed in 83.473 seconds.

### 11.3 Production configuration
- Added DATABASE_PATH override, production mode, Secure session cookies, schema-aware health checks and interactive create-admin CLI.
- Added Waitress dependency and production demo-seeding restriction.
- Isolated production database initialization, migration, administrator creation, password hash format, secure cookie configuration, debug configuration and health endpoint checks passed. Demo seeding was intentionally rejected; temporary database was deleted and environment restored.
- Waitress 3.0.2 startup confirmed on loopback. Manual browser login through Waitress is not established by the supplied terminal output. Public HTTPS deployment has not been verified.
- Final regression: 205 tests in 87.360 seconds, OK; zero failures/errors. Commit `fa09074`, four files changed, 99 insertions and 6 deletions; working tree clean at that commit.

### 11.4 Documentation
- README, architecture, specification and development history consolidated for submission review. Documentation commit and GitHub publication remain pending.

## Cumulative regression results

| Phase | Passing tests |
|---|---:|
| 5 | 25 |
| 6 | 60 |
| 7 | 97 |
| 8 | 127 |
| 9 | 153 |
| 10 | 203 |
| 11 | 205 |

Final suite breakdown: authentication 25, administration 35, employee learning 37, assessment 30, certification 26, renewal 25, compliance 15, analytics 12.

## Remaining limitations and submission tasks

No login rate limiting, account deactivation, email/SMS reminders or server-generated PDF files. CDN dependencies and SQLite concurrency limits remain. Public deployment requires HTTPS, persistent storage, backups and further security review. GitHub publishing, submission verification and interview preparation are pending.
