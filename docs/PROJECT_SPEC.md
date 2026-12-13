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

## Open decisions (pending approval, not yet implemented)
1. How renewal is represented given UNIQUE(user_id, course_id) on enrollments.
2. How learning completion is re-required for a renewal cycle.
3. Compliance status categories (proposed: compliant, at_risk, non_compliant,
   not_applicable).
4. Compliance for courses with certificate_enabled = 0.
5. Definition of "eligible successful completion" for certificates.
6. Behavior for courses without an assessment.