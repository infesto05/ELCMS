"""Certificate issuance, backfill, status, and RBAC tests (Phase 9).

Run:  python -m unittest tests.test_certification -v
instance/elcms.db is never modified; verified via file stat fingerprint.
"""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from werkzeug.security import generate_password_hash

import database
from app import create_app
from services import certification as cert_service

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


class CertificationTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_cert_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.assertNotEqual(os.path.abspath(db_path), os.path.abspath(REAL_DB))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-only-secret",
                               "DATABASE": db_path})
        with self.app.app_context():
            database.init_db()
        self.admin_id = self.make_user("Test Admin", ADMIN_EMAIL, ADMIN_PW, "admin", "Admin")
        self.emp_id = self.make_user("Emma Test", EMP_EMAIL, EMP_PW, "employee", "Ops")
        self.other_id = self.make_user("Other Emp", OTHER_EMAIL, OTHER_PW, "employee", "IT")
        self.client = self.app.test_client()
        self.admin_client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---------- DB helpers ----------
    def sql(self, query, params=()):
        with self.app.app_context():
            db = database.get_db()
            cursor = db.execute(query, params)
            db.commit()
            return cursor.lastrowid

    def scalar(self, query, params=()):
        with self.app.app_context():
            return database.get_db().execute(query, params).fetchone()[0]

    def row(self, query, params=()):
        with self.app.app_context():
            found = database.get_db().execute(query, params).fetchone()
            return dict(found) if found else None

    def make_user(self, name, email, password, role="employee", dept="Ops"):
        return self.sql(
            "INSERT INTO users (name, email, password_hash, role, department) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, email, generate_password_hash(password), role, dept),
        )

    def make_course(self, title="Workplace Safety", category="compliance", cert=1, validity=365):
        return self.sql(
            "INSERT INTO courses (title, description, content, category, "
            "certificate_enabled, validity_days, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, "Course description", "Course content", category, cert, validity, self.admin_id),
        )

    def make_assessment(self, course_id, title="Safety Assessment", passing=70, answers=("A", "B")):
        aid = self.sql(
            "INSERT INTO assessments (course_id, title, passing_score) VALUES (?, ?, ?)",
            (course_id, title, passing),
        )
        qids = []
        for idx, correct in enumerate(answers, start=1):
            qid = self.sql(
                "INSERT INTO questions (assessment_id, question_text, option_a, option_b, "
                "option_c, option_d, correct_option) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (aid, f"Question {idx}?", "Opt A", "Opt B", "Opt C", "Opt D", correct),
            )
            qids.append(qid)
        return aid, qids

    def make_enrollment(self, user_id, course_id, status="learning_completed"):
        return self.sql(
            "INSERT INTO enrollments (user_id, course_id, status) VALUES (?, ?, ?)",
            (user_id, course_id, status),
        )

    # ---------- HTTP helpers ----------
    def token(self, client, url):
        html = client.get(url).get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match, "no CSRF token on " + url)
        return match.group(1)

    def login(self, client, email, password):
        return client.post("/login", data={
            "email": email, "password": password,
            "csrf_token": self.token(client, "/login"),
        })

    def as_employee(self):
        self.assertEqual(self.login(self.client, EMP_EMAIL, EMP_PW).status_code, 302)

    def as_admin(self):
        self.assertEqual(self.login(self.admin_client, ADMIN_EMAIL, ADMIN_PW).status_code, 302)

    def post(self, url, data=None, client=None, token_url="/employee/dashboard"):
        client = client or self.client
        payload = dict(data or {})
        payload["csrf_token"] = self.token(client, token_url)
        return client.post(url, data=payload)

    def get(self, url, client=None):
        return (client or self.client).get(url).get_data(as_text=True)

    # ---------- Tests 1–26 ----------
    def test_01_passing_certificate_enabled_course_creates_certificate(self):
        cid = self.make_course(cert=1, validity=365)
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)

    def test_02_failed_assessments_do_not_create_certificates(self):
        cid = self.make_course(cert=1, validity=365)
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "D", f"answer_{qids[1]}": "D"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 0)

    def test_03_passing_certificate_disabled_course_does_not_create_certificate(self):
        cid = self.make_course(title="Skill Course", category="skill", cert=0, validity=None)
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (eid,))["status"], "completed")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 0)

    def test_04_certificate_code_is_unique(self):
        c1 = self.make_course("Course 1", cert=1, validity=365)
        _, q1 = self.make_assessment(c1, answers=("A",))
        e1 = self.make_enrollment(self.emp_id, c1, "learning_completed")

        c2 = self.make_course("Course 2", cert=1, validity=365)
        _, q2 = self.make_assessment(c2, answers=("A",))
        e2 = self.make_enrollment(self.emp_id, c2, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{e1}", {f"answer_{q1[0]}": "A"})
        self.post(f"/employee/assessment/{e2}", {f"answer_{q2[0]}": "A"})

        with self.app.app_context():
            codes = [r["certificate_code"] for r in database.get_db().execute(
                "SELECT certificate_code FROM certifications"
            ).fetchall()]
        self.assertEqual(len(codes), 2)
        self.assertNotEqual(codes[0], codes[1])
        for code in codes:
            self.assertRegex(code, r"^ELCMS-[0-9A-F]{32}$")

    def test_05_certificate_references_correct_result(self):
        cid = self.make_course(cert=1, validity=365)
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        # First fail (result 1), then pass (result 2)
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "D", f"answer_{qids[1]}": "D"})
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        passing_result = self.row("SELECT id FROM results WHERE enrollment_id = ? AND passed = 1", (eid,))
        cert = self.row("SELECT * FROM certifications")
        self.assertEqual(cert["result_id"], passing_result["id"])

    def test_06_certificate_expiry_matches_configured_validity(self):
        cid = self.make_course(cert=1, validity=180)
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        cert = self.row("SELECT issued_date, expiry_date FROM certifications")
        issued = date.fromisoformat(cert["issued_date"])
        expiry = date.fromisoformat(cert["expiry_date"])
        self.assertEqual((expiry - issued).days, 180)

    def test_07_non_expiring_certificates_have_null_expiry(self):
        cid = self.make_course(cert=1, validity=None)
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        cert = self.row("SELECT issued_date, expiry_date FROM certifications")
        self.assertIsNotNone(cert["issued_date"])
        self.assertIsNone(cert["expiry_date"])

    def test_08_duplicate_issuance_does_not_create_another_record(self):
        cid = self.make_course(cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "completed")
        rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (eid, aid),
        )
        with self.app.app_context():
            db = database.get_db()
            first = cert_service.issue_certificate(db, rid)
            second = cert_service.issue_certificate(db, rid)
            db.commit()
            self.assertTrue(first.created)
            self.assertFalse(second.created)
            self.assertEqual(first.id, second.id)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)

    def test_09_invalid_result_and_assessment_relationships_rejected(self):
        cid = self.make_course(cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid_incomplete = self.make_enrollment(self.emp_id, cid, "learning_completed")
        rid_incomplete = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (eid_incomplete, aid),
        )

        eid_fail = self.make_enrollment(self.other_id, cid, "completed")
        rid_fail = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 0, 1, 0.0, 0)",
            (eid_fail, aid),
        )

        with self.app.app_context():
            db = database.get_db()
            with self.assertRaises(cert_service.CertificateEligibilityError):
                cert_service.issue_certificate(db, 999999)
            with self.assertRaises(cert_service.CertificateEligibilityError):
                cert_service.issue_certificate(db, rid_incomplete)
            with self.assertRaises(cert_service.CertificateEligibilityError):
                cert_service.issue_certificate(db, rid_fail)
            with self.assertRaises(cert_service.CertificateEligibilityError):
                cert_service.issue_certificate(db, rid_incomplete, user_id=self.other_id)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 0)

    def test_10_certificate_issuance_failure_rolls_back_result_and_completion(self):
        cid = self.make_course(cert=1, validity=365)
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        with patch.object(
            cert_service,
            "issue_certificate",
            side_effect=sqlite3.IntegrityError("Simulated cert failure"),
        ):
            self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 0)
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (eid,))["status"], "learning_completed")

    def test_11_backfill_creates_certificates_for_eligible_historical_results(self):
        cid = self.make_course(cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "completed")
        rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed, attempted_at) "
            "VALUES (?, ?, 1, 1, 100.0, 1, '2026-12-14 16:02:25')",
            (eid, aid),
        )
        runner = self.app.test_cli_runner()
        res = runner.invoke(args=["backfill-certificates"])
        self.assertEqual(res.exit_code, 0, msg=f"CLI failed: {res.output!r} exc={res.exception!r}")
        self.assertIn("created=1", res.output)
        cert = self.row("SELECT * FROM certifications WHERE result_id = ?", (rid,))
        self.assertIsNotNone(cert)

    def test_12_backfill_uses_original_passing_result_date(self):
        cid = self.make_course(cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "completed")
        rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed, attempted_at) "
            "VALUES (?, ?, 1, 1, 100.0, 1, '2025-03-10 09:15:00')",
            (eid, aid),
        )
        self.app.test_cli_runner().invoke(args=["backfill-certificates"])
        cert = self.row("SELECT issued_date, expiry_date FROM certifications WHERE result_id = ?", (rid,))
        self.assertEqual(cert["issued_date"], "2025-03-10")
        self.assertEqual(cert["expiry_date"], "2026-03-10")

    def test_13_repeated_backfill_creates_zero_duplicates(self):
        cid = self.make_course(cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "completed")
        self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed, attempted_at) "
            "VALUES (?, ?, 1, 1, 100.0, 1, '2026-12-14 16:02:25')",
            (eid, aid),
        )
        runner = self.app.test_cli_runner()
        first = runner.invoke(args=["backfill-certificates"])
        second = runner.invoke(args=["backfill-certificates"])
        self.assertIn("created=1", first.output)
        self.assertIn("created=0", second.output)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)

    def test_14_backfill_skips_failed_results(self):
        cid = self.make_course(cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")
        self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 0, 1, 0.0, 0)",
            (eid, aid),
        )
        res = self.app.test_cli_runner().invoke(args=["backfill-certificates"])
        self.assertIn("created=0", res.output)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 0)

    def test_15_backfill_skips_certificate_disabled_courses(self):
        cid = self.make_course(title="No Cert Skill", category="skill", cert=0, validity=None)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "completed")
        self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (eid, aid),
        )
        res = self.app.test_cli_runner().invoke(args=["backfill-certificates"])
        self.assertIn("created=0, skipped=1, invalid=0", res.output)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 0)

    def test_16_employee_certificate_listing_is_ownership_scoped(self):
        c1 = self.make_course("My Certified Course", cert=1, validity=365)
        _, q1 = self.make_assessment(c1, answers=("A",))
        e1 = self.make_enrollment(self.emp_id, c1, "learning_completed")

        c2 = self.make_course("Other Certified Course", cert=1, validity=365)
        a2, _ = self.make_assessment(c2, answers=("A",))
        e2 = self.make_enrollment(self.other_id, c2, "completed")
        r2 = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (e2, a2),
        )
        with self.app.app_context():
            db = database.get_db()
            cert_service.issue_certificate(db, r2)
            db.commit()

        self.as_employee()
        self.post(f"/employee/assessment/{e1}", {f"answer_{q1[0]}": "A"})
        body = self.get("/employee/certifications")
        self.assertIn("My Certified Course", body)
        self.assertNotIn("Other Certified Course", body)

    def test_17_employee_can_view_own_certificate(self):
        cid = self.make_course("Fire Safety", cert=1, validity=365)
        _, qids = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        cert = self.row("SELECT * FROM certifications")
        body = self.get(f"/employee/certifications/{cert['id']}")
        self.assertIn("Certificate of Completion", body)
        self.assertIn("Emma Test", body)
        self.assertIn("Fire Safety", body)
        self.assertIn(cert["certificate_code"], body)
        self.assertIn("Print Certificate", body)

    def test_18_employee_cannot_view_another_employees_certificate(self):
        cid = self.make_course("Private Course", cert=1, validity=365)
        aid, _ = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.other_id, cid, "completed")
        rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (eid, aid),
        )
        with self.app.app_context():
            db = database.get_db()
            issued = cert_service.issue_certificate(db, rid)
            db.commit()

        self.as_employee()
        self.assertEqual(self.client.get(f"/employee/certifications/{issued.id}").status_code, 404)

    def test_19_administrator_can_view_certificate_records(self):
        cid = self.make_course("Compliance 101", cert=1, validity=365)
        _, qids = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        cert = self.row("SELECT * FROM certifications")

        self.as_admin()
        list_body = self.get("/admin/certifications", self.admin_client)
        self.assertIn("Emma Test", list_body)
        self.assertIn("Compliance 101", list_body)
        self.assertIn(cert["certificate_code"], list_body)

        detail_body = self.get(f"/admin/certifications/{cert['id']}", self.admin_client)
        self.assertIn("Certificate of Completion", detail_body)
        self.assertIn(cert["certificate_code"], detail_body)

    def test_20_employee_cannot_access_administrator_certificate_routes(self):
        self.as_employee()
        self.assertEqual(self.client.get("/admin/certifications").status_code, 403)
        self.assertEqual(self.client.get("/admin/certifications/1").status_code, 403)

    def test_21_certificate_status_expired(self):
        ref = date(2026, 12, 14)
        status, days = cert_service.calculate_certificate_status(ref - timedelta(days=1), ref)
        self.assertEqual((status, days), ("expired", -1))

    def test_22_certificate_status_on_expiry_date(self):
        ref = date(2026, 12, 14)
        status, days = cert_service.calculate_certificate_status(ref, ref)
        self.assertEqual((status, days), ("expiring_soon", 0))

    def test_23_certificate_status_30_days_remaining(self):
        ref = date(2026, 12, 14)
        status, days = cert_service.calculate_certificate_status(ref + timedelta(days=30), ref)
        self.assertEqual((status, days), ("expiring_soon", 30))

    def test_24_certificate_status_31_days_remaining(self):
        ref = date(2026, 12, 14)
        status, days = cert_service.calculate_certificate_status(ref + timedelta(days=31), ref)
        self.assertEqual((status, days), ("valid", 31))

    def test_25_non_expiring_status_calculated_correctly(self):
        ref = date(2026, 12, 14)
        status, days = cert_service.calculate_certificate_status(None, ref)
        self.assertEqual((status, days), ("non_expiring", None))

    def test_26_get_certificate_routes_do_not_mutate_database(self):
        cid = self.make_course(cert=1, validity=365)
        _, qids = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        before = self.row("SELECT * FROM certifications")

        self.client.get("/employee/certifications")
        self.client.get(f"/employee/certifications/{before['id']}")
        self.as_admin()
        self.admin_client.get("/admin/certifications")
        self.admin_client.get(f"/admin/certifications/{before['id']}")

        after = self.row("SELECT * FROM certifications")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()