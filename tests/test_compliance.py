"""Dynamic compliance classification and overdue/late-completion tests (Phase 10).

Run:  python -m unittest tests.test_compliance -v
instance/elcms.db is never modified; verified via file stat fingerprint.
"""
import os
import shutil
import tempfile
import unittest
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

import database
from app import create_app
from services import compliance as compliance_service

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB = os.path.join(PROJECT_ROOT, "instance", "elcms.db")


def _fingerprint(path):
    if not os.path.exists(path):
        return None
    stat = os.stat(path)
    return (stat.st_size, stat.st_mtime_ns)


_real_db_before = None


def setUpModule():
    global _real_db_before
    _real_db_before = _fingerprint(REAL_DB)


def tearDownModule():
    assert _fingerprint(REAL_DB) == _real_db_before, \
        "instance/elcms.db was modified during the tests!"


class ComplianceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_comp_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-only-secret",
            "DATABASE": db_path,
        })
        with self.app.app_context():
            database.init_db()
        self.admin_id = self.make_user("Admin", "admin@test.local", "Admin#123", "admin", "HQ")
        self.emp_id = self.make_user("Employee One", "emp1@test.local", "Emp#12345", "employee", "Ops")
        self.ref = date(2026, 12, 15)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def sql(self, query, params=()):
        with self.app.app_context():
            db = database.get_db()
            cursor = db.execute(query, params)
            db.commit()
            return cursor.lastrowid

    def make_user(self, name, email, password, role="employee", dept="Ops"):
        return self.sql(
            "INSERT INTO users (name, email, password_hash, role, department) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, email, generate_password_hash(password), role, dept),
        )

    def make_course(self, title, category="compliance", cert=1, validity=365):
        return self.sql(
            "INSERT INTO courses (title, description, content, category, "
            "certificate_enabled, validity_days, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, "Desc", "Content", category, cert, validity, self.admin_id),
        )

    def make_assessment(self, course_id):
        return self.sql(
            "INSERT INTO assessments (course_id, title, passing_score) VALUES (?, 'Quiz', 70)",
            (course_id,),
        )

    def attach_cert(self, enrollment_id, assessment_id, issued_date, expiry_date, code):
        rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed, attempted_at) "
            "VALUES (?, ?, 1, 1, 100.0, 1, ?)",
            (enrollment_id, assessment_id, issued_date + " 10:00:00"),
        )
        return self.sql(
            "INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) "
            "VALUES (?, ?, ?, ?)",
            (code, rid, issued_date, expiry_date),
        )

    # ---------- Tests 1–15 ----------
    def test_01_completed_certificate_disabled_mandatory_course_is_compliant(self):
        cid = self.make_course("Policy Acknowledgement", category="compliance", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-12-10 09:00:00')",
            (self.emp_id, cid),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "compliant")

    def test_02_incomplete_mandatory_course_within_deadline_is_pending(self):
        cid = self.make_course("Upcoming Compliance", category="compliance", cert=1, validity=365)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status) "
            "VALUES (?, ?, '2026-12-25', 'in_progress')",
            (self.emp_id, cid),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "pending")

    def test_03_incomplete_mandatory_course_without_deadline_is_pending(self):
        cid = self.make_course("No Deadline Compliance", category="compliance", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status) "
            "VALUES (?, ?, NULL, 'not_started')",
            (self.emp_id, cid),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "pending")

    def test_04_incomplete_mandatory_course_past_deadline_is_non_compliant(self):
        cid = self.make_course("Overdue Compliance", category="compliance", cert=1, validity=365)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status) "
            "VALUES (?, ?, '2026-12-14', 'in_progress')",
            (self.emp_id, cid),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "non_compliant")

    def test_05_expiring_mandatory_certificate_produces_at_risk(self):
        cid = self.make_course("Fire Safety", category="compliance", cert=1, validity=365)
        aid = self.make_assessment(cid)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-01-01 10:00:00')",
            (self.emp_id, cid),
        )
        self.attach_cert(eid, aid, "2026-01-01", "2027-01-14", "ELCMS-ATRISK01")  # 30 days from 2026-12-15
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "at_risk")

    def test_06_expired_mandatory_certificate_produces_non_compliant(self):
        cid = self.make_course("Data Privacy", category="compliance", cert=1, validity=365)
        aid = self.make_assessment(cid)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2025-01-01 10:00:00')",
            (self.emp_id, cid),
        )
        self.attach_cert(eid, aid, "2025-01-01", "2026-12-14", "ELCMS-EXPIRED01")
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "non_compliant")

    def test_07_non_expiring_mandatory_certificate_is_compliant(self):
        cid = self.make_course("Code of Conduct", category="compliance", cert=1, validity=None)
        aid = self.make_assessment(cid)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-01-01 10:00:00')",
            (self.emp_id, cid),
        )
        self.attach_cert(eid, aid, "2026-01-01", None, "ELCMS-FOREVER01")
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "compliant")

    def test_08_completed_cert_enabled_mandatory_without_cert_is_non_compliant(self):
        cid = self.make_course("Broken Cert Course", category="compliance", cert=1, validity=365)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-12-10 10:00:00')",
            (self.emp_id, cid),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "non_compliant")

    def test_09_valid_certificate_continues_covering_active_renewal(self):
        cid = self.make_course("Workplace Safety", category="compliance", cert=1, validity=365)
        aid = self.make_assessment(cid)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at, renewal_started_at) "
            "VALUES (?, ?, 'in_progress', '2026-01-01 10:00:00', '2026-12-15 08:00:00')",
            (self.emp_id, cid),
        )
        # Certificate still has 20 days left -> employee is AT_RISK (not NON_COMPLIANT) during renewal
        self.attach_cert(eid, aid, "2026-01-01", "2027-01-04", "ELCMS-RENEWCOV1")
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "at_risk")

    def test_10_successful_renewal_restores_compliance(self):
        cid = self.make_course("Workplace Safety", category="compliance", cert=1, validity=365)
        aid = self.make_assessment(cid)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2025-01-01 10:00:00')",
            (self.emp_id, cid),
        )
        self.attach_cert(eid, aid, "2025-01-01", "2026-12-01", "ELCMS-OLDEXP1")
        with self.app.app_context():
            before = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(before["overall_status"], "non_compliant")

        # Issue renewed certificate valid into 2027
        self.attach_cert(eid, aid, "2026-12-15", "2027-12-15", "ELCMS-NEWVAL1")
        with self.app.app_context():
            after = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(after["overall_status"], "compliant")

    def test_11_optional_skill_courses_do_not_affect_compliance(self):
        skill = self.make_course("Python Tips", category="skill", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status) "
            "VALUES (?, ?, '2020-01-01', 'not_started')",
            (self.emp_id, skill),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "not_applicable")

    def test_12_employee_without_mandatory_assignments_is_not_applicable(self):
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "not_applicable")
            self.assertEqual(emp["mandatory_total"], 0)

    def test_13_employee_level_precedence_is_enforced(self):
        # Compliant course + Pending course + At-Risk course -> AT_RISK
        c_ok = self.make_course("C1", category="compliance", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-12-10 08:00:00')",
            (self.emp_id, c_ok),
        )
        c_pend = self.make_course("C2", category="compliance", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status) "
            "VALUES (?, ?, '2026-12-30', 'not_started')",
            (self.emp_id, c_pend),
        )
        c_risk = self.make_course("C3", category="compliance", cert=1, validity=365)
        a_risk = self.make_assessment(c_risk)
        e_risk = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-01-01 08:00:00')",
            (self.emp_id, c_risk),
        )
        self.attach_cert(e_risk, a_risk, "2026-01-01", "2026-12-25", "ELCMS-PREC1")

        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "at_risk")

        # Add Non-Compliant course -> NON_COMPLIANT overrides AT_RISK
        c_bad = self.make_course("C4", category="compliance", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status) "
            "VALUES (?, ?, '2026-12-01', 'not_started')",
            (self.emp_id, c_bad),
        )
        with self.app.app_context():
            emp = compliance_service.get_employee_compliance(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "non_compliant")

    def test_14_late_completion_and_reopened_renewal_overdue_distinction(self):
        cid = self.make_course("Late Completed Course", category="compliance", cert=0, validity=None)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, due_date, status, completed_at) "
            "VALUES (?, ?, '2026-12-05', 'completed', '2026-12-10 14:00:00')",
            (self.emp_id, cid),
        )
        with self.app.app_context():
            db = database.get_db()
            enr = dict(db.execute("SELECT * FROM enrollments WHERE id = ?", (eid,)).fetchone())
            self.assertTrue(compliance_service.is_completed_late(enr))
            self.assertFalse(compliance_service.is_enrollment_overdue(enr, self.ref))
            emp = compliance_service.get_employee_compliance(db, self.emp_id, self.ref)
            self.assertEqual(emp["overall_status"], "compliant")
            self.assertTrue(emp["courses"][0]["completed_late"])

    def test_15_organizational_compliance_rate_excludes_not_applicable_and_at_risk(self):
        # self.emp_id -> compliant
        c1 = self.make_course("Comp 1", category="compliance", cert=0, validity=None)
        self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-12-10 08:00:00')",
            (self.emp_id, c1),
        )
        # emp2 -> at_risk (must not count as compliant)
        emp2 = self.make_user("Emp 2", "emp2@test.local", "Emp#12345")
        c2 = self.make_course("Comp 2", category="compliance", cert=1, validity=365)
        a2 = self.make_assessment(c2)
        e2 = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status, completed_at) "
            "VALUES (?, ?, 'completed', '2026-01-01 08:00:00')",
            (emp2, c2),
        )
        self.attach_cert(e2, a2, "2026-01-01", "2026-12-20", "ELCMS-RATE1")

        # emp3 -> not_applicable (excluded from denominator)
        self.make_user("Emp 3", "emp3@test.local", "Emp#12345")

        with self.app.app_context():
            org = compliance_service.get_organization_compliance(database.get_db(), self.ref)
            self.assertEqual(org["counts"]["compliant"], 1)
            self.assertEqual(org["counts"]["at_risk"], 1)
            self.assertEqual(org["counts"]["not_applicable"], 1)
            self.assertEqual(org["applicable_employees"], 2)
            self.assertAlmostEqual(org["compliance_rate"], 50.0)


if __name__ == "__main__":
    unittest.main()