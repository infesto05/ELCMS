"""Assessment eligibility, validation, grading, and transactional persistence."""
from dataclasses import dataclass
import sqlite3

from services import certification as certification_service

VALID_OPTIONS = ("A", "B", "C", "D")


class AssessmentServiceError(Exception):
    """Base exception for assessment workflow errors."""


class EnrollmentNotFound(AssessmentServiceError):
    """Raised when the enrollment does not exist or belongs to another user."""


class AssessmentUnavailableError(AssessmentServiceError):
    """Raised when the enrollment or assessment state does not allow attendance."""

    def __init__(self, message, redirect_target="course_detail", result_id=None):
        super().__init__(message)
        self.message = message
        self.redirect_target = redirect_target
        self.result_id = result_id


class SubmissionValidationError(AssessmentServiceError):
    """Raised when submitted answers are incomplete, duplicated, or malformed."""

    def __init__(self, message, selected_answers=None):
        super().__init__(message)
        self.message = message
        self.selected_answers = selected_answers or {}


@dataclass(frozen=True)
class SubmissionOutcome:
    result_id: int
    passed: bool
    score: float
    correct_answers: int
    total_questions: int
    passing_score: int
    certificate_enabled: bool
    certificate_id: int | None = None
    certificate_code: str | None = None


def get_assessment_context(db, user_id, enrollment_id):
    """Load enrollment, course, and assessment for the authenticated owner."""
    row = db.execute(
        "SELECT e.id AS enrollment_id, e.user_id, e.course_id, e.status, "
        "e.due_date, e.completed_at, "
        "c.title AS course_title, c.description AS course_description, "
        "c.category, c.certificate_enabled, c.validity_days, "
        "a.id AS assessment_id, a.title AS assessment_title, a.passing_score, "
        "(SELECT COUNT(*) FROM questions q WHERE q.assessment_id = a.id) "
        "AS question_count, "
        "(SELECT COUNT(*) FROM results r WHERE r.enrollment_id = e.id) "
        "AS attempt_count, "
        "(SELECT r.id FROM results r WHERE r.enrollment_id = e.id "
        " AND r.passed = 1 ORDER BY r.attempted_at DESC, r.id DESC LIMIT 1) "
        "AS passing_result_id "
        "FROM enrollments e "
        "JOIN courses c ON c.id = e.course_id "
        "LEFT JOIN assessments a ON a.course_id = c.id "
        "WHERE e.id = ? AND e.user_id = ?",
        (enrollment_id, user_id),
    ).fetchone()
    return dict(row) if row else None


def check_attendance_eligibility(context):
    """Validate whether the enrollment can currently attend/submit the assessment."""
    if context is None:
        raise EnrollmentNotFound("Enrollment not found.")

    if context["assessment_id"] is None:
        raise AssessmentUnavailableError(
            "This course does not have an assessment.",
            redirect_target="course_detail",
        )

    if context["status"] in ("not_started", "in_progress"):
        raise AssessmentUnavailableError(
            "Complete the learning material before taking the assessment.",
            redirect_target="course_detail",
        )

    if context["passing_result_id"] is not None or context["status"] == "completed":
        raise AssessmentUnavailableError(
            "You have already passed this assessment.",
            redirect_target="result_detail" if context["passing_result_id"] else "results",
            result_id=context["passing_result_id"],
        )

    if context["status"] != "learning_completed":
        raise AssessmentUnavailableError(
            "This assessment is not currently available.",
            redirect_target="course_detail",
        )

    if context["question_count"] <= 0:
        raise AssessmentUnavailableError(
            "This assessment has no questions configured yet.",
            redirect_target="course_detail",
        )


def get_questions_for_display(db, assessment_id):
    """Fetch questions for employee display WITHOUT selecting correct_option."""
    rows = db.execute(
        "SELECT id, question_text, option_a, option_b, option_c, option_d "
        "FROM questions WHERE assessment_id = ? ORDER BY id",
        (assessment_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _get_questions_for_grading(db, assessment_id):
    """Fetch authoritative question IDs and answer keys for server-side grading."""
    rows = db.execute(
        "SELECT id, correct_option FROM questions "
        "WHERE assessment_id = ? ORDER BY id",
        (assessment_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def validate_and_grade(questions, form_data):
    """Validate submitted answers against authoritative questions and compute score.

    Returns (correct_answers, total_questions, unrounded_score, selected_answers).
    """
    total_questions = len(questions)
    if total_questions == 0:
        raise AssessmentUnavailableError(
            "This assessment has no questions configured yet.",
            redirect_target="course_detail",
        )

    expected_by_key = {f"answer_{q['id']}": q["id"] for q in questions}
    selected_answers = {}

    # Inspect all submitted answer_* fields to catch unexpected question IDs or duplicates.
    has_getlist = hasattr(form_data, "getlist")
    submitted_keys = [k for k in form_data.keys() if k.startswith("answer_")]

    for key in submitted_keys:
        if key not in expected_by_key:
            raise SubmissionValidationError(
                "Unexpected question submitted. Please submit the form again.",
                selected_answers,
            )
        values = form_data.getlist(key) if has_getlist else form_data[key]
        if isinstance(values, (list, tuple)):
            if len(values) > 1:
                raise SubmissionValidationError(
                    "Multiple answers were submitted for a single question.",
                    selected_answers,
                )
            raw_value = values[0] if values else ""
        else:
            raw_value = values

        if raw_value in VALID_OPTIONS:
            selected_answers[expected_by_key[key]] = raw_value

    # Verify every expected question has exactly one valid A/B/C/D answer.
    for q in questions:
        qid = q["id"]
        key = f"answer_{qid}"
        if has_getlist:
            values = form_data.getlist(key)
            if len(values) == 0:
                raise SubmissionValidationError(
                    "Please answer every question before submitting.",
                    selected_answers,
                )
            if len(values) > 1:
                raise SubmissionValidationError(
                    "Multiple answers were submitted for a single question.",
                    selected_answers,
                )
            chosen = values[0]
        else:
            if key not in form_data:
                raise SubmissionValidationError(
                    "Please answer every question before submitting.",
                    selected_answers,
                )
            raw = form_data[key]
            if isinstance(raw, (list, tuple)):
                if len(raw) != 1:
                    raise SubmissionValidationError(
                        "Invalid answer payload for question.",
                        selected_answers,
                    )
                chosen = raw[0]
            else:
                chosen = raw

        if chosen not in VALID_OPTIONS:
            raise SubmissionValidationError(
                "Each answer must be option A, B, C, or D.",
                selected_answers,
            )
        selected_answers[qid] = chosen

    correct_answers = sum(
        1 for q in questions if selected_answers[q["id"]] == q["correct_option"]
    )
    score = (correct_answers / total_questions) * 100
    return correct_answers, total_questions, score, selected_answers


def _complete_enrollment(db, enrollment_id, user_id):
    """Transition an eligible learning_completed enrollment to completed."""
    cursor = db.execute(
        "UPDATE enrollments "
        "SET status = 'completed', "
        "    completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP) "
        "WHERE id = ? AND user_id = ? AND status = 'learning_completed'",
        (enrollment_id, user_id),
    )
    if cursor.rowcount != 1:
        raise sqlite3.IntegrityError("Enrollment status update failed.")


def submit_assessment(db, user_id, enrollment_id, form_data):
    """Validate, grade, and persist an assessment attempt inside BEGIN IMMEDIATE."""
    try:
        db.execute("BEGIN IMMEDIATE")
        context = get_assessment_context(db, user_id, enrollment_id)
        check_attendance_eligibility(context)

        # Authoritative check inside the write transaction against duplicate passes.
        existing_pass = db.execute(
            "SELECT id FROM results "
            "WHERE enrollment_id = ? AND passed = 1 LIMIT 1",
            (enrollment_id,),
        ).fetchone()
        if existing_pass is not None:
            db.rollback()
            raise AssessmentUnavailableError(
                "You have already passed this assessment.",
                redirect_target="result_detail",
                result_id=existing_pass["id"],
            )

        questions = _get_questions_for_grading(db, context["assessment_id"])
        correct_answers, total_questions, score, _ = validate_and_grade(
            questions, form_data
        )
        passed = 1 if score >= context["passing_score"] else 0

        cursor = db.execute(
            "INSERT INTO results ("
            "    enrollment_id, assessment_id, correct_answers, "
            "    total_questions, score, passed, attempted_at"
            ") VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (
                enrollment_id,
                context["assessment_id"],
                correct_answers,
                total_questions,
                score,
                passed,
            ),
        )
        result_id = cursor.lastrowid

        issued_cert = None
        if passed == 1:
            _complete_enrollment(db, enrollment_id, user_id)
            if context["certificate_enabled"]:
                issued_cert = certification_service.issue_certificate(
                    db, result_id, user_id=user_id
                )

        db.commit()
    except (AssessmentServiceError, certification_service.CertificationError):
        if db.in_transaction:
            db.rollback()
        raise
    except sqlite3.Error:
        if db.in_transaction:
            db.rollback()
        raise

    return SubmissionOutcome(
        result_id=result_id,
        passed=bool(passed),
        score=score,
        correct_answers=correct_answers,
        total_questions=total_questions,
        passing_score=context["passing_score"],
        certificate_enabled=bool(context["certificate_enabled"]),
        certificate_id=issued_cert.id if issued_cert else None,
        certificate_code=issued_cert.certificate_code if issued_cert else None,
    )