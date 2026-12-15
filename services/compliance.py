"""Dynamic compliance classification and in-application renewal reminders (Phase 10)."""
from datetime import date, datetime, timezone

from services import certification as cert_service
from services import renewal as renewal_service

# Employee-level precedence: lower number = higher severity.
COMPLIANCE_PRECEDENCE = {
    "non_compliant": 1,
    "at_risk": 2,
    "pending": 3,
    "compliant": 4,
    "not_applicable": 5,
}

COMPLIANCE_LABELS = {
    "compliant": "Compliant",
    "at_risk": "At Risk",
    "pending": "Pending",
    "non_compliant": "Non-Compliant",
    "not_applicable": "Not Applicable",
}


def utc_today():
    """Return the current UTC date."""
    return datetime.now(timezone.utc).date()


def _parse_iso_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def is_enrollment_overdue(enrollment, reference_date=None):
    """True only when initial training was never completed and due_date < ref_date.

    Reopened renewals have completed_at != NULL, so they are never falsely
    classified as overdue against an already-satisfied original assignment deadline.
    """
    ref = _parse_iso_date(reference_date) if reference_date is not None else utc_today()
    due = _parse_iso_date(enrollment["due_date"])
    if due is None:
        return False
    if enrollment["completed_at"] is not None or enrollment["status"] == "completed":
        return False
    return due < ref


def is_completed_late(enrollment):
    """True when original completed_at UTC date is strictly after original due_date."""
    due = _parse_iso_date(enrollment["due_date"])
    completed = _parse_iso_date(enrollment["completed_at"])
    if due is None or completed is None:
        return False
    return completed > due


def classify_mandatory_enrollment(enrollment, latest_cert, reference_date=None):
    """Classify one mandatory (category='compliance') enrollment.

    Returns dict with keys: status, reason, cert_status, remaining_days,
    overdue, completed_late.
    """
    ref = _parse_iso_date(reference_date) if reference_date is not None else utc_today()
    overdue = is_enrollment_overdue(enrollment, ref)
    late = is_completed_late(enrollment)

    if not enrollment["certificate_enabled"]:
        if enrollment["status"] == "completed" or enrollment["completed_at"] is not None:
            reason = (
                "Completed after original deadline (current requirement satisfied)."
                if late
                else "Mandatory training completed."
            )
            return {
                "status": "compliant",
                "reason": reason,
                "cert_status": None,
                "remaining_days": None,
                "overdue": False,
                "completed_late": late,
            }
        if overdue:
            return {
                "status": "non_compliant",
                "reason": f"Mandatory training overdue (due {enrollment['due_date']}).",
                "cert_status": None,
                "remaining_days": None,
                "overdue": True,
                "completed_late": False,
            }
        return {
            "status": "pending",
            "reason": (
                f"Training in progress / not started (due {enrollment['due_date']})."
                if enrollment["due_date"]
                else "Training in progress / not started."
            ),
            "cert_status": None,
            "remaining_days": None,
            "overdue": False,
            "completed_late": False,
        }

    # Certificate-enabled mandatory course.
    # If initial training was never completed, check assignment deadline.
    if enrollment["completed_at"] is None and enrollment["status"] != "completed":
        if overdue:
            return {
                "status": "non_compliant",
                "reason": f"Initial mandatory training overdue (due {enrollment['due_date']}).",
                "cert_status": None,
                "remaining_days": None,
                "overdue": True,
                "completed_late": False,
            }
        return {
            "status": "pending",
            "reason": (
                f"Initial mandatory training incomplete (due {enrollment['due_date']})."
                if enrollment["due_date"]
                else "Initial mandatory training incomplete."
            ),
            "cert_status": None,
            "remaining_days": None,
            "overdue": False,
            "completed_late": False,
        }

    # Training was completed (or is undergoing renewal after prior completion).
    if latest_cert is None:
        return {
            "status": "non_compliant",
            "reason": "Completed training is missing a required valid certificate.",
            "cert_status": None,
            "remaining_days": None,
            "overdue": False,
            "completed_late": late,
        }

    cert_status, remaining_days = cert_service.calculate_certificate_status(
        latest_cert["expiry_date"], reference_date=ref
    )
    renewal_note = (
        " Renewal in progress." if enrollment["renewal_started_at"] is not None else ""
    )
    if cert_status == "expired":
        return {
            "status": "non_compliant",
            "reason": f"Certificate expired on {latest_cert['expiry_date']}.{renewal_note}",
            "cert_status": cert_status,
            "remaining_days": remaining_days,
            "overdue": False,
            "completed_late": late,
        }
    if cert_status == "expiring_soon":
        return {
            "status": "at_risk",
            "reason": (
                f"Certificate expires in {remaining_days} day(s) "
                f"({latest_cert['expiry_date']}).{renewal_note}"
            ),
            "cert_status": cert_status,
            "remaining_days": remaining_days,
            "overdue": False,
            "completed_late": late,
        }
    return {
        "status": "compliant",
        "reason": (
            "Valid non-expiring certificate."
            if cert_status == "non_expiring"
            else f"Valid certificate ({remaining_days} days remaining).{renewal_note}"
        ),
        "cert_status": cert_status,
        "remaining_days": remaining_days,
        "overdue": False,
        "completed_late": late,
    }


def _fetch_latest_certificates_by_enrollment(db):
    """Map enrollment_id -> latest certification row dict."""
    rows = db.execute(
        "SELECT cert.id, cert.certificate_code, cert.result_id, "
        "cert.issued_date, cert.expiry_date, r.enrollment_id "
        "FROM certifications cert "
        "JOIN results r ON r.id = cert.result_id "
        "ORDER BY cert.issued_date DESC, cert.id DESC"
    ).fetchall()
    latest = {}
    for row in rows:
        eid = row["enrollment_id"]
        if eid not in latest:
            latest[eid] = dict(row)
    return latest


def get_organization_compliance(db, reference_date=None):
    """Compute employee-level and organizational compliance across all employees."""
    ref = _parse_iso_date(reference_date) if reference_date is not None else utc_today()
    employees = db.execute(
        "SELECT id, name, email, department FROM users "
        "WHERE role = 'employee' ORDER BY name COLLATE NOCASE"
    ).fetchall()

    enrollments = db.execute(
        "SELECT e.id, e.user_id, e.course_id, e.assigned_at, e.due_date, "
        "e.status, e.completed_at, e.renewal_started_at, "
        "c.title AS course_title, c.category, c.certificate_enabled, c.validity_days "
        "FROM enrollments e "
        "JOIN courses c ON c.id = e.course_id "
        "ORDER BY c.title COLLATE NOCASE"
    ).fetchall()

    latest_certs = _fetch_latest_certificates_by_enrollment(db)
    by_user = {emp["id"]: [] for emp in employees}
    for e in enrollments:
        if e["user_id"] in by_user:
            by_user[e["user_id"]].append(dict(e))

    employee_records = []
    counts = {
        "compliant": 0,
        "at_risk": 0,
        "pending": 0,
        "non_compliant": 0,
        "not_applicable": 0,
    }

    for emp in employees:
        emp_dict = dict(emp)
        mandatory = [
            e for e in by_user[emp["id"]] if e["category"] == "compliance"
        ]
        if not mandatory:
            overall = "not_applicable"
            counts[overall] += 1
            employee_records.append(
                {
                    **emp_dict,
                    "mandatory_total": 0,
                    "satisfied_count": 0,
                    "pending_count": 0,
                    "expiring_count": 0,
                    "expired_count": 0,
                    "overall_status": overall,
                    "overall_label": COMPLIANCE_LABELS[overall],
                    "courses": [],
                }
            )
            continue

        course_items = []
        best_rank = 99
        satisfied = 0
        pending = 0
        expiring = 0
        expired = 0

        for enr in mandatory:
            latest_cert = latest_certs.get(enr["id"])
            detail = classify_mandatory_enrollment(enr, latest_cert, ref)
            status = detail["status"]
            best_rank = min(best_rank, COMPLIANCE_PRECEDENCE[status])

            if status == "compliant":
                satisfied += 1
            elif status == "at_risk":
                expiring += 1
            elif status == "pending":
                pending += 1
            elif status == "non_compliant":
                if detail["cert_status"] == "expired":
                    expired += 1
                else:
                    pending += 1

            course_items.append(
                {
                    "enrollment_id": enr["id"],
                    "course_id": enr["course_id"],
                    "course_title": enr["course_title"],
                    "due_date": enr["due_date"],
                    "enrollment_status": enr["status"],
                    "renewal_in_progress": enr["renewal_started_at"] is not None,
                    "certificate": latest_cert,
                    **detail,
                    "status_label": COMPLIANCE_LABELS[status],
                }
            )

        overall = next(
            k for k, v in COMPLIANCE_PRECEDENCE.items() if v == best_rank
        )
        counts[overall] += 1
        employee_records.append(
            {
                **emp_dict,
                "mandatory_total": len(mandatory),
                "satisfied_count": satisfied,
                "pending_count": pending,
                "expiring_count": expiring,
                "expired_count": expired,
                "overall_status": overall,
                "overall_label": COMPLIANCE_LABELS[overall],
                "courses": course_items,
            }
        )

    applicable = len(employees) - counts["not_applicable"]
    compliance_rate = (
        round((counts["compliant"] / applicable) * 100, 1) if applicable else 0.0
    )

    return {
        "employees": employee_records,
        "counts": counts,
        "total_employees": len(employees),
        "applicable_employees": applicable,
        "compliance_rate": compliance_rate,
    }


def get_employee_compliance(db, user_id, reference_date=None):
    """Return the compliance summary dict for a single employee."""
    org = get_organization_compliance(db, reference_date=reference_date)
    for emp in org["employees"]:
        if emp["id"] == user_id:
            return emp
    return {
        "id": user_id,
        "mandatory_total": 0,
        "satisfied_count": 0,
        "pending_count": 0,
        "expiring_count": 0,
        "expired_count": 0,
        "overall_status": "not_applicable",
        "overall_label": COMPLIANCE_LABELS["not_applicable"],
        "courses": [],
    }


def get_employee_reminders(db, user_id, reference_date=None):
    """Build dynamic in-application reminders for an employee (no DB table)."""
    ref = _parse_iso_date(reference_date) if reference_date is not None else utc_today()
    enrollments = db.execute(
        "SELECT e.id, e.user_id, e.course_id, e.assigned_at, e.due_date, "
        "e.status, e.completed_at, e.renewal_started_at, "
        "c.title AS course_title, c.category, c.certificate_enabled "
        "FROM enrollments e "
        "JOIN courses c ON c.id = e.course_id "
        "WHERE e.user_id = ? "
        "ORDER BY e.due_date IS NULL, e.due_date ASC, e.id DESC",
        (user_id,),
    ).fetchall()
    latest_certs = _fetch_latest_certificates_by_enrollment(db)

    reminders = []
    for row in enrollments:
        enr = dict(row)
        latest_cert = latest_certs.get(enr["id"])
        renewal_active = enr["renewal_started_at"] is not None

        # 1. Active renewal in progress.
        if renewal_active:
            cert_status = None
            remaining = None
            if latest_cert:
                cert_status, remaining = cert_service.calculate_certificate_status(
                    latest_cert["expiry_date"], reference_date=ref
                )
            reminders.append(
                {
                    "kind": "renewal_in_progress",
                    "severity": (
                        "danger" if cert_status == "expired"
                        else "warning" if cert_status == "expiring_soon"
                        else "info"
                    ),
                    "title": "Renewal in Progress",
                    "course_title": enr["course_title"],
                    "enrollment_id": enr["id"],
                    "certificate_id": latest_cert["id"] if latest_cert else None,
                    "target_date": latest_cert["expiry_date"] if latest_cert else None,
                    "remaining_days": remaining,
                    "cert_status": cert_status,
                    "can_start_renewal": False,
                    "renewal_in_progress": True,
                }
            )
            continue

        # 2. Latest certificate expired or expiring within 30 days.
        if latest_cert is not None:
            cert_status, remaining = cert_service.calculate_certificate_status(
                latest_cert["expiry_date"], reference_date=ref
            )
            if cert_status in ("expired", "expiring_soon"):
                eligible, _ = renewal_service.evaluate_renewal_eligibility(
                    {
                        "certificate_id": latest_cert["id"],
                        "latest_certificate_id": latest_cert["id"],
                        "expiry_date": latest_cert["expiry_date"],
                        "certificate_enabled": enr["certificate_enabled"],
                        "renewal_started_at": enr["renewal_started_at"],
                        "status": enr["status"],
                    },
                    reference_date=ref,
                )
                reminders.append(
                    {
                        "kind": (
                            "certificate_expired"
                            if cert_status == "expired"
                            else "certificate_expiring"
                        ),
                        "severity": "danger" if cert_status == "expired" else "warning",
                        "title": (
                            "Certificate Expired"
                            if cert_status == "expired"
                            else "Certificate Expiring Soon"
                        ),
                        "course_title": enr["course_title"],
                        "enrollment_id": enr["id"],
                        "certificate_id": latest_cert["id"],
                        "target_date": latest_cert["expiry_date"],
                        "remaining_days": remaining,
                        "cert_status": cert_status,
                        "can_start_renewal": eligible,
                        "renewal_in_progress": False,
                    }
                )

        # 3. Incomplete mandatory training deadlines (overdue or due within 30 days).
        if (
            enr["category"] == "compliance"
            and enr["completed_at"] is None
            and enr["status"] != "completed"
            and enr["due_date"] is not None
        ):
            due_dt = _parse_iso_date(enr["due_date"])
            days_until_due = (due_dt - ref).days
            if days_until_due < 0:
                reminders.append(
                    {
                        "kind": "mandatory_overdue",
                        "severity": "danger",
                        "title": "Overdue Mandatory Training",
                        "course_title": enr["course_title"],
                        "enrollment_id": enr["id"],
                        "certificate_id": None,
                        "target_date": enr["due_date"],
                        "remaining_days": days_until_due,
                        "cert_status": None,
                        "can_start_renewal": False,
                        "renewal_in_progress": False,
                    }
                )
            elif days_until_due <= 30:
                reminders.append(
                    {
                        "kind": "mandatory_upcoming",
                        "severity": "warning",
                        "title": "Upcoming Mandatory Deadline",
                        "course_title": enr["course_title"],
                        "enrollment_id": enr["id"],
                        "certificate_id": None,
                        "target_date": enr["due_date"],
                        "remaining_days": days_until_due,
                        "cert_status": None,
                        "can_start_renewal": False,
                        "renewal_in_progress": False,
                    }
                )

    severity_rank = {"danger": 1, "warning": 2, "info": 3}
    reminders.sort(key=lambda r: (severity_rank[r["severity"]], r["target_date"] or "9999-12-31"))
    return reminders


def get_admin_alert_overview(db, reference_date=None):
    """Summary counts of actionable compliance/renewal alerts for admin dashboard."""
    ref = _parse_iso_date(reference_date) if reference_date is not None else utc_today()
    latest_certs = _fetch_latest_certificates_by_enrollment(db)
    expiring_certs = 0
    expired_certs = 0
    for cert in latest_certs.values():
        status, _ = cert_service.calculate_certificate_status(
            cert["expiry_date"], reference_date=ref
        )
        if status == "expiring_soon":
            expiring_certs += 1
        elif status == "expired":
            expired_certs += 1

    overdue_mandatory = db.execute(
        "SELECT COUNT(*) FROM enrollments e "
        "JOIN courses c ON c.id = e.course_id "
        "WHERE c.category = 'compliance' "
        "  AND e.completed_at IS NULL "
        "  AND e.status != 'completed' "
        "  AND e.due_date IS NOT NULL "
        "  AND e.due_date < ?",
        (ref.isoformat(),),
    ).fetchone()[0]

    renewals_in_progress = db.execute(
        "SELECT COUNT(*) FROM enrollments WHERE renewal_started_at IS NOT NULL"
    ).fetchone()[0]

    return {
        "expiring_certificates": expiring_certs,
        "expired_certificates": expired_certs,
        "overdue_mandatory": overdue_mandatory,
        "renewals_in_progress": renewals_in_progress,
    }