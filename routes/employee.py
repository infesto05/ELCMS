"""Employee Blueprint (Phase 7): dashboard, My Learning, start and complete.

Every route uses @employee_required. Every enrollment query is filtered by
g.user["id"], so one employee can never read or change another's training
(no IDOR). The ID in these URLs is the ENROLLMENT id, not the course id.

Allowed status transitions (enforced by conditional UPDATEs):
    not_started        -> in_progress          (Start)
    in_progress        -> learning_completed   (Complete, course has a ready assessment)
    in_progress        -> completed            (Complete, no assessment, no certificate)
Nothing ever moves backwards. Assessments and certificates come in later phases.

Date convention: assigned_at / completed_at are UTC (SQLite CURRENT_TIMESTAMP).
due_date is a plain calendar date compared with the server's local date.today().
"""
import sqlite3
from datetime import date

from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   url_for)
from flask import request

import database
from utils.decorators import employee_required

bp = Blueprint("employee", __name__, url_prefix="/employee")

STATUSES = ("not_started", "in_progress", "learning_completed", "completed")
CATEGORIES = ("skill", "compliance")

# Workflow MILESTONES, not reading progress.
PROGRESS = {"not_started": 0, "in_progress": 50,
            "learning_completed": 75, "completed": 100}
ACTION_LABELS = {"not_started": "Start Learning",
                 "in_progress": "Continue Learning",
                 "learning_completed": "View Learning",
                 "completed": "Review Learning"}

# Fixed SQL fragments (never built from user input). "?" = today's date.
OVERDUE_SQL = ("(e.status != 'completed' AND e.due_date IS NOT NULL "
               "AND e.due_date < ?)")
COLUMNS = (
    "e.id, e.status, e.assigned_at, e.due_date, e.completed_at, "
    "c.title, c.description, c.category, c.certificate_enabled, "
    "c.validity_days, a.id AS assessment_id, a.passing_score, "
    "(SELECT COUNT(*) FROM questions q WHERE q.assessment_id = a.id) "
    "AS question_count, " + OVERDUE_SQL + " AS overdue ")
FROM_CLAUSE = ("FROM enrollments e JOIN courses c ON c.id = e.course_id "
               "LEFT JOIN assessments a ON a.course_id = c.id ")

_NOT_IN_PROGRESS = {
    "not_started": ("warning",
                    "Start the course before marking learning as completed."),
    "learning_completed": ("info", "Learning was already marked as completed. "
                                   "Your assessment is pending."),
    "completed": ("info", "This training is already completed."),
}


def _today():
    return date.today().isoformat()


def completion_target(item):
    """What should 'Mark learning as completed' do for this course?

    Returns (new_status, None) or (None, reason_it_cannot_be_completed).
    """
    if item["assessment_id"] is not None:
        if item["question_count"] == 0:
            return None, "The assessment has no questions."
        return "learning_completed", None      # rule A
    if item["certificate_enabled"]:
        return None, "A certificate needs an assessment."   # rule C
    return "completed", None                    # rule B


def _prepare(row):
    """Turn a DB row into a dict with the extra fields the templates need."""
    item = dict(row)
    item["progress"] = PROGRESS[item["status"]]
    item["action_label"] = ACTION_LABELS[item["status"]]
    item["has_assessment"] = item["assessment_id"] is not None
    item["assessment_ready"] = (item["has_assessment"]
                                and item["question_count"] > 0)
    item["completion_target"], item["completion_problem"] = \
        completion_target(item)
    return item


def _fetch_list(db, conditions=(), params=(),
                order="e.assigned_at DESC, e.id DESC", limit=None):
    """The signed-in employee's enrollments, newest first by default."""
    sql = "SELECT " + COLUMNS + FROM_CLAUSE + "WHERE e.user_id = ?"
    for fragment in conditions:          # fixed strings from this file only
        sql += " AND " + fragment
    sql += " ORDER BY " + order
    if limit:
        sql += " LIMIT " + str(int(limit))
    args = [_today(), g.user["id"], *params]   # first "?" is the overdue column
    return [_prepare(r) for r in db.execute(sql, args).fetchall()]


def _load_owned(db, enrollment_id):
    """One enrollment by id AND owner. None if missing or not the user's."""
    row = db.execute(
        "SELECT c.content, " + COLUMNS + FROM_CLAUSE +
        "WHERE e.id = ? AND e.user_id = ?",
        (_today(), enrollment_id, g.user["id"])).fetchone()
    return _prepare(row) if row else None


# ---------------------------------------------------------------------------
@bp.route("/dashboard")
@employee_required
def dashboard():
    db = database.get_db()
    row = db.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(status = 'not_started'), 0) AS not_started, "
        "COALESCE(SUM(status = 'in_progress'), 0) AS in_progress, "
        "COALESCE(SUM(status = 'learning_completed'), 0) AS learning_completed, "
        "COALESCE(SUM(status = 'completed'), 0) AS completed, "
        "COALESCE(SUM(status != 'completed' AND due_date IS NOT NULL "
        "             AND due_date < ?), 0) AS overdue "
        "FROM enrollments WHERE user_id = ?",
        (_today(), g.user["id"])).fetchone()
    stats = dict(row)
    # Zero-denominator safe: no enrollments -> 0.0
    stats["completion_pct"] = (round(stats["completed"] / stats["total"] * 100, 1)
                               if stats["total"] else 0.0)

    upcoming = _fetch_list(
        db, ("e.status != 'completed'", "e.due_date IS NOT NULL",
             "e.due_date >= ?"), (_today(),), "e.due_date, e.id", 5)
    overdue = _fetch_list(db, (OVERDUE_SQL,), (_today(),), "e.due_date, e.id", 5)
    recent = _fetch_list(db, limit=5)
    return render_template("employee/dashboard.html", stats=stats,
                           upcoming=upcoming, overdue=overdue, recent=recent)


@bp.route("/courses")
@employee_required
def courses():
    category = request.args.get("category", "")
    status = request.args.get("status", "")
    conditions, params = [], []
    if category in CATEGORIES:
        conditions.append("c.category = ?")
        params.append(category)
    if status in STATUSES:
        conditions.append("e.status = ?")
        params.append(status)
    elif status == "overdue":
        conditions.append(OVERDUE_SQL)
        params.append(_today())
    items = _fetch_list(database.get_db(), conditions, params)
    return render_template("employee/courses.html", items=items,
                           filters={"category": category, "status": status})


@bp.route("/courses/<int:enrollment_id>")
@employee_required
def course_detail(enrollment_id):
    """Read-only: a GET never changes the enrollment."""
    item = _load_owned(database.get_db(), enrollment_id)
    if item is None:
        abort(404)
    # The learning content is only revealed after the employee starts.
    content = item["content"] if item["status"] != "not_started" else None
    return render_template("employee/course_detail.html", course=item,
                           content=content)


@bp.route("/courses/<int:enrollment_id>/start", methods=("POST",))
@employee_required
def course_start(enrollment_id):
    db = database.get_db()
    if _load_owned(db, enrollment_id) is None:
        abort(404)                                  # missing or not yours
    back = redirect(url_for("employee.course_detail",
                            enrollment_id=enrollment_id))
    try:
        # Conditional UPDATE: only a not_started row owned by this user changes.
        cursor = db.execute(
            "UPDATE enrollments SET status = 'in_progress' "
            "WHERE id = ? AND user_id = ? AND status = 'not_started'",
            (enrollment_id, g.user["id"]))
        db.commit()
    except sqlite3.Error:
        db.rollback()
        flash("Something went wrong. Please try again.", "danger")
        return back
    if cursor.rowcount == 1:
        flash("Course started. Good luck!", "success")
    else:
        flash("This course was already started, so nothing was changed.", "info")
    return back


@bp.route("/courses/<int:enrollment_id>/complete", methods=("POST",))
@employee_required
def course_complete(enrollment_id):
    db = database.get_db()
    back = redirect(url_for("employee.course_detail",
                            enrollment_id=enrollment_id))
    try:
        # Take the write lock first, so the course configuration we read
        # cannot change before our UPDATE (an admin edit waits for us).
        db.execute("BEGIN IMMEDIATE")
        item = _load_owned(db, enrollment_id)
        if item is None:
            db.rollback()
            abort(404)

        if item["status"] != "in_progress":           # rules E and F
            db.rollback()
            level, text = _NOT_IN_PROGRESS[item["status"]]
            flash(text, level)
            return back

        target = item["completion_target"]
        if target is None:                            # rules C and D
            db.rollback()
            flash("This course cannot be completed yet. Its configuration "
                  "needs administrator attention.", "warning")
            return back

        if target == "completed":                     # rule B
            # COALESCE keeps an existing completed_at (never overwritten).
            sql = ("UPDATE enrollments SET status = 'completed', "
                   "completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP) "
                   "WHERE id = ? AND user_id = ? AND status = 'in_progress'")
        else:                                         # rule A: no completed_at
            sql = ("UPDATE enrollments SET status = 'learning_completed' "
                   "WHERE id = ? AND user_id = ? AND status = 'in_progress'")
        cursor = db.execute(sql, (enrollment_id, g.user["id"]))
        db.commit()
    except sqlite3.Error:
        db.rollback()
        flash("Something went wrong. Please try again.", "danger")
        return back

    if cursor.rowcount != 1:
        flash("Nothing was changed.", "info")
    elif target == "completed":
        flash("Training completed. Well done!", "success")
    else:
        flash("Learning completed. Your assessment is now pending.", "success")
    return back