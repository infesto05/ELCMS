"""Assessment module & automatic grading tests (Phase 8).

Run:  python -m unittest tests.test_assessment -v
instance/elcms.db is never written; the module verifies it is unchanged.
"""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash

import database
from app import create_app
from services import assessment as assessment_service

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


class AssessmentTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_assess_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.assertNotEqual(os.path.abspath(db_path), os.path.abspath(REAL_DB))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-only-secret",
                               "DATABASE": db_path})
        with self.app.app_context():
            database.init_db()
        self.admin_id = self.make_user("Test Admin", ADMIN_EMAIL, ADMIN_PW, "admin", "Admin")
        self.emp_id = self.make_user("Test Employee", EMP_EMAIL, EMP_PW, "employee", "Ops")
        self.other_id = self.make_user("Other Employee", OTHER_EMAIL, OTHER_PW, "employee", "IT")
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

    def make_assessment(self, course_id, title="Safety Assessment", passing=70, answers=("A", "B", "C", "D", "A")):
        aid = self.sql(
            "INSERT INTO assessments (course_id, title, passing_score) VALUES (?, ?, ?)",
            (course_id, title, passing),
        )
        qids = []
        for idx, correct in enumerate(answers, start=1):
            qid = self.sql(
                "INSERT INTO questions (assessment_id, question_text, option_a, option_b, "
                "option_c, option_d, correct_option) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (aid, f"Question {idx} prompt?", "Opt A", "Opt B", "Opt C", "Opt D", correct),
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

    # ---------- Tests 1–30 ----------
    def test_01_employee_assessment_listing_is_scoped_to_ownership(self):
        c_mine = self.make_course("My Safety Course")
        self.make_assessment(c_mine, "My Safety Quiz")
        self.make_enrollment(self.emp_id, c_mine, "learning_completed")

        c_other = self.make_course("Other Course")
        self.make_assessment(c_other, "Other Secret Quiz")
        self.make_enrollment(self.other_id, c_other, "learning_completed")

        self.as_employee()
        body = self.get("/employee/assessments")
        self.assertIn("My Safety Course", body)
        self.assertIn("My Safety Quiz", body)
        self.assertNotIn("Other Course", body)
        self.assertNotIn("Other Secret Quiz", body)

    def test_02_assessment_get_does_not_modify_database(self):
        cid = self.make_course()
        self.make_assessment(cid)
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        resp = self.client.get(f"/employee/assessment/{eid}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (eid,))["status"], "learning_completed")

    def test_03_assessment_unavailable_before_learning_completion(self):
        cid = self.make_course()
        self.make_assessment(cid)
        self.as_employee()
        for status in ("not_started", "in_progress"):
            with self.subTest(status=status):
                eid = self.make_enrollment(self.emp_id, cid, status)
                resp = self.client.get(f"/employee/assessment/{eid}")
                self.assertEqual(resp.status_code, 302)
                self.assertTrue(resp.headers["Location"].endswith(f"/employee/courses/{eid}"))
                self.sql("DELETE FROM enrollments WHERE id = ?", (eid,))

    def test_04_cannot_access_or_submit_another_employees_assessment(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, answers=("A", "B"))
        other_eid = self.make_enrollment(self.other_id, cid, "learning_completed")

        self.as_employee()
        self.assertEqual(self.client.get(f"/employee/assessment/{other_eid}").status_code, 404)
        resp = self.post(f"/employee/assessment/{other_eid}", {
            f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B",
        })
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_05_correct_answers_not_exposed_in_rendered_assessment(self):
        cid = self.make_course()
        self.make_assessment(cid, answers=("C", "D"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        body = self.get(f"/employee/assessment/{eid}")
        self.assertNotIn("correct_option", body)
        self.assertNotIn("data-correct", body)

    def test_06_complete_valid_answers_graded_correctly(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B", "C", "D", "A"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        # 3 out of 5 = 60.0%
        resp = self.post(f"/employee/assessment/{eid}", {
            f"answer_{qids[0]}": "A",
            f"answer_{qids[1]}": "B",
            f"answer_{qids[2]}": "C",
            f"answer_{qids[3]}": "A",  # wrong
            f"answer_{qids[4]}": "B",  # wrong
        })
        self.assertEqual(resp.status_code, 302)
        res = self.row("SELECT * FROM results WHERE enrollment_id = ?", (eid,))
        self.assertEqual(res["correct_answers"], 3)
        self.assertEqual(res["total_questions"], 5)
        self.assertAlmostEqual(res["score"], 60.0)
        self.assertEqual(res["passed"], 0)

    def test_07_failed_results_are_persisted(self):
        cid = self.make_course()
        aid, qids = self.make_assessment(cid, passing=80, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "A"})
        res = self.row("SELECT * FROM results WHERE enrollment_id = ?", (eid,))
        self.assertIsNotNone(res)
        self.assertEqual((res["assessment_id"], res["passed"]), (aid, 0))

    def test_08_failed_attempts_preserve_learning_completed_status(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=80, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "D", f"answer_{qids[1]}": "D"})
        enr = self.row("SELECT status, completed_at FROM enrollments WHERE id = ?", (eid,))
        self.assertEqual(enr["status"], "learning_completed")
        self.assertIsNone(enr["completed_at"])

    def test_09_failed_attempts_can_be_retried(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        # Attempt 1: fail (50%)
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "A"})
        # Attendance page still accessible for retry
        self.assertEqual(self.client.get(f"/employee/assessment/{eid}").status_code, 200)
        # Attempt 2: pass (100%)
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 2)
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (eid,))["status"], "completed")

    def test_10_passing_results_are_persisted(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B", "C", "D", "A"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {
            f"answer_{qids[0]}": "A",
            f"answer_{qids[1]}": "B",
            f"answer_{qids[2]}": "C",
            f"answer_{qids[3]}": "D",
            f"answer_{qids[4]}": "B",  # 4/5 = 80%
        })
        res = self.row("SELECT * FROM results WHERE enrollment_id = ?", (eid,))
        self.assertEqual((res["correct_answers"], res["total_questions"], res["passed"]), (4, 5, 1))
        self.assertAlmostEqual(res["score"], 80.0)

    def test_11_passing_changes_enrollment_status_to_completed(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=50, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (eid,))["status"], "completed")

    def test_12_completed_at_recorded_in_utc(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        stamp = self.row("SELECT completed_at FROM enrollments WHERE id = ?", (eid,))["completed_at"]
        self.assertIsNotNone(stamp)
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_13_existing_completed_at_is_preserved(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")
        self.sql("UPDATE enrollments SET completed_at = '2025-05-01 10:20:30' WHERE id = ?", (eid,))

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        stamp = self.row("SELECT completed_at FROM enrollments WHERE id = ?", (eid,))["completed_at"]
        self.assertEqual(stamp, "2025-05-01 10:20:30")

    def test_14_duplicate_passing_submissions_are_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        second = self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        self.assertEqual(second.status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 1)

    def test_15_missing_answers_are_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        resp = self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_16_invalid_options_are_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        for bad in ("E", "1", "", "true"):
            with self.subTest(bad=bad):
                resp = self.post(f"/employee/assessment/{eid}", {
                    f"answer_{qids[0]}": "A", f"answer_{qids[1]}": bad,
                })
                self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_17_unexpected_question_ids_are_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        resp = self.post(f"/employee/assessment/{eid}", {
            f"answer_{qids[0]}": "A",
            "answer_999999": "B",
        })
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_18_duplicate_answer_values_are_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        token = self.token(self.client, f"/employee/assessment/{eid}")
        resp = self.client.post(f"/employee/assessment/{eid}", data={
            "csrf_token": token,
            f"answer_{qids[0]}": ["A", "B"],
        })
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_19_empty_assessments_cannot_be_submitted(self):
        cid = self.make_course()
        self.make_assessment(cid, answers=())
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.assertEqual(self.client.get(f"/employee/assessment/{eid}").status_code, 302)
        self.assertEqual(self.post(f"/employee/assessment/{eid}", {}).status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_20_client_supplied_score_or_passing_status_ignored(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=80, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        # Submit wrong answers while forging score/passed/user_id/assessment_id
        self.post(f"/employee/assessment/{eid}", {
            f"answer_{qids[0]}": "D",
            f"answer_{qids[1]}": "D",
            "score": "100",
            "passed": "1",
            "total_questions": "1",
            "correct_answers": "1",
            "user_id": str(self.other_id),
        })
        res = self.row("SELECT * FROM results WHERE enrollment_id = ?", (eid,))
        self.assertEqual((res["correct_answers"], res["total_questions"], res["passed"]), (0, 2, 0))
        self.assertAlmostEqual(res["score"], 0.0)

    def test_21_employee_result_history_is_ownership_scoped(self):
        c1 = self.make_course("My Graded Course")
        _, q1 = self.make_assessment(c1, answers=("A",))
        e1 = self.make_enrollment(self.emp_id, c1, "learning_completed")

        c2 = self.make_course("Other Graded Course")
        a2, _ = self.make_assessment(c2, answers=("A",))
        e2 = self.make_enrollment(self.other_id, c2, "completed")
        self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (e2, a2),
        )

        self.as_employee()
        self.post(f"/employee/assessment/{e1}", {f"answer_{q1[0]}": "A"})
        body = self.get("/employee/results")
        self.assertIn("My Graded Course", body)
        self.assertNotIn("Other Graded Course", body)

    def test_22_another_employees_result_details_return_404(self):
        c_other = self.make_course("Confidential Course")
        a_other, _ = self.make_assessment(c_other, answers=("A",))
        e_other = self.make_enrollment(self.other_id, c_other, "completed")
        other_rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed) VALUES (?, ?, 1, 1, 100.0, 1)",
            (e_other, a_other),
        )

        self.as_employee()
        self.assertEqual(self.client.get(f"/employee/results/{other_rid}").status_code, 404)

    def test_23_administrator_results_displayed_correctly(self):
        cid = self.make_course("Admin Visible Course")
        _, qids = self.make_assessment(cid, passing=70, answers=("A", "B"))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        self.as_admin()
        body = self.get("/admin/results", self.admin_client)
        self.assertIn("Test Employee", body)
        self.assertIn("Admin Visible Course", body)
        self.assertIn("100.0%", body)
        self.assertIn("2 / 2", body)

    def test_24_employees_cannot_access_administrator_results(self):
        self.as_employee()
        self.assertEqual(self.client.get("/admin/results").status_code, 403)

    def test_25_assessment_configuration_locks_after_learning_completed(self):
        cid = self.make_course()
        aid, _ = self.make_assessment(cid, title="Original Title", passing=70)
        self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_admin()
        self.post(
            f"/admin/assessments/{cid}",
            {"title": "Tampered Title", "passing_score": "10"},
            client=self.admin_client,
            token_url="/admin/dashboard",
        )
        assessment = self.row("SELECT * FROM assessments WHERE id = ?", (aid,))
        self.assertEqual((assessment["title"], assessment["passing_score"]), ("Original Title", 70))
        self.assertIn("Locked", self.get("/admin/assessments", self.admin_client))
        self.assertIn("Locked", self.get(f"/admin/assessments/{cid}", self.admin_client))

    def test_26_question_add_edit_delete_blocked_after_locking(self):
        cid = self.make_course()
        aid, qids = self.make_assessment(cid, answers=("A", "B"))
        self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_admin()
        q_payload = {
            "question_text": "New Question?",
            "option_a": "1", "option_b": "2", "option_c": "3", "option_d": "4",
            "correct_option": "A",
        }
        self.post(f"/admin/assessments/{cid}/questions/add", q_payload, client=self.admin_client, token_url="/admin/dashboard")
        self.post(f"/admin/questions/{qids[0]}/edit", q_payload, client=self.admin_client, token_url="/admin/dashboard")
        self.post(f"/admin/questions/{qids[0]}/delete", {}, client=self.admin_client, token_url="/admin/dashboard")

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions WHERE assessment_id = ?", (aid,)), 2)
        self.assertEqual(self.row("SELECT question_text FROM questions WHERE id = ?", (qids[0],))["question_text"], "Question 1 prompt?")

    def test_27_missing_csrf_tokens_are_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        resp = self.client.post(f"/employee/assessment/{eid}", data={f"answer_{qids[0]}": "A"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 0)

    def test_28_simulated_enrollment_update_failure_rolls_back_result(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        with patch.object(
            assessment_service,
            "_complete_enrollment",
            side_effect=sqlite3.IntegrityError("Simulated update failure"),
        ):
            resp = self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})
            self.assertEqual(resp.status_code, 302)

        # Result insertion must have been rolled back along with enrollment update.
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 0)
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (eid,))["status"], "learning_completed")

    def test_29_repeated_successful_submissions_do_not_create_duplicate_passing_results(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        for _ in range(3):
            self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"})

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ? AND passed = 1", (eid,)), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 1)

    def test_30_passing_certificate_enabled_course_issues_certificate(self):
        cid = self.make_course(cert=1, validity=365)
        _, qids = self.make_assessment(cid, passing=50, answers=("A",))
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")

        self.as_employee()
        resp = self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A"}, token_url="/employee/dashboard")
        follow = self.client.get(resp.headers["Location"]).get_data(as_text=True)
        self.assertIn("certificate issued", follow)
        self.assertNotIn("certificate issuance pending", follow)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)


if __name__ == "__main__":
    unittest.main()