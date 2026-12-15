"""Employee Blueprint (Phases 7–10): dashboard, My Learning, assessments, results, certifications, renewals, reminders.

Every route uses @employee_required. Every enrollment, result, and certificate
query is filtered by g.user["id"], so one employee can never read or change
another's training (no IDOR). Employee learning and assessment routes use
ENROLLMENT id, not course id.

Allowed status transitions (enforced by conditional UPDATEs):
    not_started        -> in_progress          (Start)
    in_progress        -> learning_completed   (Complete, course has a ready assessment)
    in_progress        -> completed            (Complete, no assessment, no certificate)
    learning_completed -> completed            (Pass assessment)
    completed          -> learning_completed   (Initiate certificate renewal)
completed          -> not_started          (Initiate eligible certificate renewal)
"""
import sqlite3
from datetime import datetime, timezone

from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

import database
from services import analytics as analytics_service
from services import assessment as assessment_service
from services import certification as certification_service
from services import compliance as compliance_service
from services import renewal as renewal_service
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

# Fixed SQL fragments (never built from user input). "?" = today's UTC date.
# Active renewals have e.completed_at IS NOT NULL and are not treated as overdue.
OVERDUE_SQL = (
    "(e.completed_at IS NULL AND e.status != 'completed' "
    "AND e.due_date IS NOT NULL AND e.due_date < ?)"
)
COLUMNS = (
    "e.id, e.status, e.assigned_at, e.due_date, e.completed_at, "
    "e.renewal_started_at, "
    "c.title, c.description, c.category, c.certificate_enabled, "
    "c.validity_days, a.id AS assessment_id, a.title AS assessment_title, "
    "a.passing_score, "
    "(SELECT COUNT(*) FROM questions q WHERE q.assessment_id = a.id) "
    "AS question_count, "
    "(SELECT COUNT(*) FROM results r WHERE r.enrollment_id = e.id "
    " AND (e.renewal_started_at IS NULL "
    "      OR r.attempted_at > e.renewal_started_at)) "
    "AS attempt_count, "
    "(SELECT r.score FROM results r WHERE r.enrollment_id = e.id "
    " AND (e.renewal_started_at IS NULL "
    "      OR r.attempted_at > e.renewal_started_at) "
    " ORDER BY r.attempted_at DESC, r.id DESC LIMIT 1) AS latest_score, "
    "(SELECT r.id FROM results r WHERE r.enrollment_id = e.id AND r.passed = 1 "
    " AND (e.renewal_started_at IS NULL "
    "      OR r.attempted_at > e.renewal_started_at) "
    " ORDER BY r.attempted_at DESC, r.id DESC LIMIT 1) AS passing_result_id, "
    "(SELECT cert.id FROM certifications cert "
    " JOIN results r3 ON r3.id = cert.result_id "
    " WHERE r3.enrollment_id = e.id "
    " ORDER BY cert.issued_date DESC, cert.id DESC LIMIT 1) AS certificate_id, "
    "(SELECT cert.certificate_code FROM certifications cert "
    " JOIN results r3 ON r3.id = cert.result_id "
    " WHERE r3.enrollment_id = e.id "
    " ORDER BY cert.issued_date DESC, cert.id DESC LIMIT 1) AS certificate_code, "
    "(SELECT cert.id FROM certifications cert "
    " JOIN results r3 ON r3.id = cert.result_id "
    " WHERE r3.enrollment_id = e.id "
    " ORDER BY cert.issued_date DESC, cert.id DESC LIMIT 1) AS latest_certificate_id, "
    "(SELECT cert.certificate_code FROM certifications cert "
    " JOIN results r3 ON r3.id = cert.result_id "
    " WHERE r3.enrollment_id = e.id "
    " ORDER BY cert.issued_date DESC, cert.id DESC LIMIT 1) AS latest_certificate_code, "
    "(SELECT cert.expiry_date FROM certifications cert "
    " JOIN results r3 ON r3.id = cert.result_id "
    " WHERE r3.enrollment_id = e.id "
    " ORDER BY cert.issued_date DESC, cert.id DESC LIMIT 1) AS latest_certificate_expiry, "
    + OVERDUE_SQL + " AS overdue "
)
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
    return datetime.now(timezone.utc).date().isoformat()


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
    item["renewal_in_progress"] = item["renewal_started_at"] is not None
    item["completed_late"] = compliance_service.is_completed_late(item)
    if item["latest_certificate_id"] is not None:
        item["latest_cert_status"], item["latest_cert_remaining"] = (
            certification_service.calculate_certificate_status(
                item["latest_certificate_expiry"]
            )
        )
    else:
        item["latest_cert_status"] = None
        item["latest_cert_remaining"] = None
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
    stats, reminders = analytics_service.get_employee_overview_metrics(
        db, g.user["id"]
    )
    upcoming = _fetch_list(
        db, ("e.status != 'completed'", "e.due_date IS NOT NULL",
             "e.due_date >= ?"), (_today(),), "e.due_date, e.id", 5)
    overdue = _fetch_list(db, (OVERDUE_SQL,), (_today(),), "e.due_date, e.id", 5)
    recent = _fetch_list(db, limit=5)
    return render_template("employee/dashboard.html", stats=stats,
                           reminders=reminders, upcoming=upcoming,
                           overdue=overdue, recent=recent)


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
    content = item["content"] if item["status"] != "not_started" else None
    return render_template("employee/course_detail.html", course=item,
                           content=content)


@bp.route("/courses/<int:enrollment_id>/start", methods=("POST",))
@employee_required
def course_start(enrollment_id):
    db = database.get_db()
    if _load_owned(db, enrollment_id) is None:
        abort(404)
    back = redirect(url_for("employee.course_detail",
                            enrollment_id=enrollment_id))
    try:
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
        db.execute("BEGIN IMMEDIATE")
        item = _load_owned(db, enrollment_id)
        if item is None:
            db.rollback()
            abort(404)

        if item["status"] != "in_progress":
            db.rollback()
            level, text = _NOT_IN_PROGRESS[item["status"]]
            flash(text, level)
            return back

        target = item["completion_target"]
        if target is None:
            db.rollback()
            flash("This course cannot be completed yet. Its configuration "
                  "needs administrator attention.", "warning")
            return back

        if target == "completed":
            sql = ("UPDATE enrollments SET status = 'completed', "
                   "completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP) "
                   "WHERE id = ? AND user_id = ? AND status = 'in_progress'")
        else:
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
        flash("Learning completed. Your assessment is now available.", "success")
    return back


# ---------------------------------------------------------------------------
# Assessments and Results (Phase 8)
# ---------------------------------------------------------------------------
@bp.route("/assessments")
@employee_required
def assessments():
    """List assessments belonging only to the employee's assigned courses."""
    items = _fetch_list(
        database.get_db(),
        conditions=("a.id IS NOT NULL",),
        order="e.due_date IS NULL, e.due_date ASC, e.id DESC",
    )
    return render_template("employee/assessments.html", items=items)


def _redirect_unavailable(enrollment_id, err):
    flash(err.message, "info" if err.redirect_target in ("result_detail", "results") else "warning")
    if err.redirect_target == "result_detail" and err.result_id:
        return redirect(url_for("employee.result_detail", result_id=err.result_id))
    if err.redirect_target == "results":
        return redirect(url_for("employee.results"))
    return redirect(url_for("employee.course_detail", enrollment_id=enrollment_id))


@bp.route("/assessment/<int:enrollment_id>", methods=("GET", "POST"))
@employee_required
def assessment_attend(enrollment_id):
    """Attend (GET) or submit (POST) an assessment using enrollment_id."""
    db = database.get_db()
    context = assessment_service.get_assessment_context(
        db, g.user["id"], enrollment_id
    )
    if context is None:
        abort(404)

    if request.method == "GET":
        try:
            assessment_service.check_attendance_eligibility(context)
        except assessment_service.AssessmentUnavailableError as err:
            return _redirect_unavailable(enrollment_id, err)

        questions = assessment_service.get_questions_for_display(
            db, context["assessment_id"]
        )
        return render_template(
            "employee/assessment.html",
            context=context,
            questions=questions,
            selected={},
            error_message=None,
        )

    # POST: grade and persist transactionally.
    try:
        outcome = assessment_service.submit_assessment(
            db, g.user["id"], enrollment_id, request.form
        )
    except assessment_service.EnrollmentNotFound:
        abort(404)
    except assessment_service.AssessmentUnavailableError as err:
        return _redirect_unavailable(enrollment_id, err)
    except assessment_service.SubmissionValidationError as err:
        questions = assessment_service.get_questions_for_display(
            db, context["assessment_id"]
        )
        return (
            render_template(
                "employee/assessment.html",
                context=context,
                questions=questions,
                selected=err.selected_answers,
                error_message=err.message,
            ),
            400,
        )
    except sqlite3.Error:
        flash("Could not record your assessment attempt. Please try again.", "danger")
        return redirect(url_for("employee.assessment_attend", enrollment_id=enrollment_id))

    if outcome.passed:
        if outcome.certificate_enabled and outcome.certificate_code:
            if outcome.was_renewal:
                flash(
                    f"Assessment passed! Certificate {outcome.certificate_code} has been issued for your renewal.",
                    "success",
                )
            else:
                flash(
                    f"Assessment passed! Certificate {outcome.certificate_code} has been issued.",
                    "success",
                )
        elif outcome.certificate_enabled:
            flash("Assessment passed! Your certificate is available in My Certificates.", "success")
        else:
            flash("Assessment passed! Your training is now completed.", "success")
    else:
        flash(
            f"Assessment submitted ({outcome.score:.1f}%). Passing score is "
            f"{outcome.passing_score}%. You may retry the assessment.",
            "warning",
        )
    return redirect(url_for("employee.result_detail", result_id=outcome.result_id))


@bp.route("/results")
@employee_required
def results():
    """Display all assessment attempts belonging to the signed-in employee."""
    db = database.get_db()
    rows = db.execute(
        "SELECT r.id, r.enrollment_id, r.correct_answers, r.total_questions, "
        "r.score, r.passed, r.attempted_at, "
        "e.status AS enrollment_status, "
        "c.title AS course_title, c.certificate_enabled, "
        "a.title AS assessment_title, a.passing_score, "
        "cert.id AS certificate_id, cert.certificate_code "
        "FROM results r "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "JOIN assessments a ON a.id = r.assessment_id "
        "JOIN courses c ON c.id = e.course_id "
        "LEFT JOIN certifications cert ON cert.result_id = r.id "
        "WHERE e.user_id = ? "
        "ORDER BY r.attempted_at DESC, r.id DESC",
        (g.user["id"],),
    ).fetchall()
    return render_template("employee/results.html", results=[dict(r) for r in rows])


@bp.route("/results/<int:result_id>")
@employee_required
def result_detail(result_id):
    """Display one attempt result owned by the signed-in employee."""
    db = database.get_db()
    row = db.execute(
        "SELECT r.id, r.enrollment_id, r.correct_answers, r.total_questions, "
        "r.score, r.passed, r.attempted_at, "
        "e.status AS enrollment_status, "
        "c.title AS course_title, c.certificate_enabled, "
        "a.title AS assessment_title, a.passing_score, "
        "cert.id AS certificate_id, cert.certificate_code, "
        "(SELECT 1 FROM results r2 WHERE r2.enrollment_id = e.id "
        " AND r2.passed = 1 "
        " AND (e.renewal_started_at IS NULL "
        "      OR r2.attempted_at > e.renewal_started_at) "
        " LIMIT 1) AS has_passed_enrollment "
        "FROM results r "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "JOIN assessments a ON a.id = r.assessment_id "
        "JOIN courses c ON c.id = e.course_id "
        "LEFT JOIN certifications cert ON cert.result_id = r.id "
        "WHERE r.id = ? AND e.user_id = ?",
        (result_id, g.user["id"]),
    ).fetchone()
    if row is None:
        abort(404)
    result = dict(row)
    can_retry = (
        not result["passed"]
        and result["enrollment_status"] == "learning_completed"
        and not result["has_passed_enrollment"]
    )
    return render_template(
        "employee/result_detail.html",
        result=result,
        can_retry=can_retry,
    )


# ---------------------------------------------------------------------------
# Certifications (Phase 9) & Renewals / Reminders (Phase 10)
# ---------------------------------------------------------------------------
def _prepare_certificate(row):
    item = dict(row)
    item["cert_status"], item["remaining_days"] = (
        certification_service.calculate_certificate_status(item["expiry_date"])
    )
    item["renewal_in_progress"] = item.get("renewal_started_at") is not None
    return item


@bp.route("/certifications")
@employee_required
def certifications():
    """Display only certificates belonging to the authenticated employee."""
    db = database.get_db()
    rows = db.execute(
        "SELECT cert.id, cert.certificate_code, cert.result_id, "
        "cert.issued_date, cert.expiry_date, "
        "e.id AS enrollment_id, e.renewal_started_at, "
        "r.score, r.correct_answers, r.total_questions, "
        "c.title AS course_title, c.category AS course_category, "
        "a.title AS assessment_title, "
        "u.name AS employee_name, u.department "
        "FROM certifications cert "
        "JOIN results r ON r.id = cert.result_id "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "JOIN courses c ON c.id = e.course_id "
        "JOIN assessments a ON a.id = r.assessment_id "
        "JOIN users u ON u.id = e.user_id "
        "WHERE e.user_id = ? "
        "ORDER BY cert.issued_date DESC, cert.id DESC",
        (g.user["id"],),
    ).fetchall()
    items = []
    for r in rows:
        item = _prepare_certificate(r)
        item["can_renew"], item["renew_reason"] = (
            renewal_service.evaluate_renewal_eligibility(
                db, g.user["id"], item["id"]
            )
        )
        items.append(item)
    return render_template("employee/certifications.html", items=items)


@bp.route("/certifications/<int:certificate_id>")
@employee_required
def certificate_detail(certificate_id):
    """Display one Certificate of Completion owned by the authenticated employee."""
    db = database.get_db()
    row = db.execute(
        "SELECT cert.id, cert.certificate_code, cert.result_id, "
        "cert.issued_date, cert.expiry_date, "
        "e.id AS enrollment_id, e.renewal_started_at, "
        "r.score, r.correct_answers, r.total_questions, "
        "c.title AS course_title, c.category AS course_category, "
        "a.title AS assessment_title, "
        "u.name AS employee_name, u.department "
        "FROM certifications cert "
        "JOIN results r ON r.id = cert.result_id "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "JOIN courses c ON c.id = e.course_id "
        "JOIN assessments a ON a.id = r.assessment_id "
        "JOIN users u ON u.id = e.user_id "
        "WHERE cert.id = ? AND e.user_id = ?",
        (certificate_id, g.user["id"]),
    ).fetchone()
    if row is None:
        abort(404)
    cert = _prepare_certificate(row)
    cert["can_renew"], cert["renew_reason"] = (
        renewal_service.evaluate_renewal_eligibility(
            db, g.user["id"], cert["id"]
        )
    )
    return render_template(
        "employee/certificate_detail.html",
        cert=cert,
    )


@bp.route("/renew/<int:certificate_id>", methods=("POST",))
@employee_required
def renew_certificate(certificate_id):
    """Initiate a certificate renewal cycle for the authenticated employee."""
    db = database.get_db()
    try:
        initiated = renewal_service.initiate_renewal(
            db, g.user["id"], certificate_id
        )
    except renewal_service.CertificateNotFound:
        abort(404)
    except renewal_service.RenewalIneligibleError as err:
        flash(str(err), "warning")
        return redirect(
            url_for("employee.certificate_detail", certificate_id=certificate_id)
        )
    except sqlite3.Error:
        flash("Could not start renewal. Please try again.", "danger")
        return redirect(
            url_for("employee.certificate_detail", certificate_id=certificate_id)
        )

    flash(
        f"Renewal started for {initiated.course_title}. "
        "Complete the learning material and assessment again to earn your renewed certificate.",
        "success",
    )
    return redirect(
        url_for("employee.course_detail", enrollment_id=initiated.enrollment_id)
    )


@bp.route("/reminders")
@employee_required
def reminders():
    """Display dynamic in-application renewal and training reminders."""
    items = compliance_service.get_employee_reminders(
        database.get_db(), g.user["id"]
    )
    return render_template("employee/reminders.html", reminders=items)