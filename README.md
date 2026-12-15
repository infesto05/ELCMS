# ELCMS — Employee Learning and Compliance Management System

A role-based Flask web application developed as a technical hiring-assessment prototype for Grid Dynamics. It centralizes employee training, assessments, certification tracking, renewal reminders and performance analytics.

## Problem statement

> Organizations require continuous employee skill development and compliance training. The platform manages learning modules, certification tracking, assessment results, renewal reminders, and performance analytics.

ELCMS provides a single workflow for administrators to assign and monitor training and for employees to complete learning, demonstrate competency and maintain certifications.

## Implemented features

| Administrator | Employee |
|---|---|
| Dashboard and employee account management | Personal dashboard and assigned learning |
| Create/edit skill and compliance modules | Start and complete text-based learning |
| Configure MCQ assessments and deadlines | Take assessments and retry failed attempts |
| Assign training and monitor results | View assessment history and certificates |
| Track certificates, compliance and analytics | View reminders and renew eligible certificates |

Certificates have unique identifiers and can be printed or saved as PDF using the browser. Reminders are computed in-app; historical results and certificates are retained during renewal.

## Technology stack

Python, Flask, SQLite (`sqlite3`), Jinja2, HTML/CSS/JavaScript, Bootstrap 5, Chart.js, Werkzeug password hashing, Flask-WTF CSRF protection, Waitress and Git. Automated tests use `unittest` and the Flask test client.

## Repository structure

```text
ELCMS/
├── app.py                 # Application factory and configuration
├── database.py            # Connections, initialization, migration, admin CLI
├── schema.sql             # Seven relational tables and indexes
├── seed.py                # Local demonstration data
├── requirements.txt
├── routes/                # auth, admin, employee Blueprints
├── services/              # assessment, certification, renewal, compliance, analytics
├── utils/                 # Authorization decorators
├── templates/             # Jinja2 pages and shared components
├── static/                # CSS and JavaScript
├── tests/                 # Automated regression tests
├── docs/                  # Specification, architecture, development log
└── instance/              # Local database (generated, ignored by Git)
```

## Local setup (Windows CMD)

Prerequisites: Python 3.10 or a compatible newer version, pip, and a terminal. Run from the repository root.

```cmd
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
python -c "import secrets; print(secrets.token_hex(32))"
```

Copy the generated secret into the following command, replacing `YOUR_GENERATED_SECRET` (do not commit or share it). Environment variables apply to the current CMD session.

```cmd
set "SECRET_KEY=YOUR_GENERATED_SECRET"
set ELCMS_ENV=
set DATABASE_PATH=
set SESSION_COOKIE_SECURE=
python -m flask --app app init-db
python -m flask --app app migrate-db
python seed.py
python app.py
```

Open http://127.0.0.1:5000/ and http://127.0.0.1:5000/health. Initialization and migration are non-destructive; seed skips existing records. Back up an existing database before migration.

### Local demo accounts

| Role | Email | Password |
|---|---|---|
| Administrator | admin@example.com | Admin@12345 |
| Employee | alice@example.com | Employee@12345 |
| Employee | bob@example.com | Employee@12345 |
| Employee | carol@example.com | Employee@12345 |
| Employee | david@example.com | Employee@12345 |

These are intentionally public demonstration credentials, not production credentials. The seed creates five users, four courses, eleven assignments, four assessments and twenty questions on a fresh database. Manually created demonstration records are not included in the seed.

### Run with Waitress locally

Stop the Flask development server first (Ctrl+C), then run:

```cmd
waitress-serve --listen=127.0.0.1:5000 --call app:create_app
```

## Production-oriented setup

Use a fresh, separate database on persistent storage, a private random secret and administrator-defined credentials. Do not copy the seeded demo database into production. Example Windows CMD configuration (replace the placeholders and choose a private persistent directory):

```cmd
set "ELCMS_ENV=production"
set "DATABASE_PATH=C:\ELCMS-data\production.db"
set "SECRET_KEY=YOUR_NEW_PRIVATE_RANDOM_SECRET"
set FLASK_DEBUG=0
python -m flask --app app init-db
python -m flask --app app migrate-db
python -m flask --app app create-admin
waitress-serve --listen=127.0.0.1:5000 --call app:create_app
```

The administrator command prompts for name, email and a confirmed password of 12–128 characters. Enter passwords interactively, not as command-line arguments. Production mode enables Secure session cookies and blocks demo seeding. Configure a trusted HTTPS reverse proxy in front of Waitress before allowing browser access; plain HTTP is not a valid production login setup. Restrict access to the database and secret, configure backups and rate limiting, and validate proxy/HTTPS settings for the chosen host. No public deployment is claimed.

## Testing

```cmd
python -m unittest discover -s tests -v
```

Latest verified local result: **205 tests passed in 87.360 seconds**, zero failures/errors (commit `fa09074`, 15 December 2026). Tests cover authentication, authorization, admin workflows, learning, assessment, certificates, renewals, compliance and analytics using temporary databases. Isolated production configuration checks passed; Waitress startup was confirmed. Manual browser login through Waitress and public HTTPS deployment have not been verified in the supplied evidence.

## Security and limitations

Implemented: password hashing, session-based authentication, role and ownership checks, CSRF, parameterized SQL, input validation, environment-based secrets, production Secure cookies and transactional assessment/certificate updates.

This is a functional prototype, not a production security certification. Current limitations include no login rate limiting or account deactivation, no email/SMS reminders, text-only learning, no pagination, CDN dependencies and SQLite write-concurrency constraints. Future improvements could include rate limiting, audit logs, PostgreSQL, configurable certificate templates, notification delivery and deployment hardening.

## Documentation

- [Project specification](docs/PROJECT_SPEC.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Development log](docs/DEVELOPMENT_LOG.md)
