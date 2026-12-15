"""Certificate renewal eligibility and transactional initiation (Phase 10)."""
from dataclasses import dataclass
from datetime import datetime, timezone
import sqlite3

from services import certification as cert_service


class RenewalError(Exception):
    """Base exception for certificate renewal errors."""


class CertificateNotFound(RenewalError):
    """Raised when the certificate does not exist or belongs to another user."""


class RenewalIneligibleError(RenewalError):
    """Raised when a certificate cannot be renewed in its current state."""


@dataclass(frozen=True)
class RenewalInitiated:
    enrollment_id: int
    certificate_id: int
    course_title: str
    renewal_started_at: str


def utc_timestamp_micro():
    """Return a UTC timestamp with microsecond precision for cycle boundaries."""
    now = datetime.now(timezone.utc)
    if now.microsecond == 0:
        now = now.replace(microsecond=1)
    return now.strftime("%Y-%m-%d %H:%M:%S.%f")


def load_certificate_for_renewal(db, certificate_id, user_id):
    """Load certificate, enrollment, course, and latest certificate ID for owner."""
    row = db.execute(
        "SELECT cert.id AS certificate_id, cert.certificate_code, "
        "cert.result_id, cert.issued_date, cert.expiry_date, "
        "e.id AS enrollment_id, e.user_id, e.course_id, e.status, "
        "e.due_date, e.completed_at, e.renewal_started_at, "
        "c.title AS course_title, c.certificate_enabled, c.validity_days, "
        "(SELECT c2.id FROM certifications c2 "
        " JOIN results r2 ON r2.id = c2.result_id "
        " WHERE r2.enrollment_id = e.id "
        " ORDER BY c2.issued_date DESC, c2.id DESC LIMIT 1) "
        "AS latest_certificate_id "
        "FROM certifications cert "
        "JOIN results r ON r.id = cert.result_id "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "JOIN courses c ON c.id = e.course_id "
        "WHERE cert.id = ? AND e.user_id = ?",
        (certificate_id, user_id),
    ).fetchone()
    return dict(row) if row else None


def evaluate_renewal_eligibility(
    ctx_or_db, certificate_id_or_ref=None, user_id=None, reference_date=None
):
    """Return (eligible: bool, reason: str).

    Accepts either:
    - evaluate_renewal_eligibility(ctx, reference_date=None)
    - evaluate_renewal_eligibility(db, certificate_id, user_id, reference_date=None)
    """
    if isinstance(ctx_or_db, dict) or ctx_or_db is None:
        ctx = ctx_or_db
        ref = certificate_id_or_ref if reference_date is None else reference_date
    else:
        ctx = load_certificate_for_renewal(ctx_or_db, certificate_id_or_ref, user_id)
        ref = reference_date

    if ctx is None:
        return False, "Certificate not found."
    if ctx["certificate_id"] != ctx["latest_certificate_id"]:
        return False, "A newer certificate already exists for this course."
    if ctx["expiry_date"] is None:
        return False, "Non-expiring certificates do not require renewal."
    if not ctx["certificate_enabled"]:
        return False, "Certification is no longer enabled for this course."
    if ctx["renewal_started_at"] is not None:
        return False, "A renewal is already in progress for this course."
    if ctx["status"] != "completed":
        return False, "Training must be completed before initiating renewal."

    cert_status, _ = cert_service.calculate_certificate_status(
        ctx["expiry_date"], reference_date=ref
    )
    if cert_status not in ("expiring_soon", "expired"):
        return (
            False,
            "Renewal is only available within 30 days of expiry or after expiration.",
        )
    return True, ""


def initiate_renewal(db, user_id, certificate_id, reference_date=None):
    """Start a renewal cycle inside BEGIN IMMEDIATE without mutating history."""
    try:
        db.execute("BEGIN IMMEDIATE")
        ctx = load_certificate_for_renewal(db, certificate_id, user_id)
        if ctx is None:
            db.rollback()
            raise CertificateNotFound("Certificate not found.")

        eligible, reason = evaluate_renewal_eligibility(
            ctx, reference_date=reference_date
        )
        if not eligible:
            db.rollback()
            raise RenewalIneligibleError(reason)

        started_at = utc_timestamp_micro()
        cursor = db.execute(
            "UPDATE enrollments "
            "SET status = 'not_started', "
            "    renewal_started_at = ? "
            "WHERE id = ? AND user_id = ? "
            "  AND status = 'completed' "
            "  AND renewal_started_at IS NULL",
            (started_at, ctx["enrollment_id"], user_id),
        )
        if cursor.rowcount != 1:
            db.rollback()
            raise RenewalIneligibleError(
                "Renewal could not be started because the enrollment state changed."
            )
        db.commit()
    except RenewalError:
        if db.in_transaction:
            db.rollback()
        raise
    except sqlite3.Error:
        if db.in_transaction:
            db.rollback()
        raise

    return RenewalInitiated(
        enrollment_id=ctx["enrollment_id"],
        certificate_id=ctx["certificate_id"],
        course_title=ctx["course_title"],
        renewal_started_at=started_at,
    )