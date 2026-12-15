# ELCMS Architecture

## System design

ELCMS is a three-layer modular monolith. Flask renders server-side HTML; the browser submits forms and receives pages rather than consuming a separate REST API.

```mermaid
flowchart TD
    U[Administrator / Employee browser] --> P[Jinja2 templates and static assets]
    P --> A[Flask application factory and Blueprints]
    A --> S[Assessment / Certification / Renewal / Compliance / Analytics services]
    A --> D[SQLite connection and parameterized SQL]
    S --> D
    D --> DB[(SQLite database)]
```

| Layer | Components | Responsibility |
|---|---|---|
| Presentation | templates/, static/ | Forms, dashboards, tables, Chart.js and print layout |
| Application | app.py, routes/, services/, utils/ | Configuration, routing, authorization, validation and business rules |
| Data | database.py, schema.sql | Request-scoped connections, constraints, queries and migrations |

## Components

- `app.py`: application factory, environment configuration, CSRF, Blueprint registration, health check and error handling.
- `routes/auth.py`: login, logout, session user loading and role-based redirect.
- `routes/admin.py`: employee/module management, assessments, assignments, results, certificates, compliance and analytics.
- `routes/employee.py`: ownership-scoped learning, assessments, results, certificates, reminders and renewal actions.
- `services/assessment.py`: assessment eligibility, answer validation, grading and atomic completion.
- `services/certification.py`: eligibility, issuance, status calculation and historical backfill CLI.
- `services/renewal.py`: renewal eligibility and transactional reopening.
- `services/compliance.py`: mandatory training classification, deadline indicators and reminders.
- `services/analytics.py`: database-derived organizational and employee metrics.
- `utils/decorators.py`: authentication and role guards.
- `database.py`: connection lifecycle, schema initialization, migration and administrator provisioning.
- `seed.py`: idempotent local demonstration data, blocked in production mode.

## Relational data model

```mermaid
erDiagram
    USERS ||--o{ COURSES : creates
    USERS ||--o{ ENROLLMENTS : receives
    COURSES ||--o{ ENROLLMENTS : assigned_as
    COURSES ||--o| ASSESSMENTS : has
    ASSESSMENTS ||--o{ QUESTIONS : contains
    ASSESSMENTS ||--o{ RESULTS : evaluated_by
    ENROLLMENTS ||--o{ RESULTS : records
    RESULTS ||--o| CERTIFICATIONS : earns
```

| Table | Key fields and relationships |
|---|---|
| users | id PK; unique case-insensitive email; password_hash; role; department |
| courses | id PK; title, description, content, category; certificate_enabled, validity_days; created_by FK users |
| enrollments | id PK; user_id FK users; course_id FK courses; assigned_at, due_date, status, completed_at, renewal_started_at; unique user/course pair |
| assessments | id PK; unique course_id FK courses; title, passing_score |
| questions | id PK; assessment_id FK assessments; text, four options, correct_option |
| results | id PK; enrollment_id FK enrollments; assessment_id FK assessments; correct_answers, total_questions, score, passed, attempted_at |
| certifications | id PK; unique certificate_code; unique result_id FK results; issued_date, expiry_date |

Foreign keys are enabled on every connection. CHECK and UNIQUE constraints protect domain values and relationships. Application logic also validates that an assessment belongs to the enrolled course. There is no cascade deletion. Indexes support common filters and result history queries.

## Request and authentication lifecycle

1. Flask loads the signed session and retrieves the current user from SQLite. The database role is authoritative; stale sessions are cleared.
2. Role decorators reject unauthorized requests; employee queries additionally filter by the authenticated user ID.
3. State-changing forms require CSRF tokens and server-side validation.
4. `get_db()` creates a connection on `flask.g` when needed, uses `sqlite3.Row` and enables foreign keys. Queries use bound parameters for user input.
5. Services execute business operations and commit or roll back transactions. Jinja2 renders the response; teardown closes the connection.

Passwords are hashed with Werkzeug. The session stores only the user ID as authentication state. Logged-in pages receive `Cache-Control: no-store`.

## Learning and assessment workflow

```mermaid
stateDiagram-v2
    [*] --> not_started
    not_started --> in_progress: Start
    in_progress --> learning_completed: Complete learning with assessment
    in_progress --> completed: No assessment and no certificate
    learning_completed --> learning_completed: Failed attempt
    learning_completed --> completed: Pass assessment
    completed --> not_started: Eligible renewal
```

The percentages 0/50/75/100 represent workflow milestones, not measured reading time. An assessment must contain questions; certification-enabled courses require a ready assessment. The server grades submitted MCQs and checks the exact integer threshold. Passing inserts the result, updates the enrollment and issues a certificate if enabled, inside one transaction (`BEGIN IMMEDIATE`). Failure rolls back the transaction; a valid failed attempt is stored without completing the enrollment.

## Certification and renewal

A certificate is linked to a passing result and has a unique `ELCMS-<UUID4>` code. Expiry is based on UTC issue date and configured validity, or NULL for non-expiring certificates. Browser print styling supports Save as PDF. The explicit `backfill-certificates` CLI handles eligible historical results without duplicate issuance.

Renewal is allowed only for the employee's latest renewable certificate with 30 or fewer days remaining, including expired certificates, when the enrollment is completed and no renewal is active. The transaction reopens the existing enrollment and sets `renewal_started_at` in UTC. Original dates and historical records remain unchanged. During renewal, attempts are scoped to timestamps strictly after the marker; successful renewal creates a new certificate and clears the marker. When no renewal is active, attempt queries may cover the entire enrollment history.

## Compliance and analytics

Compliance is derived from mandatory assignments and latest certificate validity. Employee-level precedence is non_compliant > at_risk > pending > compliant; employees without mandatory assignments are not_applicable. Overdue initial training and historical late completion are distinct. In-app reminders are calculated dynamically, without a notifications table or background scheduler.

Analytics uses actual database records: current enrollment completion, all recorded assessment attempts, latest certificate status per enrollment, historical certificate totals, department/course breakdowns and compliance rates. Chart.js visualizations have table fallbacks. See [project specification](PROJECT_SPEC.md) for formulas.

## Configuration and deployment boundary

| Setting | Behavior |
|---|---|
| SECRET_KEY | Required environment value; no embedded production secret |
| DATABASE_PATH | Optional database path; defaults to instance/elcms.db |
| ELCMS_ENV=production | Enables production configuration and blocks demo seed |
| SESSION_COOKIE_SECURE=1 | Enables Secure cookies; forced on in production |
| FLASK_DEBUG=1 | Local development entry point only; production should keep debug off |

Production-oriented topology: browser → HTTPS reverse proxy → Waitress WSGI server → Flask → persistent SQLite file. The reverse proxy and public HTTPS hosting are not implemented or verified by this repository. The health endpoint checks all seven tables and the renewal column, not merely connection availability. Initialization and migration are explicit CLI operations; administrator provisioning is interactive.

## Trade-offs

The modular monolith minimizes setup complexity and is suitable for a hiring prototype. SQLite simplifies persistence but serializes writes and is not ideal for large concurrent workloads. PostgreSQL, stronger deployment controls, rate limiting, audit logging, account lifecycle management and notification infrastructure are potential future improvements, not implemented features.
