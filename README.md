# ELCMS: Employee Learning and Compliance Management System

A Flask web application for managing employee learning, mandatory compliance
training, assessments, certifications, renewal reminders and analytics.
Built as a hiring-assessment prototype.

**Status:** Phase 4 complete (project foundation and database). Login,
dashboards, assessments, certificates and analytics are not implemented yet.
 Phase 5 complete (authentication and role-based access).
Employee/course management, learning, assessments, certificates and analytics
are not implemented yet.
## Running the tests (uses a temporary database)
```cmd
python -m unittest tests.test_auth -v
```
**Status:** Phase 6 complete (administrator module: dashboard, employees,
courses, assessments, assignments). Employee learning, assessment attempts,
certificates, renewal and analytics are not implemented yet.

## Running the tests (temporary databases; instance/elcms.db is never touched)
```cmd
python -m unittest tests.test_auth tests.test_admin -v
```
Phase 7 complete (employee learning: dashboard, My Learning, start and complete learning)
## Running the tests (temporary databases; instance/elcms.db is never touched)
```cmd
python -m unittest discover -s tests -v
```

## Tech stack
Python Flask, SQLite (sqlite3), Jinja2, Bootstrap 5, Chart.js,
Werkzeug, Flask-WTF.

## Setup (Windows CMD)
```cmd
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt

python -c "import secrets; print(secrets.token_hex(32))"
set SECRET_KEY=<paste the generated value>

flask --app app init-db
python seed.py
python app.py
```
Open http://127.0.0.1:5000/ and http://127.0.0.1:5000/health.

## Demo credentials (local use only)
| Role     | Email             | Password       |
|----------|-------------------|----------------|
| Admin    | admin@example.com | Admin@12345    |
| Employee | alice@example.com | Employee@12345 |
| Employee | bob@example.com   | Employee@12345 |
| Employee | carol@example.com | Employee@12345 |
  Employee |david@example.com | Employee@12345  |

These accounts exist only for local demonstration. Never reuse them in a real
deployment.

## Documentation
See the `docs/` folder: PROJECT_SPEC, ARCHITECTURE, DEVELOPMENT_LOG.