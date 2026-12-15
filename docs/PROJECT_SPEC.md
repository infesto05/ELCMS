# ELCMS Project Specification (source of truth)

## Problem
Organizations need continuous skill development and compliance training:
learning modules, certification tracking, assessment results, renewal
reminders and performance analytics.

## Solution
One web application with administrator and employee interfaces.

## Approved stack
Python Flask; SQLite via built-in sqlite3; HTML5/CSS3/JavaScript; Bootstrap 5;
Jinja2; Chart.js; Werkzeug password hashing; Flask-WTF CSRF; Git; Windows +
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
- Default renewable validity 365 days (configurable). NULL expiry = non-expiring.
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

## Decisions made in Phase 4 (schema details not fixed by the spec)
- `users.email` uses COLLATE NOCASE so uniqueness ignores letter case.
- `courses.created_by` is NOT NULL.
- `validity_days` must be NULL when `certificate_enabled = 0`; range 1 to 3650.
- `passing_score` range 1 to 100; `results.score` range 0 to 100;
  `results.total_questions` > 0; `correct_answers <= total_questions`.
- No ON DELETE CASCADE anywhere: deleting referenced rows is blocked.

## Finalized decisions (approved after Phase 5 architecture review)
1. Renewal: reopen the existing enrollment; keep historical results and
   certificates. PLANNED (not implemented): nullable `enrollments.renewal_started_at
   DATETIME`, added by a non-destructive migration in the renewal phase, marks
   the current renewal cycle. No duplicate active renewals. Renewal is open for
   renewable certificates expiring within 30 days or already expired.
2. Learning must be re-completed before the assessment in every renewal cycle.
3. Compliance states: compliant, pending, at_risk, non_compliant, not_applicable.
   - compliant: all assigned mandatory requirements satisfied.
   - pending: mandatory training incomplete but within deadline or no deadline.
   - at_risk: required certificate valid but expires within 30 days.
   - non_compliant: mandatory deadline missed, or required certificate expired.
   - not_applicable: no mandatory courses assigned.
   Precedence across courses: non_compliant > at_risk > pending > compliant.
   An existing valid certificate keeps satisfying its requirement during renewal.
4. A mandatory course with certificate_enabled = 0 is satisfied by successful
   training completion.
5. Certificate eligibility: employee owns the enrollment; learning completed;
   assessment belongs to the enrolled course; result passing; certification
   enabled; no certificate yet for the current completion/renewal cycle.
   Result, enrollment update and certificate are stored in one transaction.
6. A course without an assessment may go straight to completed after learning
   only if certification is disabled. A certificate-enabled course needs an
   assessment with at least one valid MCQ before employees can use the
   certification workflow.

## Phase 6 implementation details
- Course content, category and certificate settings lock once any assessment
  result or any completed enrollment exists for the course.
- Assessments/questions lock once any result exists. New assessments cannot be
  added to a course that already has enrollments. The final question cannot be
  removed while the course has enrollments.
- Assignable = (no assessment AND certificate disabled) OR (assessment with
  at least one question).
- Enabling certificates on a course that already has assignments but no
  assessment questions is refused (it would be an unfixable dead end).

  ## Late completion and compliance (finalized after Phase 6 review)
1. A mandatory course completed after its deadline restores CURRENT compliance
   if all other requirements hold (including a valid certificate where required).
2. Current compliance and historical deadline performance are separate.
3. On-time vs late uses the ORIGINAL due_date and the FIRST completed_at.
4. "Completed late" is a historical indicator, never a sixth compliance state.
5. The original completed_at is preserved across renewal cycles; renewal
   history comes from results and certifications.
6. An expired required certificate makes the employee non_compliant until
   successful renewal.

## Scheduled refinements
- Phase 7 (done): course content/category/certificate settings lock once any
  assigned employee has left not_started, or any result exists.
- Phase 8: assessment settings and questions lock once any employee reaches
  learning_completed, or an attempt exists.
- Phase 10: overdue logic must not flag an enrollment reopened for renewal.

## Date convention (defined in Phase 7)
- assigned_at, completed_at and attempted_at are stored in UTC
  (SQLite CURRENT_TIMESTAMP, format YYYY-MM-DD HH:MM:SS).
- due_date is a plain calendar date entered by the administrator. Overdue
  checks compare it with the server's LOCAL date (date.today()). Due today is
  not overdue.
- Historical late-completion reporting (a later phase) must convert the UTC
  completed_at to a local date before comparing with due_date:
      from datetime import datetime, timezone
      def completed_local_date(stamp):
          utc = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
          return utc.astimezone().date()          # server local timezone
      late = completed_local_date(e["completed_at"]) > date.fromisoformat(e["due_date"])
  Completion on the due date counts as on time.

## Phase 7 implementation details
- Employee routes use the ENROLLMENT id and always filter by the signed-in user.
- Transitions: not_started -> in_progress (start); in_progress ->
  learning_completed (course has an assessment with questions); in_progress ->
  completed (no assessment, certificate disabled; sets completed_at only if
  NULL). Certificate-enabled courses without a ready assessment cannot be
  completed. Nothing moves backwards.
- Workflow milestone percentages: 0 / 50 / 75 / 100. They are workflow stages,
  not reading progress.
- Course protected fields lock when any enrollment is beyond not_started or any
  result exists. Title and description stay editable.

  Phase 8 functional requirements under Employee Assessment & Results and Administrator Assessment Locking & Results, documenting unlimited failed retries as an MVP rule and server-only grading without exposing correct_option.

  Document Phase 9 certificate issuance rules, expiry/status thresholds, idempotent historical backfill CLI command, and browser print-to-PDF behavior.

  ## Phase 10 Specifications — Renewal Lifecycle, Compliance & Analytics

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