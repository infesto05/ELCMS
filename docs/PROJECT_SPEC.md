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