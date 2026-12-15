"""Administrator Blueprint (Phases 6–10).

Dashboard, employee management, course management, assessment configuration,
training assignment, results, certifications, compliance, and analytics.
Every route is protected by @admin_required.
All SQL is parameterized. The only SQL assembled from strings uses fixed
fragments written in this file, never user input.
"""
import re
import sqlite3
from datetime import date, datetime, timezone

from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)
from werkzeug.security import generate_password_hash

import database
from services import analytics as analytics_service
from services import certification as certification_service
from services import compliance as compliance_service
from utils.decorators import admin_required

bp = Blueprint("admin", __name__, url_prefix="/admin")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL = 254
MIN_PASSWORD, MAX_PASSWORD = 8, 128
CATEGORIES = ("skill", "compliance")
STATUSES = ("not_started", "in_progress", "learning_completed", "completed")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _form(name):
    """Read a form field, trimmed. Missing field -> empty string."""
    return request.form.get(name, "").strip()


def _parse_int(raw, low, high):
    """Return int if raw is a plain whole number within [low, high], else None."""
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 6:
        return None
    number = int(raw)
    return number if low <= number <= high else None


def _escape_like(text):
    """Make % and _ literal inside a LIKE search (used with ESCAPE '\\')."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_deadline(raw):
    """Return (iso_date_or_None, error_or_None). Blank is allowed."""
    if not raw:
        return None, None
    try:
        if len(raw) != 10:
            raise ValueError
        deadline = date.fromisoformat(raw)
    except ValueError:
        return None, "Enter a valid date (YYYY-MM-DD)."
    if deadline < datetime.now(timezone.utc).date():
        return None, "The deadline cannot be in the past."
    return deadline.isoformat(), None


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
# Shared by the dashboard and the assignments page. First "?" = today's UTC date.
ASSIGNMENT_SELECT = (
    "SELECT e.id, u.name AS employee_name, u.department, "
    "c.title AS course_title, c.category, e.assigned_at, e.due_date, e.status, "
    "(e.completed_at IS NULL AND e.status != 'completed' "
    "AND e.due_date IS NOT NULL AND e.due_date < ?) "
    "AS overdue "
    "FROM enrollments e JOIN users u ON u.id = e.user_id "
    "JOIN courses c ON c.id = e.course_id"
)


@bp.route("/dashboard")
@admin_required
def dashboard():
    db = database.get_db()

    def count(sql):
        return db.execute(sql).fetchone()[0]

    total = count("SELECT COUNT(*) FROM enrollments")
    completed = count("SELECT COUNT(*) FROM enrollments WHERE status = 'completed'")
    stats = {
        "employees": count("SELECT COUNT(*) FROM users WHERE role = 'employee'"),
        "courses": count("SELECT COUNT(*) FROM courses"),
        "compliance": count("SELECT COUNT(*) FROM courses WHERE category = 'compliance'"),
        "skill": count("SELECT COUNT(*) FROM courses WHERE category = 'skill'"),
        "assignments": total,
        "completed": completed,
        # Zero-denominator safe: no enrollments -> 0.0 instead of an error.
        "completion_pct": round(completed / total * 100, 1) if total else 0.0,
    }
    recent = db.execute(
        ASSIGNMENT_SELECT + " ORDER BY e.assigned_at DESC, e.id DESC LIMIT 5",
        (datetime.now(timezone.utc).date().isoformat(),),
    ).fetchall()
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent=recent,
        alerts=compliance_service.get_admin_alert_overview(db),
        compliance=compliance_service.get_organization_compliance(db),
    )


# ---------------------------------------------------------------------------
# Employees
# ---------------------------------------------------------------------------
@bp.route("/employees")
@admin_required
def employees():
    search = request.args.get("q", "").strip()[:100]
    sql = ("SELECT u.id, u.name, u.email, u.department, u.created_at, "
           "COUNT(e.id) AS assignment_count "
           "FROM users u LEFT JOIN enrollments e ON e.user_id = u.id "
           "WHERE u.role = 'employee' ")
    params = []
    if search:
        like = "%" + _escape_like(search) + "%"
        sql += ("AND (u.name LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\' "
                "OR u.department LIKE ? ESCAPE '\\') ")
        params = [like, like, like]
    sql += "GROUP BY u.id ORDER BY u.name COLLATE NOCASE"
    rows = database.get_db().execute(sql, params).fetchall()
    return render_template("admin/employees.html", rows=rows, search=search)


def _read_employee_form(db, employee_id=None):
    """Validate the add/edit employee form. Returns (values, password, errors).

    employee_id is None when adding. When editing, the password is optional.
    """
    values = {
        "name": _form("name"),
        "email": _form("email").lower(),
        "department": _form("department"),
    }
    password = request.form.get("password", "")          # never stripped
    confirm = request.form.get("confirm_password", "")
    errors = {}

    if not values["name"]:
        errors["name"] = "Full name is required."
    elif len(values["name"]) > 100:
        errors["name"] = "Name must be 100 characters or fewer."

    email = values["email"]
    if not email:
        errors["email"] = "Email address is required."
    elif len(email) > MAX_EMAIL or not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address (maximum 254 characters)."
    elif db.execute("SELECT 1 FROM users WHERE email = ? AND id != ?",
                    (email, employee_id or 0)).fetchone():
        errors["email"] = "That email address is already in use."

    if not values["department"]:
        errors["department"] = "Department is required."
    elif len(values["department"]) > 100:
        errors["department"] = "Department must be 100 characters or fewer."

    if employee_id is None or password or confirm:
        if not password:
            errors["password"] = "Password is required."
        elif not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
            errors["password"] = (f"Password must be {MIN_PASSWORD} to "
                                  f"{MAX_PASSWORD} characters.")
        elif password != confirm:
            errors["confirm_password"] = "Passwords do not match."
    return values, password, errors


def _get_employee_or_404(db, employee_id):
    """Only rows with role = 'employee' are visible to these routes."""
    employee = db.execute(
        "SELECT id, name, email, department FROM users "
        "WHERE id = ? AND role = 'employee'", (employee_id,)).fetchone()
    if employee is None:
        abort(404)
    return employee


@bp.route("/employees/add", methods=("GET", "POST"))
@admin_required
def employee_add():
    if request.method == "GET":
        return render_template("admin/employee_form.html", mode="add",
                               values={}, errors={})
    db = database.get_db()
    values, password, errors = _read_employee_form(db)
    if errors:
        return render_template("admin/employee_form.html", mode="add",
                               values=values, errors=errors), 400
    try:
        db.execute(
            "INSERT INTO users (name, email, password_hash, role, department) "
            "VALUES (?, ?, ?, 'employee', ?)",   # role is fixed on the server
            (values["name"], values["email"], generate_password_hash(password),
             values["department"]))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        errors["email"] = "That email address is already in use."
        return render_template("admin/employee_form.html", mode="add",
                               values=values, errors=errors), 400
    flash(f"Employee {values['name']} was created.", "success")
    return redirect(url_for("admin.employees"))


@bp.route("/employees/<int:employee_id>/edit", methods=("GET", "POST"))
@admin_required
def employee_edit(employee_id):
    db = database.get_db()
    employee = _get_employee_or_404(db, employee_id)
    if request.method == "GET":
        return render_template("admin/employee_form.html", mode="edit",
                               employee_id=employee_id, values=dict(employee),
                               errors={})
    values, password, errors = _read_employee_form(db, employee_id)
    if errors:
        return render_template("admin/employee_form.html", mode="edit",
                               employee_id=employee_id, values=values,
                               errors=errors), 400
    try:
        if password:
            db.execute(
                "UPDATE users SET name = ?, email = ?, department = ?, "
                "password_hash = ? WHERE id = ? AND role = 'employee'",
                (values["name"], values["email"], values["department"],
                 generate_password_hash(password), employee_id))
        else:   # blank password -> keep the existing hash
            db.execute(
                "UPDATE users SET name = ?, email = ?, department = ? "
                "WHERE id = ? AND role = 'employee'",
                (values["name"], values["email"], values["department"],
                 employee_id))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        errors["email"] = "That email address is already in use."
        return render_template("admin/employee_form.html", mode="edit",
                               employee_id=employee_id, values=values,
                               errors=errors), 400
    flash("Employee details were updated.", "success")
    return redirect(url_for("admin.employees"))


# ---------------------------------------------------------------------------
# Courses (learning modules)
# ---------------------------------------------------------------------------
COURSE_OVERVIEW_SQL = """
SELECT c.id, c.title, c.description, c.category, c.certificate_enabled,
       c.validity_days, c.created_at,
       (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = c.id) AS enrolled,
       a.id AS assessment_id, a.title AS assessment_title, a.passing_score,
       (SELECT COUNT(*) FROM questions q WHERE q.assessment_id = a.id)
           AS question_count,
       (SELECT COUNT(*) FROM results r WHERE r.assessment_id = a.id)
           AS attempt_count
FROM courses c LEFT JOIN assessments a ON a.course_id = c.id
"""


def _readiness(course):
    """Can this course be assigned? Returns (ready, reason)."""
    if course["assessment_id"] is None:
        if course["certificate_enabled"]:
            return False, ("A certificate-enabled course needs an assessment "
                           "with at least one question.")
        return True, ""
    if course["question_count"] == 0:
        return False, "The assessment has no questions yet."
    return True, ""


def _overview(db, course_id=None):
    """Course rows (as dicts) with enrollment counts and readiness."""
    sql = COURSE_OVERVIEW_SQL
    params = ()
    if course_id is not None:
        sql += " WHERE c.id = ?"
        params = (course_id,)
    sql += " ORDER BY c.title COLLATE NOCASE"
    result = []
    for row in db.execute(sql, params).fetchall():
        course = dict(row)
        course["ready"], course["not_ready_reason"] = _readiness(course)
        result.append(course)
    return result


def _get_course_or_404(db, course_id):
    course = db.execute("SELECT * FROM courses WHERE id = ?",
                        (course_id,)).fetchone()
    if course is None:
        abort(404)
    return course


LOCK_TAIL = (" Learning content, category and certificate settings can no "
             "longer be changed. Title and description can still be edited.")


def _course_lock_reason(db, course_id):
    """Why the protected fields are locked, or None if they are editable.

    Locked once ANY assessment result exists, or ANY assigned employee has
    moved beyond not_started (started, finished learning, or completed).
    """
    if db.execute(
            "SELECT 1 FROM results r JOIN assessments a "
            "ON a.id = r.assessment_id WHERE a.course_id = ? LIMIT 1",
            (course_id,)).fetchone():
        return "Assessment attempts exist for this course." + LOCK_TAIL
    started = db.execute(
        "SELECT COUNT(*) FROM enrollments "
        "WHERE course_id = ? AND status != 'not_started'",
        (course_id,)).fetchone()[0]
    if started:
        who = "1 assigned employee has" if started == 1 else \
            f"{started} assigned employees have"
        return f"{who} started learning." + LOCK_TAIL
    return None


def _course_values(course):
    """Turn a DB row into form-style string values."""
    return {
        "title": course["title"], "description": course["description"],
        "content": course["content"], "category": course["category"],
        "certificate_enabled": str(course["certificate_enabled"]),
        "validity_days": ("" if course["validity_days"] is None
                          else str(course["validity_days"])),
    }


def _read_course_form(db, course_id=None, locked_course=None):
    """Validate the course form. Returns (values, errors, validity_int_or_None).

    If locked_course is given, category / certificate settings / content are
    taken from the database and any submitted values for them are ignored.
    """
    values = {
        "title": _form("title"), "description": _form("description"),
        "content": _form("content"), "category": _form("category"),
        "certificate_enabled": _form("certificate_enabled"),
        "validity_days": _form("validity_days"),
    }
    if locked_course is not None:
        stored = _course_values(locked_course)
        for key in ("content", "category", "certificate_enabled", "validity_days"):
            values[key] = stored[key]

    errors = {}
    if not values["title"]:
        errors["title"] = "Title is required."
    elif len(values["title"]) > 150:
        errors["title"] = "Title must be 150 characters or fewer."
    elif db.execute("SELECT 1 FROM courses WHERE lower(title) = lower(?) "
                    "AND id != ?", (values["title"], course_id or 0)).fetchone():
        errors["title"] = "A course with this title already exists."

    if not values["description"]:
        errors["description"] = "Description is required."
    elif len(values["description"]) > 500:
        errors["description"] = "Description must be 500 characters or fewer."

    if not values["content"]:
        errors["content"] = "Learning content is required."
    elif len(values["content"]) > 20000:
        errors["content"] = "Content must be 20,000 characters or fewer."

    if values["category"] not in CATEGORIES:
        errors["category"] = "Choose skill or compliance."
    if values["certificate_enabled"] not in ("0", "1"):
        errors["certificate_enabled"] = "Choose Yes or No."

    validity = None
    if values["validity_days"]:
        if values["certificate_enabled"] == "0":
            errors["validity_days"] = "Leave blank when certificates are disabled."
        else:
            validity = _parse_int(values["validity_days"], 1, 3650)
            if validity is None:
                errors["validity_days"] = ("Enter a whole number of days from 1 "
                                           "to 3650, or leave blank for a "
                                           "non-expiring certificate.")
    return values, errors, validity


def _render_course_form(mode, values, errors, status=200, course_id=None,
                        lock_reason=None):
    return render_template("admin/course_form.html", mode=mode, values=values,
                           errors=errors, course_id=course_id,
                           lock_reason=lock_reason), status


@bp.route("/courses")
@admin_required
def courses():
    return render_template("admin/courses.html",
                           rows=_overview(database.get_db()))


@bp.route("/courses/add", methods=("GET", "POST"))
@admin_required
def course_add():
    if request.method == "GET":
        defaults = {"category": "compliance", "certificate_enabled": "1",
                    "validity_days": "365"}      # suggested default
        return _render_course_form("add", defaults, {})
    db = database.get_db()
    values, errors, validity = _read_course_form(db)
    if errors:
        return _render_course_form("add", values, errors, status=400)
    try:
        cursor = db.execute(
            "INSERT INTO courses (title, description, content, category, "
            "certificate_enabled, validity_days, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (values["title"], values["description"], values["content"],
             values["category"], int(values["certificate_enabled"]), validity,
             g.user["id"]))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        errors["title"] = "The course could not be saved. Check the values."
        return _render_course_form("add", values, errors, status=400)
    flash("Course created. Next, configure its assessment.", "success")
    return redirect(url_for("admin.course_detail", course_id=cursor.lastrowid))


@bp.route("/courses/<int:course_id>")
@admin_required
def course_detail(course_id):
    db = database.get_db()
    overview = _overview(db, course_id)
    if not overview:
        abort(404)
    content = db.execute("SELECT content FROM courses WHERE id = ?",
                         (course_id,)).fetchone()["content"]
    return render_template("admin/course_detail.html", course=overview[0],
                           content=content,
                           lock_reason=_course_lock_reason(db, course_id))


@bp.route("/courses/<int:course_id>/edit", methods=("GET", "POST"))
@admin_required
def course_edit(course_id):
    db = database.get_db()
    if request.method == "GET":
        course = _get_course_or_404(db, course_id)
        return _render_course_form(
            "edit", _course_values(course), {}, course_id=course_id,
            lock_reason=_course_lock_reason(db, course_id))

    # POST: take the write lock BEFORE checking the lock state, so an employee
    # starting this course at the same moment cannot slip between our check
    # and our update. (SQLite makes the other request wait for us.)
    db.execute("BEGIN IMMEDIATE")
    course = db.execute("SELECT * FROM courses WHERE id = ?",
                        (course_id,)).fetchone()
    if course is None:
        db.rollback()
        abort(404)
    reason = _course_lock_reason(db, course_id)
    values, errors, validity = _read_course_form(
        db, course_id, locked_course=course if reason else None)

    # Dead-end guard: enabling certificates on a course that already has
    # assignments needs an assessment with questions, but assessments cannot be
    # added once assignments exist. Refuse instead of creating that trap.
    if (not errors and values["certificate_enabled"] == "1"
            and not course["certificate_enabled"]):
        info = _overview(db, course_id)[0]
        if info["enrolled"] and (info["assessment_id"] is None
                                 or info["question_count"] == 0):
            errors["certificate_enabled"] = (
                "This course already has assignments and no assessment "
                "questions, so certificates cannot be enabled.")
    if errors:
        db.rollback()
        return _render_course_form("edit", values, errors, status=400,
                                   course_id=course_id, lock_reason=reason)
    try:
        db.execute(
            "UPDATE courses SET title = ?, description = ?, content = ?, "
            "category = ?, certificate_enabled = ?, validity_days = ? "
            "WHERE id = ?",
            (values["title"], values["description"], values["content"],
             values["category"], int(values["certificate_enabled"]), validity,
             course_id))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        errors["title"] = "The course could not be saved. Check the values."
        return _render_course_form("edit", values, errors, status=400,
                                   course_id=course_id, lock_reason=reason)
    flash("Course updated.", "success")
    return redirect(url_for("admin.course_detail", course_id=course_id))


# ---------------------------------------------------------------------------
# Assessments and questions
# ---------------------------------------------------------------------------
def _get_assessment(db, course_id):
    return db.execute(
        "SELECT id, course_id, title, passing_score FROM assessments "
        "WHERE course_id = ?", (course_id,)).fetchone()


def _assessment_lock_reason(db, course_id, assessment_id=None):
    """Return lock reason string if assessment/questions are locked, else None.

    Locked when:
    - Any result exists for the assessment; OR
    - Any enrollment for the course has status 'learning_completed' or 'completed'.
    """
    if assessment_id is not None:
        if db.execute(
            "SELECT 1 FROM results WHERE assessment_id = ? LIMIT 1",
            (assessment_id,),
        ).fetchone():
            return ("Attempts exist for this assessment, so its settings and "
                    "questions can no longer be changed.")

    progressed = db.execute(
        "SELECT COUNT(*) FROM enrollments "
        "WHERE course_id = ? AND status IN ('learning_completed', 'completed')",
        (course_id,),
    ).fetchone()[0]
    if progressed:
        who = ("1 assigned employee has" if progressed == 1
               else f"{progressed} assigned employees have")
        return (f"{who} completed learning for this course, so the assessment "
                "and its questions are locked.")
    return None


def _enrollment_count(db, course_id):
    return db.execute("SELECT COUNT(*) FROM enrollments WHERE course_id = ?",
                      (course_id,)).fetchone()[0]


def _read_question_form():
    values = {k: _form(k) for k in ("question_text", "option_a", "option_b",
                                    "option_c", "option_d")}
    values["correct_option"] = _form("correct_option").upper()
    errors = {}
    labels = {"question_text": ("Question text", 500), "option_a": ("Option A", 200),
              "option_b": ("Option B", 200), "option_c": ("Option C", 200),
              "option_d": ("Option D", 200)}
    for key, (label, limit) in labels.items():
        if not values[key]:
            errors[key] = f"{label} is required."
        elif len(values[key]) > limit:
            errors[key] = f"{label} must be {limit} characters or fewer."
    if values["correct_option"] not in ("A", "B", "C", "D"):
        errors["correct_option"] = "Choose A, B, C or D."
    return values, errors


def _render_assessment_page(db, course, assessment, values=None, errors=None,
                            qvalues=None, qerrors=None, status=200):
    questions = []
    lock_reason = _assessment_lock_reason(
        db, course["id"], assessment["id"] if assessment else None
    )
    if assessment:
        questions = db.execute(
            "SELECT id, question_text, option_a, option_b, option_c, option_d, "
            "correct_option FROM questions WHERE assessment_id = ? ORDER BY id",
            (assessment["id"],)).fetchall()
    if values is None:
        values = ({"title": assessment["title"],
                   "passing_score": str(assessment["passing_score"])}
                  if assessment else
                  {"title": course["title"] + " Assessment",
                   "passing_score": "70"})
    return render_template(
        "admin/assessment_form.html", course=course, assessment=assessment,
        questions=questions, has_results=bool(lock_reason),
        lock_reason=lock_reason,
        has_enrollments=_enrollment_count(db, course["id"]) > 0,
        values=values, errors=errors or {},
        qvalues=qvalues or {}, qerrors=qerrors or {}), status


@bp.route("/assessments")
@admin_required
def assessments():
    db = database.get_db()
    rows = _overview(db)
    for row in rows:
        row["lock_reason"] = _assessment_lock_reason(
            db, row["id"], row["assessment_id"]
        )
    return render_template("admin/assessments.html", rows=rows)


@bp.route("/assessments/<int:course_id>", methods=("GET", "POST"))
@admin_required
def assessment_configure(course_id):
    db = database.get_db()
    course = _get_course_or_404(db, course_id)
    assessment = _get_assessment(db, course_id)
    if request.method == "GET":
        return _render_assessment_page(db, course, assessment)

    values = {"title": _form("title"), "passing_score": _form("passing_score")}
    errors = {}
    if not values["title"]:
        errors["title"] = "Assessment title is required."
    elif len(values["title"]) > 150:
        errors["title"] = "Title must be 150 characters or fewer."
    score = _parse_int(values["passing_score"], 1, 100)
    if score is None:
        errors["passing_score"] = "Enter a whole number from 1 to 100."
    if errors:
        return _render_assessment_page(db, course, assessment, values=values,
                                       errors=errors, status=400)

    here = redirect(url_for("admin.assessment_configure", course_id=course_id))
    try:
        db.execute("BEGIN IMMEDIATE")
        course = db.execute("SELECT * FROM courses WHERE id = ?",
                            (course_id,)).fetchone()
        if course is None:
            db.rollback()
            abort(404)
        assessment = _get_assessment(db, course_id)
        lock_reason = _assessment_lock_reason(
            db, course_id, assessment["id"] if assessment else None
        )
        if lock_reason:
            db.rollback()
            flash(lock_reason, "danger")
            return here

        if assessment:
            db.execute("UPDATE assessments SET title = ?, passing_score = ? "
                       "WHERE id = ? AND course_id = ?",
                       (values["title"], score, assessment["id"], course_id))
            message = "Assessment settings updated."
        else:
            if _enrollment_count(db, course_id) > 0:
                db.rollback()
                flash("This course already has assignments. Configure "
                      "assessments before assigning training.", "danger")
                return here
            db.execute("INSERT INTO assessments (course_id, title, passing_score) "
                       "VALUES (?, ?, ?)", (course_id, values["title"], score))
            message = "Assessment created. Now add its questions."
        db.commit()
    except sqlite3.Error:
        if db.in_transaction:
            db.rollback()
        flash("The assessment could not be saved.", "danger")
        return here
    flash(message, "success")
    return here


@bp.route("/assessments/<int:course_id>/questions/add", methods=("POST",))
@admin_required
def assessment_question_add(course_id):
    db = database.get_db()
    course = _get_course_or_404(db, course_id)
    assessment = _get_assessment(db, course_id)
    if assessment is None:
        abort(404)
    here = redirect(url_for("admin.assessment_configure", course_id=course_id))

    values, errors = _read_question_form()
    if errors:
        return _render_assessment_page(db, course, assessment, qvalues=values,
                                       qerrors=errors, status=400)
    try:
        db.execute("BEGIN IMMEDIATE")
        assessment = _get_assessment(db, course_id)
        if assessment is None:
            db.rollback()
            abort(404)
        lock_reason = _assessment_lock_reason(db, course_id, assessment["id"])
        if lock_reason:
            db.rollback()
            flash(lock_reason, "danger")
            return here

        db.execute(
            "INSERT INTO questions (assessment_id, question_text, option_a, "
            "option_b, option_c, option_d, correct_option) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (assessment["id"], values["question_text"], values["option_a"],
             values["option_b"], values["option_c"], values["option_d"],
             values["correct_option"]))
        db.commit()
    except sqlite3.Error:
        if db.in_transaction:
            db.rollback()
        flash("The question could not be saved.", "danger")
        return here
    flash("Question added.", "success")
    return here


def _get_question_or_404(db, question_id):
    """Question plus the course it belongs to (through its assessment)."""
    question = db.execute(
        "SELECT q.id, q.assessment_id, q.question_text, q.option_a, q.option_b, "
        "q.option_c, q.option_d, q.correct_option, a.course_id, "
        "c.title AS course_title "
        "FROM questions q JOIN assessments a ON a.id = q.assessment_id "
        "JOIN courses c ON c.id = a.course_id WHERE q.id = ?",
        (question_id,)).fetchone()
    if question is None:
        abort(404)
    return question


@bp.route("/questions/<int:question_id>/edit", methods=("GET", "POST"))
@admin_required
def assessment_question_edit(question_id):
    db = database.get_db()
    question = _get_question_or_404(db, question_id)
    back = redirect(url_for("admin.assessment_configure",
                            course_id=question["course_id"]))
    lock_reason = _assessment_lock_reason(
        db, question["course_id"], question["assessment_id"]
    )
    if lock_reason:
        flash(lock_reason, "danger")
        return back
    if request.method == "GET":
        return render_template("admin/question_form.html", question=question,
                               values=dict(question), errors={})
    values, errors = _read_question_form()
    if errors:
        return render_template("admin/question_form.html", question=question,
                               values=values, errors=errors), 400
    try:
        db.execute("BEGIN IMMEDIATE")
        question = _get_question_or_404(db, question_id)
        lock_reason = _assessment_lock_reason(
            db, question["course_id"], question["assessment_id"]
        )
        if lock_reason:
            db.rollback()
            flash(lock_reason, "danger")
            return back

        db.execute(
            "UPDATE questions SET question_text = ?, option_a = ?, option_b = ?, "
            "option_c = ?, option_d = ?, correct_option = ? "
            "WHERE id = ? AND assessment_id = ?",
            (values["question_text"], values["option_a"], values["option_b"],
             values["option_c"], values["option_d"], values["correct_option"],
             question_id, question["assessment_id"]))
        db.commit()
    except sqlite3.Error:
        if db.in_transaction:
            db.rollback()
        flash("The question could not be saved.", "danger")
        return back
    flash("Question updated.", "success")
    return back


@bp.route("/questions/<int:question_id>/delete", methods=("POST",))
@admin_required
def assessment_question_delete(question_id):
    db = database.get_db()
    question = _get_question_or_404(db, question_id)
    back = redirect(url_for("admin.assessment_configure",
                            course_id=question["course_id"]))
    try:
        db.execute("BEGIN IMMEDIATE")
        question = _get_question_or_404(db, question_id)
        lock_reason = _assessment_lock_reason(
            db, question["course_id"], question["assessment_id"]
        )
        if lock_reason:
            db.rollback()
            flash(lock_reason, "danger")
            return back

        remaining = db.execute(
            "SELECT COUNT(*) FROM questions WHERE assessment_id = ?",
            (question["assessment_id"],)).fetchone()[0]
        if remaining <= 1 and _enrollment_count(db, question["course_id"]) > 0:
            db.rollback()
            flash("The final question cannot be removed while the course has "
                  "assignments.", "danger")
            return back

        db.execute("DELETE FROM questions WHERE id = ? AND assessment_id = ?",
                   (question_id, question["assessment_id"]))
        db.commit()
    except sqlite3.Error:
        if db.in_transaction:
            db.rollback()
        flash("The question could not be removed.", "danger")
        return back
    flash("Question removed.", "success")
    return back


# ---------------------------------------------------------------------------
# Assignments
# ---------------------------------------------------------------------------
def _render_assignments(status=200, values=None, errors=None):
    db = database.get_db()
    today = datetime.now(timezone.utc).date().isoformat()
    f_employee = request.args.get("employee", type=int)
    f_course = request.args.get("course", type=int)
    f_status = request.args.get("status", "")

    # Each WHERE fragment is a fixed string; user input only goes in params.
    where, params = [], [today]          # first "?" is the overdue column
    if f_employee:
        where.append("e.user_id = ?")
        params.append(f_employee)
    if f_course:
        where.append("e.course_id = ?")
        params.append(f_course)
    if f_status in STATUSES:
        where.append("e.status = ?")
        params.append(f_status)
    elif f_status == "overdue":
        where.append("(e.completed_at IS NULL AND e.status != 'completed' "
                     "AND e.due_date IS NOT NULL AND e.due_date < ?)")
        params.append(today)
    sql = ASSIGNMENT_SELECT
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY e.assigned_at DESC, e.id DESC"
    rows = db.execute(sql, params).fetchall()

    employee_options = db.execute(
        "SELECT id, name, department FROM users WHERE role = 'employee' "
        "ORDER BY name COLLATE NOCASE").fetchall()
    return render_template(
        "admin/assignments.html", rows=rows, employee_options=employee_options,
        course_options=_overview(db), values=values or {}, errors=errors or {},
        filters={"employee": f_employee, "course": f_course, "status": f_status},
        today=today), status


@bp.route("/assignments", methods=("GET", "POST"))
@admin_required
def assignments():
    if request.method == "GET":
        return _render_assignments()

    db = database.get_db()
    values = {"employee_id": _form("employee_id"),
              "course_id": _form("course_id"), "due_date": _form("due_date")}
    errors = {}

    employee_id = _parse_int(values["employee_id"], 1, 10**9)
    employee = None
    if employee_id:
        employee = db.execute("SELECT id FROM users WHERE id = ? AND "
                              "role = 'employee'", (employee_id,)).fetchone()
    if employee is None:
        errors["employee_id"] = "Select a valid employee."

    course_id = _parse_int(values["course_id"], 1, 10**9)
    found = _overview(db, course_id) if course_id else []
    if not found:
        errors["course_id"] = "Select a valid course."
    elif not found[0]["ready"]:
        errors["course_id"] = ("This course is not ready for assignment. "
                               + found[0]["not_ready_reason"])

    due_date, deadline_error = _parse_deadline(values["due_date"])
    if deadline_error:
        errors["due_date"] = deadline_error

    duplicate = "This employee is already assigned to this course."
    if not errors and db.execute(
            "SELECT 1 FROM enrollments WHERE user_id = ? AND course_id = ?",
            (employee_id, course_id)).fetchone():
        errors["course_id"] = duplicate
    if errors:
        return _render_assignments(400, values, errors)

    try:
        db.execute("INSERT INTO enrollments (user_id, course_id, due_date) "
                   "VALUES (?, ?, ?)",     # status defaults to 'not_started'
                   (employee_id, course_id, due_date))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return _render_assignments(400, values, {"course_id": duplicate})
    flash("Training assigned.", "success")
    return redirect(url_for("admin.assignments"))


# ---------------------------------------------------------------------------
# Assessment Results (Phase 8 — read-only)
# ---------------------------------------------------------------------------
@bp.route("/results")
@admin_required
def results():
    db = database.get_db()
    f_employee = request.args.get("employee", type=int)
    f_course = request.args.get("course", type=int)
    f_outcome = request.args.get("outcome", "")

    where, params = [], []
    if f_employee:
        where.append("u.id = ?")
        params.append(f_employee)
    if f_course:
        where.append("c.id = ?")
        params.append(f_course)
    if f_outcome == "passed":
        where.append("r.passed = 1")
    elif f_outcome == "failed":
        where.append("r.passed = 0")

    sql = (
        "SELECT r.id, r.correct_answers, r.total_questions, r.score, "
        "r.passed, r.attempted_at, "
        "u.id AS employee_id, u.name AS employee_name, u.department, "
        "c.id AS course_id, c.title AS course_title, "
        "a.title AS assessment_title, a.passing_score "
        "FROM results r "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "JOIN users u ON u.id = e.user_id "
        "JOIN assessments a ON a.id = r.assessment_id "
        "JOIN courses c ON c.id = e.course_id "
    )
    if where:
        sql += "WHERE " + " AND ".join(where) + " "
    sql += "ORDER BY r.attempted_at DESC, r.id DESC"
    rows = [dict(r) for r in db.execute(sql, params).fetchall()]

    employee_options = db.execute(
        "SELECT id, name, department FROM users WHERE role = 'employee' "
        "ORDER BY name COLLATE NOCASE"
    ).fetchall()
    course_options = db.execute(
        "SELECT c.id, c.title FROM courses c "
        "JOIN assessments a ON a.course_id = c.id "
        "ORDER BY c.title COLLATE NOCASE"
    ).fetchall()
    return render_template(
        "admin/results.html",
        rows=rows,
        employee_options=employee_options,
        course_options=course_options,
        filters={"employee": f_employee, "course": f_course, "outcome": f_outcome},
    )


# ---------------------------------------------------------------------------
# Certifications (Phase 9 — read-only)
# ---------------------------------------------------------------------------
CERT_STATUSES = ("valid", "non_expiring", "expiring_soon", "expired")

CERTIFICATION_SELECT = (
    "SELECT cert.id, cert.certificate_code, cert.result_id, "
    "cert.issued_date, cert.expiry_date, "
    "r.score, r.correct_answers, r.total_questions, "
    "u.id AS employee_id, u.name AS employee_name, u.department, "
    "c.id AS course_id, c.title AS course_title, c.category AS course_category, "
    "a.title AS assessment_title "
    "FROM certifications cert "
    "JOIN results r ON r.id = cert.result_id "
    "JOIN enrollments e ON e.id = r.enrollment_id "
    "JOIN users u ON u.id = e.user_id "
    "JOIN courses c ON c.id = e.course_id "
    "JOIN assessments a ON a.id = r.assessment_id "
)


def _enrich_certificate(row):
    item = dict(row)
    item["cert_status"], item["remaining_days"] = (
        certification_service.calculate_certificate_status(item["expiry_date"])
    )
    return item


@bp.route("/certifications")
@admin_required
def certifications():
    db = database.get_db()
    f_employee = request.args.get("employee", type=int)
    f_course = request.args.get("course", type=int)
    f_status = request.args.get("status", "")

    all_rows = db.execute(
        CERTIFICATION_SELECT + "ORDER BY cert.issued_date DESC, cert.id DESC"
    ).fetchall()
    all_items = [_enrich_certificate(r) for r in all_rows]

    # Mutually exclusive summary counts across all issued certificates.
    stats = {
        "total": len(all_items),
        "valid": sum(
            1 for i in all_items if i["cert_status"] in ("valid", "non_expiring")
        ),
        "expiring_soon": sum(
            1 for i in all_items if i["cert_status"] == "expiring_soon"
        ),
        "expired": sum(1 for i in all_items if i["cert_status"] == "expired"),
    }

    rows = [
        item
        for item in all_items
        if (not f_employee or item["employee_id"] == f_employee)
        and (not f_course or item["course_id"] == f_course)
        and (f_status not in CERT_STATUSES or item["cert_status"] == f_status)
    ]

    employee_options = db.execute(
        "SELECT id, name, department FROM users WHERE role = 'employee' "
        "ORDER BY name COLLATE NOCASE"
    ).fetchall()
    course_options = db.execute(
        "SELECT id, title FROM courses WHERE certificate_enabled = 1 "
        "ORDER BY title COLLATE NOCASE"
    ).fetchall()
    return render_template(
        "admin/certifications.html",
        rows=rows,
        stats=stats,
        employee_options=employee_options,
        course_options=course_options,
        filters={"employee": f_employee, "course": f_course, "status": f_status},
    )


@bp.route("/certifications/<int:certificate_id>")
@admin_required
def certificate_detail(certificate_id):
    db = database.get_db()
    row = db.execute(
        CERTIFICATION_SELECT + "WHERE cert.id = ?",
        (certificate_id,),
    ).fetchone()
    if row is None:
        abort(404)
    return render_template(
        "admin/certificate_detail.html",
        cert=_enrich_certificate(row),
    )


# ---------------------------------------------------------------------------
# Compliance & Performance Analytics (Phase 10)
# ---------------------------------------------------------------------------
@bp.route("/compliance")
@admin_required
def compliance():
    db = database.get_db()
    f_employee = request.args.get("employee", type=int)
    f_department = request.args.get("department", "").strip()
    f_status = request.args.get("status", "").strip()

    org = compliance_service.get_organization_compliance(db)
    all_employees = org["employees"]

    departments = sorted(
        {e["department"] for e in all_employees if e["department"]},
        key=str.lower,
    )

    rows = [
        emp
        for emp in all_employees
        if (not f_employee or emp["id"] == f_employee)
        and (not f_department or (emp["department"] or "") == f_department)
        and (f_status not in compliance_service.COMPLIANCE_PRECEDENCE or emp["overall_status"] == f_status)
    ]

    return render_template(
        "admin/compliance.html",
        org=org,
        rows=rows,
        employee_options=all_employees,
        departments=departments,
        filters={
            "employee": f_employee,
            "department": f_department,
            "status": f_status,
        },
    )


@bp.route("/analytics")
@admin_required
def analytics():
    db = database.get_db()
    data = analytics_service.get_organization_analytics(db)
    return render_template("admin/analytics.html", data=data)