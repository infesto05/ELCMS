"""Performance analytics and employee overview metrics tests (Phase 10).

Run:  python -m unittest tests.test_analytics -v
instance/elcms.db is never modified; verified via file stat fingerprint.
"""
import json
import os
import re
import shutil
import tempfile
import unittest
from datetime import date

from werkzeug.security import generate_password_hash

import database
from app import create_app
from services import analytics as analytics_service

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB = os.path.join(PROJECT_ROOT, "instance", "elcms.db")

ADMIN_EMAIL, ADMIN_PW = "admin@test.local", "AdminPass#123"
EMP_EMAIL, EMP_PW = "emp@test.local", "EmployeePass#123"
OTHER_EMAIL, OTHER_PW = "other@test.local", "OtherPass#123"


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


class AnalyticsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_analytics_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-only-secret",
            "DATABASE": db_path,
        })
        with self.app.app_context():
            database.init_db()
        self.admin_id = self.make_user("Admin", ADMIN_EMAIL, ADMIN_PW, "admin", "HQ")
        self.emp_id = self.make_user("Emp One", EMP_EMAIL, EMP_PW, "employee", "Operations")
        self.other_id = self.make_user("Emp Two", OTHER_EMAIL, OTHER_PW, "employee", "Engineering")
        self.client = self.app.test_client()
        self.admin_client = self.app.test_client()
        self.ref = date(2026, 12, 15)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def sql(self, query, params=()):
        with self.app.app_context():
            db = database.get_db()
            cursor = db.execute(query, params)
            db.commit()
            return cursor.lastrowid

    def make_user(self, name, email, password, role="employee", dept="Operations"):
        return self.sql(
            "INSERT INTO users (name, email, password_hash, role, department) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, email, generate_password_hash(password), role, dept),
        )

    def make_course(self, title="Safety", category="compliance", cert=1, validity=365):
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

    def token(self, client, url):
        html = client.get(url).get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match, "no CSRF token on " + url)
        return match.group(1)

    def login(self, client, email, password):
        return client.post("/login", data={
            "email": email,
            "password": password,
            "csrf_token": self.token(client, "/login"),
        })

    def as_employee(self):
        self.assertEqual(self.login(self.client, EMP_EMAIL, EMP_PW).status_code, 302)

    def as_admin(self):
        self.assertEqual(self.login(self.admin_client, ADMIN_EMAIL, ADMIN_PW).status_code, 302)

    # ---------- Tests 1–12 ----------
    def test_01_enrollment_counts_and_completion_rate(self):
        c1 = self.make_course("C1")
        c2 = self.make_course("C2")
        self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.emp_id, c1))
        self.sql("INSERT INTO enrollments (user_id, course_id, status) VALUES (?, ?, 'in_progress')", (self.emp_id, c2))
        self.sql("INSERT INTO enrollments (user_id, course_id, status) VALUES (?, ?, 'not_started')", (self.other_id, c1))

        with self.app.app_context():
            data = analytics_service.get_organization_analytics(database.get_db(), self.ref)
            self.assertEqual(data["total_employees"], 2)
            self.assertEqual(data["total_courses"], 2)
            self.assertEqual(data["total_enrollments"], 3)
            self.assertEqual(data["completed_enrollments"], 1)
            self.assertAlmostEqual(data["training_completion_rate"], 33.3)

    def test_02_assessment_attempt_metrics_and_pass_rate(self):
        cid = self.make_course("C1")
        aid = self.make_assessment(cid)
        eid = self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.emp_id, cid))
        self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed) VALUES (?, ?, 2, 5, 40.0, 0)", (eid, aid))
        self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed) VALUES (?, ?, 4, 5, 80.0, 1)", (eid, aid))

        with self.app.app_context():
            data = analytics_service.get_organization_analytics(database.get_db(), self.ref)
            self.assertEqual(data["total_attempts"], 2)
            self.assertEqual(data["passed_attempts"], 1)
            self.assertEqual(data["failed_attempts"], 1)
            self.assertAlmostEqual(data["assessment_pass_rate"], 50.0)
            self.assertAlmostEqual(data["avg_score"], 60.0)

    def test_03_historical_attempts_included_in_analytics(self):
        cid = self.make_course("C1")
        aid = self.make_assessment(cid)
        eid = self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.emp_id, cid))
        for score, passed in ((50.0, 0), (100.0, 1), (90.0, 1)):
            self.sql(
                "INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed) "
                "VALUES (?, ?, 1, 1, ?, ?)",
                (eid, aid, score, passed),
            )
        with self.app.app_context():
            data = analytics_service.get_organization_analytics(database.get_db(), self.ref)
            self.assertEqual(data["total_attempts"], 3)
            self.assertEqual(data["passed_attempts"], 2)
            self.assertAlmostEqual(data["avg_score"], 80.0)

    def test_04_latest_certificate_analytics_do_not_double_count(self):
        cid = self.make_course("C1")
        aid = self.make_assessment(cid)
        eid = self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-01-01 10:00:00')", (self.emp_id, cid))
        r1 = self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed, attempted_at) VALUES (?, ?, 1, 1, 100.0, 1, '2026-01-01 10:00:00')", (eid, aid))
        r2 = self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed, attempted_at) VALUES (?, ?, 1, 1, 100.0, 1, '2026-12-15 10:00:00')", (eid, aid))
        self.sql("INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) VALUES ('ELCMS-HIST1', ?, '2026-01-01', '2026-11-01')", (r1,))
        self.sql("INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) VALUES ('ELCMS-CURR1', ?, '2026-12-15', '2027-12-15')", (r2,))

        with self.app.app_context():
            data = analytics_service.get_organization_analytics(database.get_db(), self.ref)
            self.assertEqual(data["active_certificates_total"], 1)
            self.assertEqual(data["total_certificates_history"], 2)
            self.assertEqual(data["certificate_distribution"]["valid"], 1)
            self.assertEqual(data["certificate_distribution"]["expired"], 0)

    def test_05_department_wise_metrics_are_accurate(self):
        cid = self.make_course("C1")
        self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.emp_id, cid))
        self.sql("INSERT INTO enrollments (user_id, course_id, status) VALUES (?, ?, 'not_started')", (self.other_id, cid))

        with self.app.app_context():
            data = analytics_service.get_organization_analytics(database.get_db(), self.ref)
            by_dept = {d["department"]: d for d in data["departments"]}
            self.assertAlmostEqual(by_dept["Operations"]["completion_rate"], 100.0)
            self.assertAlmostEqual(by_dept["Engineering"]["completion_rate"], 0.0)

    def test_06_zero_data_cases_handled_without_division_errors(self):
        self.sql("DELETE FROM users WHERE role = 'employee'")
        with self.app.app_context():
            data = analytics_service.get_organization_analytics(database.get_db(), self.ref)
            self.assertEqual(data["total_employees"], 0)
            self.assertEqual(data["training_completion_rate"], 0.0)
            self.assertEqual(data["assessment_pass_rate"], 0.0)
            self.assertEqual(data["avg_score"], 0.0)
            self.assertEqual(data["compliance"]["compliance_rate"], 0.0)

    def test_07_employee_dashboard_metrics_are_ownership_scoped(self):
        cid = self.make_course("C1")
        aid = self.make_assessment(cid)
        e_other = self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.other_id, cid))
        r_other = self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)", (e_other, aid))
        self.sql("INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) VALUES ('ELCMS-OTHER99', ?, '2026-12-10', '2027-12-10')", (r_other,))

        with self.app.app_context():
            stats, reminders = analytics_service.get_employee_overview_metrics(database.get_db(), self.emp_id, self.ref)
            self.assertEqual(stats["total"], 0)
            self.assertEqual(stats["assessment_attempts"], 0)
            self.assertEqual(stats["certificates_earned"], 0)
            self.assertEqual(reminders, [])

    def test_08_employee_denied_admin_compliance_and_analytics_routes(self):
        self.as_employee()
        self.assertEqual(self.client.get("/admin/compliance").status_code, 403)
        self.assertEqual(self.client.get("/admin/analytics").status_code, 403)

    def test_09_unauthenticated_redirected_from_new_routes(self):
        for url in ("/employee/reminders", "/admin/compliance", "/admin/analytics"):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertTrue(resp.headers["Location"].endswith("/login"))

    def test_10_admin_compliance_page_renders_and_filters(self):
        cid = self.make_course("Mandatory Safety", category="compliance", cert=0, validity=None)
        self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.emp_id, cid))

        self.as_admin()
        body = self.admin_client.get("/admin/compliance?status=compliant").get_data(as_text=True)
        self.assertIn("<td><strong>Emp One</strong></td>", body)
        self.assertNotIn("<td><strong>Emp Two</strong></td>", body)

    def test_11_admin_analytics_page_renders_with_json_chart_data(self):
        cid = self.make_course("Mandatory Safety")
        self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-12-10 10:00:00')", (self.emp_id, cid))

        self.as_admin()
        body = self.admin_client.get("/admin/analytics").get_data(as_text=True)
        match = re.search(r'<script id="analytics-chart-data" type="application/json">(.*?)</script>', body, re.S)
        self.assertIsNotNone(match)
        payload = json.loads(match.group(1))
        self.assertIn("enrollment_status", payload)
        self.assertIn("department_completion", payload)

    def test_12_employee_reminders_page_renders_dynamic_alerts(self):
        cid = self.make_course("Safety Renewal", category="compliance", cert=1, validity=365)
        aid = self.make_assessment(cid)
        eid = self.sql("INSERT INTO enrollments (user_id, course_id, status, completed_at) VALUES (?, ?, 'completed', '2026-01-01 10:00:00')", (self.emp_id, cid))
        rid = self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, total_questions, score, passed, attempted_at) VALUES (?, ?, 1, 1, 100.0, 1, '2026-01-01 10:00:00')", (eid, aid))
        self.sql(
            "INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) "
            "VALUES ('ELCMS-EXP01', ?, '2020-01-01', '2021-01-01')",
            (rid,),
        )
        self.as_employee()
        resp = self.client.get("/employee/reminders")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("Certificate Expired", body)
        self.assertIn("Start Renewal", body)


if __name__ == "__main__":
    unittest.main()