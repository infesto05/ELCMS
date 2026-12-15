"""Certificate eligibility, issuance, status calculation, and safe backfill."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import sqlite3
import uuid

import click
from flask import current_app
from flask.cli import with_appcontext

import database


class CertificationError(Exception):
    """Base exception for certification workflow errors."""


class CertificateEligibilityError(CertificationError):
    """Raised when a result or enrollment is not eligible for certification."""


@dataclass(frozen=True)
class IssuedCertificate:
    id: int
    certificate_code: str
    result_id: int
    issued_date: str
    expiry_date: str | None
    created: bool


def generate_certificate_code():
    """Generate a unique ELCMS certificate identifier using UUID4 hex."""
    return f"ELCMS-{uuid.uuid4().hex.upper()}"


def _coerce_date(value):
    """Convert None, date, datetime, or ISO date/timestamp string to date."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def utc_today():
    """Return the current UTC calendar date."""
    return datetime.now(timezone.utc).date()


def calculate_expiry_date(issued_date, validity_days):
    """Return issued_date + validity_days, or None for non-expiring courses."""
    if validity_days is None:
        return None
    base_date = _coerce_date(issued_date)
    return base_date + timedelta(days=int(validity_days))


def calculate_certificate_status(expiry_date, reference_date=None):
    """Compute (status, remaining_days) without persisting derived state.

    Statuses:
    - non_expiring: expiry_date is None
    - expired: remaining_days < 0
    - expiring_soon: 0 <= remaining_days <= 30
    - valid: remaining_days > 30
    """
    exp_date = _coerce_date(expiry_date)
    if exp_date is None:
        return "non_expiring", None

    ref_date = _coerce_date(reference_date) if reference_date is not None else utc_today()
    remaining_days = (exp_date - ref_date).days
    if remaining_days < 0:
        return "expired", remaining_days
    if remaining_days <= 30:
        return "expiring_soon", remaining_days
    return "valid", remaining_days


def _load_result_context(db, result_id):
    """Load result, enrollment, course, and assessment via relational JOINs."""
    row = db.execute(
        "SELECT r.id AS result_id, r.enrollment_id, r.assessment_id, "
        "r.passed, r.attempted_at, "
        "e.id AS verified_enrollment_id, e.user_id, e.course_id, e.status, "
        "e.renewal_started_at, "
        "c.id AS verified_course_id, c.certificate_enabled, c.validity_days, "
        "a.id AS verified_assessment_id, a.course_id AS assessment_course_id "
        "FROM results r "
        "LEFT JOIN enrollments e ON e.id = r.enrollment_id "
        "LEFT JOIN courses c ON c.id = e.course_id "
        "LEFT JOIN assessments a ON a.id = r.assessment_id "
        "WHERE r.id = ?",
        (result_id,),
    ).fetchone()
    return dict(row) if row else None


def validate_issuance_eligibility(db, result_id, user_id=None, allow_in_flight_completion=False):
    """Validate all certification eligibility rules for a result."""
    ctx = _load_result_context(db, result_id)
    if ctx is None:
        raise CertificateEligibilityError("Assessment result does not exist.")

    if ctx["passed"] != 1:
        raise CertificateEligibilityError("Only passing results qualify for certification.")

    if ctx["verified_enrollment_id"] is None or ctx["verified_course_id"] is None:
        raise CertificateEligibilityError("Result is not linked to a valid enrollment.")

    if user_id is not None and ctx["user_id"] != user_id:
        raise CertificateEligibilityError("Enrollment does not belong to the authenticated employee.")

    if (
        ctx["verified_assessment_id"] is None
        or ctx["assessment_course_id"] != ctx["course_id"]
    ):
        raise CertificateEligibilityError("Assessment does not match the enrolled course.")

    # During assessment submission, enrollment transitions from learning_completed -> completed
    # in the same transaction; standalone callers require status == 'completed'.
    allowed_statuses = ("completed", "learning_completed") if allow_in_flight_completion else ("completed",)
    if ctx["status"] not in allowed_statuses:
        raise CertificateEligibilityError("Enrollment training is not marked completed.")

    if ctx["certificate_enabled"] != 1:
        raise CertificateEligibilityError("Certification is disabled for this course.")

    if ctx["renewal_started_at"] is not None and ctx["attempted_at"] <= ctx["renewal_started_at"]:
        raise CertificateEligibilityError("Result predates the active renewal cycle.")

    return ctx


def issue_certificate(db, result_id, user_id=None, issued_date=None):
    """Issue a certificate for an eligible passing result without committing."""
    # When called inside submit_assessment (user_id provided), enrollment is in-flight.
    ctx = validate_issuance_eligibility(
        db,
        result_id,
        user_id=user_id,
        allow_in_flight_completion=(user_id is not None),
    )

    # Rule 7: No certificate already exists for this exact result.
    existing_for_result = db.execute(
        "SELECT id, certificate_code, result_id, issued_date, expiry_date "
        "FROM certifications WHERE result_id = ?",
        (result_id,),
    ).fetchone()
    if existing_for_result is not None:
        return IssuedCertificate(
            id=existing_for_result["id"],
            certificate_code=existing_for_result["certificate_code"],
            result_id=existing_for_result["result_id"],
            issued_date=existing_for_result["issued_date"],
            expiry_date=existing_for_result["expiry_date"],
            created=False,
        )

    # Rule 8: Cycle-aware duplicate certificate guard.
    # If renewal_started_at is NULL (initial cycle), any existing certificate on the enrollment
    # belongs to this cycle. If renewal_started_at is set, only certificates for results in
    # the current renewal cycle (r.attempted_at > renewal_started_at) count.
    if ctx["renewal_started_at"] is None:
        existing_for_cycle = db.execute(
            "SELECT cert.id, cert.certificate_code, cert.result_id, "
            "cert.issued_date, cert.expiry_date "
            "FROM certifications cert "
            "JOIN results r ON r.id = cert.result_id "
            "WHERE r.enrollment_id = ? "
            "ORDER BY cert.id ASC LIMIT 1",
            (ctx["enrollment_id"],),
        ).fetchone()
    else:
        existing_for_cycle = db.execute(
            "SELECT cert.id, cert.certificate_code, cert.result_id, "
            "cert.issued_date, cert.expiry_date "
            "FROM certifications cert "
            "JOIN results r ON r.id = cert.result_id "
            "WHERE r.enrollment_id = ? AND r.attempted_at > ? "
            "ORDER BY cert.id ASC LIMIT 1",
            (ctx["enrollment_id"], ctx["renewal_started_at"]),
        ).fetchone()

    if existing_for_cycle is not None:
        return IssuedCertificate(
            id=existing_for_cycle["id"],
            certificate_code=existing_for_cycle["certificate_code"],
            result_id=existing_for_cycle["result_id"],
            issued_date=existing_for_cycle["issued_date"],
            expiry_date=existing_for_cycle["expiry_date"],
            created=False,
        )

    issue_dt = (
        _coerce_date(issued_date)
        if issued_date is not None
        else _coerce_date(ctx["attempted_at"])
    )
    expiry_dt = calculate_expiry_date(issue_dt, ctx["validity_days"])
    issued_iso = issue_dt.isoformat()
    expiry_iso = expiry_dt.isoformat() if expiry_dt is not None else None

    for attempt in range(3):
        code = generate_certificate_code()
        try:
            cursor = db.execute(
                "INSERT INTO certifications "
                "(certificate_code, result_id, issued_date, expiry_date) "
                "VALUES (?, ?, ?, ?)",
                (code, result_id, issued_iso, expiry_iso),
            )
            return IssuedCertificate(
                id=cursor.lastrowid,
                certificate_code=code,
                result_id=result_id,
                issued_date=issued_iso,
                expiry_date=expiry_iso,
                created=True,
            )
        except sqlite3.IntegrityError:
            race_row = db.execute(
                "SELECT id, certificate_code, result_id, issued_date, expiry_date "
                "FROM certifications WHERE result_id = ?",
                (result_id,),
            ).fetchone()
            if race_row is not None:
                return IssuedCertificate(
                    id=race_row["id"],
                    certificate_code=race_row["certificate_code"],
                    result_id=race_row["result_id"],
                    issued_date=race_row["issued_date"],
                    expiry_date=race_row["expiry_date"],
                    created=False,
                )
            if attempt == 2:
                raise


def backfill_certificates(db):
    """Safely backfill certificates for historical passing results without one.

    Uses each passing result's original UTC attempted_at date as issued_date.
    Runs inside BEGIN IMMEDIATE and reports created, skipped, and invalid counts.
    """
    created = 0
    skipped = 0
    invalid = 0
    invalid_notes = []

    try:
        db.execute("BEGIN IMMEDIATE")
        candidates = db.execute(
            "SELECT r.id AS result_id, r.enrollment_id, r.assessment_id, "
            "r.passed, r.attempted_at, "
            "e.id AS verified_enrollment_id, e.course_id, e.status, "
            "e.renewal_started_at, "
            "c.id AS verified_course_id, c.certificate_enabled, c.validity_days, "
            "a.id AS verified_assessment_id, a.course_id AS assessment_course_id "
            "FROM results r "
            "LEFT JOIN certifications cert ON cert.result_id = r.id "
            "LEFT JOIN enrollments e ON e.id = r.enrollment_id "
            "LEFT JOIN courses c ON c.id = e.course_id "
            "LEFT JOIN assessments a ON a.id = r.assessment_id "
            "WHERE r.passed = 1 AND cert.id IS NULL "
            "ORDER BY r.attempted_at ASC, r.id ASC"
        ).fetchall()

        for row in candidates:
            rid = row["result_id"]
            if (
                row["verified_enrollment_id"] is None
                or row["verified_course_id"] is None
                or row["verified_assessment_id"] is None
                or row["assessment_course_id"] != row["course_id"]
            ):
                invalid += 1
                invalid_notes.append(
                    f"Result {rid}: broken relational link between enrollment, course, and assessment."
                )
                continue

            if row["certificate_enabled"] != 1:
                skipped += 1
                continue

            if row["status"] != "completed" or row["renewal_started_at"] is not None:
                invalid += 1
                invalid_notes.append(
                    f"Result {rid}: passing result exists on certificate-enabled course, "
                    f"but enrollment {row['enrollment_id']} is not in a finalized completed state."
                )
                continue

            # Skip if this enrollment already has a certificate issued for this or a newer cycle.
            newer_or_same_cert = db.execute(
                "SELECT cert.id FROM certifications cert "
                "JOIN results r2 ON r2.id = cert.result_id "
                "WHERE r2.enrollment_id = ? AND r2.attempted_at >= ? LIMIT 1",
                (row["enrollment_id"], row["attempted_at"]),
            ).fetchone()
            if newer_or_same_cert is not None:
                skipped += 1
                continue

            issued = issue_certificate(
                db,
                rid,
                issued_date=_coerce_date(row["attempted_at"]),
            )
            if issued.created:
                created += 1
            else:
                skipped += 1

        db.commit()
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise

    return {
        "created": created,
        "skipped": skipped,
        "invalid": invalid,
        "invalid_notes": invalid_notes,
    }


@click.command("backfill-certificates")
@with_appcontext
def backfill_certificates_command():
    """Issue certificates for eligible historical passing results."""
    db = database.get_db()
    summary = backfill_certificates(db)
    click.echo(
        f"Certificate backfill complete: "
        f"created={summary['created']}, "
        f"skipped={summary['skipped']}, "
        f"invalid={summary['invalid']}."
    )
    for note in summary["invalid_notes"]:
        click.echo(f"INVALID: {note}")


def init_app(app):
    """Register certification CLI commands with the Flask app."""
    app.cli.add_command(backfill_certificates_command)