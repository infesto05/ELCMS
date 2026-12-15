# ELCMS Project Specification (source of truth)

## Problem
Organizations need continuous skill development and compliance training:
learning modules, certification tracking, assessment results, renewal
reminders and performance analytics.

## Solution
One web application with administrator and employee interfaces.

## Approved stack
Python Flask; SQLite via built-in sqlite3; HTML5/CSS3/JavaScript; Bootstrap 5;
Jinja2; Chart.js; Werkzeug password hashing; Flask-WTF CSRF; Waitress; Git; Windows +
VS Code. No React, Node.js, MongoDB, SQLAlchemy, AI/ML, Docker or extra
frameworks without explicit approval.

## Architecture
Three-layer monolith. Presentation: HTML/CSS/Bootstrap/JS/Jinja2.
Application: Blueprints, routes, service functions, decorators.
Data: SQLite with parameterized SQL.

## Roles
- Administrator: manage employees; create/edit modules; assign courses with
  deadlines; configure MCQ assessments; monitor results; track certifications;
  view compliance status and analytics.
- Employee: view assigned courses; read text materials; start/complete
  learning; attempt and reattempt assessments; view results and
  certifications; receive renewal reminders; renew eligible certifications.

## Database (exactly seven core tables)
users, courses, enrollments, assessments, questions, results, certifications.
Columns and constraints are implemented in `schema.sql`.
Foreign keys are enforced on every connection (`PRAGMA foreign_keys = ON`).

## Business rules
- Compliance courses are mandatory; skill courses never hurt compliance status.
- Employees access only their own assigned training and records.
- Learning must be completed before an assessment attempt.
- Assessments are evaluated on the server.
  Score = correct / total * 100. Default passing score 70 (configurable).
- Preserve all attempt history.
- Certificates only for eligible successful completions; no duplicate
  certificates or repeated successful submissions.
- Renewable validity is configurable (365 days is the standard demo value). NULL expiry = non-expiring.
- Expiry status is calculated dynamically: days remaining < 0 expired;
  0 to 30 inclusive expiring soon; > 30 valid.
- Renewal reminders are shown in-app. Renewal = complete training and pass the
  assessment again. Historical certificates are preserved; an existing valid
  certificate stays valid during renewal; no duplicate active renewals.
- Compliance status is derived from mandatory deadlines, completion history
  and required certificate validity.
- Analytics are computed from real database records; zero denominators are
  handled safely.

## Security
Werkzeug hashing; session auth; role checks; ownership checks; parameterized
SQL; CSRF on state-changing forms; server-side validation; environment-based
secret; correct answers never exposed in employee HTML; no secrets, venvs or
databases in Git.

## Database constraints
- `users.email` uses COLLATE NOCASE so uniqueness ignores letter case.
- `courses.created_by` is NOT NULL.
- `validity_days` must be NULL when `certificate_enabled = 0`; range 1 to 3650.
- `passing_score` range 1 to 100; `results.score` range 0 to 100;
  `results.total_questions` > 0; `correct_answers <= total_questions`.
- No ON DELETE CASCADE anywhere: deleting referenced rows is blocked.

## Learning and assessment workflow
- Administrators create and edit employee accounts, modules and MCQs, and assign ready courses with optional deadlines. Duplicate assignments are rejected. New deadlines cannot be in the past.
- A course is assignable if it has an assessment with at least one question, or has no assessment and certification is disabled.
- Course content, category and certificate settings lock once any enrollment leaves `not_started` or any result exists. Title and description remain editable.
- Assessment settings and questions lock once an enrollment reaches `learning_completed` or `completed`, or any result exists. New assessments cannot be added to courses with existing enrollments; the final question cannot be deleted while enrollments exist.
- Employee routes use enrollment IDs and enforce ownership. Start moves `not_started` to `in_progress`. Completion moves to `learning_completed` if a ready assessment exists, otherwise directly to `completed` only when no assessment exists and certification is disabled.
- Milestones 0/50/75/100 represent workflow stages. Failed attempts may be retried without a fixed limit. Successful submissions cannot be duplicated within a cycle.
- All answers are validated and graded on the server. Passing uses exact integer arithmetic, not rounded display scores. A passing result, enrollment completion and eligible certificate issuance are atomic.
- Certificates use unique ELCMS UUID-based codes and unique result references. Historical backfill is explicit and idempotent; active renewals are skipped. Browser Print / Save as PDF is supported, not server-generated PDF files.

## Date and history conventions
- Deadline and expiry comparisons use UTC calendar dates; due today is not overdue. Timestamps are UTC, with microsecond precision for renewal boundaries and assessment attempts where needed.
- Initial completion dates and assignment deadlines are preserved during renewal. Late completion is a historical indicator, not a separate compliance state; completing late restores current compliance if all other requirements are satisfied.
- Attempt filtering is current-cycle scoped while a renewal marker exists and enrollment-wide otherwise. Active renewal reminders are danger for expired certificates, warning for expiring-soon certificates and info otherwise.

## Renewal lifecycle, compliance and analytics

### Schema Extension
- `enrollments.renewal_started_at DATETIME DEFAULT NULL`: tracks the UTC start timestamp of an active renewal cycle; cleared (`NULL`) upon passing the renewal assessment and issuing the renewed certificate.

### Renewal Rules (`POST /employee/renew/<int:certificate_id>`)
- Eligible only when the certificate belongs to the authenticated employee, is the latest certificate for that enrollment, has a non-NULL `expiry_date` within `<= 30` days of expiry (or already expired), belongs to a `certificate_enabled` course with `status = 'completed'`, and has `renewal_started_at IS NULL`.
- Reopening resets `status` to `'not_started'` and sets `renewal_started_at` inside `BEGIN IMMEDIATE` without mutating `assigned_at`, `due_date`, `completed_at`, historical `results`, or historical `certifications`.
- Assessment passing uses exact integer evaluation (`correct_answers * 100 >= passing_score * total_questions`) and isolates current-cycle results via `attempted_at > renewal_started_at`.

### Compliance & Overdue Rules (`category = 'compliance'` only)
- **Enrollment Statuses:**
  - `COMPLIANT`: completed certificate-disabled mandatory course, OR certificate-enabled mandatory course with a non-expiring or `> 30` days remaining latest certificate.
  - `AT_RISK`: latest required certificate is valid with `0–30` days remaining (including during an active renewal while the certificate has not yet expired).
  - `NON_COMPLIANT`: uncompleted initial mandatory training past `due_date`, OR latest required certificate expired (`remaining_days < 0`), OR completed certificate-enabled course missing a valid certificate.
  - `PENDING`: uncompleted initial mandatory training with no deadline or `due_date >= today` (UTC).
- **Employee Precedence:** `NON_COMPLIANT > AT_RISK > PENDING > COMPLIANT`; employees with zero mandatory assignments are `NOT_APPLICABLE` and excluded from the organizational compliance rate denominator (`compliant / applicable_employees * 100`).
- **Overdue vs. Completed Late:** An enrollment is overdue only when `completed_at IS NULL AND status != 'completed' AND due_date < UTC_TODAY`. Historical late initial completions (`DATE(completed_at) > due_date`) are reported separately as `Completed Late`.

### Analytics Formulas (`GET /admin/analytics`)
- **Training Completion Rate:** `current_completed_enrollments / total_enrollments * 100`
- **Attempt Pass Rate:** `passing_attempts / total_assessment_attempts * 100`
- **Average Attempt Score:** `AVG(score)` across all recorded attempts
- **Certificate Distribution:** computed from the latest certificate per enrollment (`valid`, `non_expiring`, `expiring_soon`, `expired`), reported alongside total historical certificates issued.
## Configuration and MVP boundaries
- `SECRET_KEY` is required; `DATABASE_PATH` can override the default database. `ELCMS_ENV=production` forces Secure cookies and blocks demo seeding. Administrator provisioning uses an interactive CLI and hashed passwords (12–128 characters). Production must use a separate database and private credentials.
- Waitress is supported; public HTTPS deployment, proxy configuration, backups and operational security controls remain deployment tasks.
- In scope: two roles, text learning, MCQ assessment, certificates, in-app reminders, compliance and descriptive analytics. Out of scope: email/SMS, AI recommendations, video hosting, SSO, account deactivation/deletion, configurable certificate design, and enterprise-scale database infrastructure.
- Latest reported regression: 205/205 tests passed. See DEVELOPMENT_LOG.md for evidence and limitations.
