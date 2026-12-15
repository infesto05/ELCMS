"""Descriptive database-driven performance analytics (Phase 10)."""
from services import certification as cert_service
from services import compliance as compliance_service


def get_organization_analytics(db, reference_date=None):
    """Compute organizational metrics, chart series, and department breakdowns."""
    ref = (
        compliance_service._parse_iso_date(reference_date)
        if reference_date is not None
        else compliance_service.utc_today()
    )

    total_employees = db.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'employee'"
    ).fetchone()[0]
    total_courses = db.execute("SELECT COUNT(*) FROM courses").fetchone()[0]

    enr_row = db.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(status = 'not_started'), 0) AS not_started, "
        "COALESCE(SUM(status = 'in_progress'), 0) AS in_progress, "
        "COALESCE(SUM(status = 'learning_completed'), 0) AS learning_completed, "
        "COALESCE(SUM(status = 'completed'), 0) AS completed, "
        "COALESCE(SUM(renewal_started_at IS NOT NULL), 0) AS renewals_in_progress "
        "FROM enrollments"
    ).fetchone()
    total_enrollments = enr_row["total"]
    completed_enrollments = enr_row["completed"]
    training_completion_rate = (
        round((completed_enrollments / total_enrollments) * 100, 1)
        if total_enrollments
        else 0.0
    )

    res_row = db.execute(
        "SELECT COUNT(*) AS total_attempts, "
        "COALESCE(SUM(passed = 1), 0) AS passed_attempts, "
        "COALESCE(SUM(passed = 0), 0) AS failed_attempts, "
        "AVG(score) AS avg_score "
        "FROM results"
    ).fetchone()
    total_attempts = res_row["total_attempts"]
    passed_attempts = res_row["passed_attempts"]
    failed_attempts = res_row["failed_attempts"]
    avg_score = (
        round(float(res_row["avg_score"]), 1)
        if res_row["avg_score"] is not None
        else 0.0
    )
    assessment_pass_rate = (
        round((passed_attempts / total_attempts) * 100, 1)
        if total_attempts
        else 0.0
    )

    # Compliance distribution (shared service for consistency across all pages).
    comp = compliance_service.get_organization_compliance(db, reference_date=ref)

    # Current certificate distribution uses latest certificate per enrollment.
    latest_certs = compliance_service._fetch_latest_certificates_by_enrollment(db)
    cert_dist = {
        "valid": 0,
        "non_expiring": 0,
        "expiring_soon": 0,
        "expired": 0,
    }
    for cert in latest_certs.values():
        c_status, _ = cert_service.calculate_certificate_status(
            cert["expiry_date"], reference_date=ref
        )
        cert_dist[c_status] += 1

    total_certificates_history = db.execute(
        "SELECT COUNT(*) FROM certifications"
    ).fetchone()[0]

    # Department-wise training completion rates.
    dept_rows = db.execute(
        "SELECT COALESCE(NULLIF(trim(u.department), ''), 'Unassigned') AS department, "
        "COUNT(DISTINCT u.id) AS employees, "
        "COUNT(e.id) AS enrollments, "
        "COALESCE(SUM(e.status = 'completed'), 0) AS completed "
        "FROM users u "
        "LEFT JOIN enrollments e ON e.user_id = u.id "
        "WHERE u.role = 'employee' "
        "GROUP BY department "
        "ORDER BY department COLLATE NOCASE"
    ).fetchall()
    departments = []
    for d in dept_rows:
        rate = (
            round((d["completed"] / d["enrollments"]) * 100, 1)
            if d["enrollments"]
            else 0.0
        )
        departments.append(
            {
                "department": d["department"],
                "employees": d["employees"],
                "enrollments": d["enrollments"],
                "completed": d["completed"],
                "completion_rate": rate,
            }
        )

    # Course-wise attempt statistics.
    course_rows = db.execute(
        "SELECT c.id, c.title, "
        "COUNT(r.id) AS attempts, "
        "COALESCE(SUM(r.passed = 1), 0) AS passed, "
        "AVG(r.score) AS avg_score "
        "FROM courses c "
        "LEFT JOIN assessments a ON a.course_id = c.id "
        "LEFT JOIN results r ON r.assessment_id = a.id "
        "GROUP BY c.id "
        "ORDER BY c.title COLLATE NOCASE"
    ).fetchall()
    courses = [
        {
            "id": c["id"],
            "title": c["title"],
            "attempts": c["attempts"],
            "passed": c["passed"],
            "avg_score": round(float(c["avg_score"]), 1) if c["avg_score"] is not None else 0.0,
        }
        for c in course_rows
    ]

    chart_data = {
        "enrollment_status": {
            "labels": ["Not Started", "In Progress", "Learning Completed", "Completed"],
            "values": [
                enr_row["not_started"],
                enr_row["in_progress"],
                enr_row["learning_completed"],
                enr_row["completed"],
            ],
        },
        "assessment_outcomes": {
            "labels": ["Passed Attempts", "Failed Attempts"],
            "values": [passed_attempts, failed_attempts],
        },
        "compliance_status": {
            "labels": ["Compliant", "At Risk", "Pending", "Non-Compliant", "Not Applicable"],
            "values": [
                comp["counts"]["compliant"],
                comp["counts"]["at_risk"],
                comp["counts"]["pending"],
                comp["counts"]["non_compliant"],
                comp["counts"]["not_applicable"],
            ],
        },
        "department_completion": {
            "labels": [d["department"] for d in departments],
            "values": [d["completion_rate"] for d in departments],
        },
    }

    return {
        "total_employees": total_employees,
        "total_courses": total_courses,
        "total_enrollments": total_enrollments,
        "completed_enrollments": completed_enrollments,
        "training_completion_rate": training_completion_rate,
        "enrollment_breakdown": {
            "not_started": enr_row["not_started"],
            "in_progress": enr_row["in_progress"],
            "learning_completed": enr_row["learning_completed"],
            "completed": enr_row["completed"],
        },
        "total_attempts": total_attempts,
        "passed_attempts": passed_attempts,
        "failed_attempts": failed_attempts,
        "avg_score": avg_score,
        "assessment_pass_rate": assessment_pass_rate,
        "compliance": comp,
        "certificate_distribution": cert_dist,
        "active_certificates_total": len(latest_certs),
        "total_certificates_history": total_certificates_history,
        "renewals_in_progress": enr_row["renewals_in_progress"],
        "departments": departments,
        "courses": courses,
        "chart_data": chart_data,
    }


def get_employee_overview_metrics(db, user_id, reference_date=None):
    """Ownership-scoped performance, compliance, renewal, and reminder summary."""
    ref = (
        compliance_service._parse_iso_date(reference_date)
        if reference_date is not None
        else compliance_service.utc_today()
    )
    enr_row = db.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(status = 'not_started'), 0) AS not_started, "
        "COALESCE(SUM(status = 'in_progress'), 0) AS in_progress, "
        "COALESCE(SUM(status = 'learning_completed'), 0) AS learning_completed, "
        "COALESCE(SUM(status = 'completed'), 0) AS completed, "
        "COALESCE(SUM(completed_at IS NULL AND status != 'completed' "
        "             AND due_date IS NOT NULL AND due_date < ?), 0) AS overdue, "
        "COALESCE(SUM(renewal_started_at IS NOT NULL), 0) AS active_renewals "
        "FROM enrollments WHERE user_id = ?",
        (ref.isoformat(), user_id),
    ).fetchone()

    stats = dict(enr_row)
    stats["completion_pct"] = (
        round((stats["completed"] / stats["total"]) * 100, 1)
        if stats["total"]
        else 0.0
    )

    res_row = db.execute(
        "SELECT COUNT(*) AS attempts, AVG(r.score) AS avg_score "
        "FROM results r "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "WHERE e.user_id = ?",
        (user_id,),
    ).fetchone()
    stats["assessment_attempts"] = res_row["attempts"]
    stats["avg_score"] = (
        round(float(res_row["avg_score"]), 1)
        if res_row["avg_score"] is not None
        else 0.0
    )

    stats["certificates_earned"] = db.execute(
        "SELECT COUNT(*) FROM certifications cert "
        "JOIN results r ON r.id = cert.result_id "
        "JOIN enrollments e ON e.id = r.enrollment_id "
        "WHERE e.user_id = ?",
        (user_id,),
    ).fetchone()[0]

    comp = compliance_service.get_employee_compliance(db, user_id, reference_date=ref)
    reminders = compliance_service.get_employee_reminders(db, user_id, reference_date=ref)

    stats["compliance_status"] = comp["overall_status"]
    stats["compliance_label"] = comp["overall_label"]
    stats["reminder_count"] = len(reminders)
    return stats, reminders[:5]