"""Administrator module tests (isolated temporary database, CSRF enabled).

Run:  python -m unittest tests.test_admin -v
instance/elcms.db is never written; the module checks it is unchanged.
"""
import os
import re
import shutil
import tempfile
import unittest
from datetime import date, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

import database
from app import create_app

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB = os.path.join(PROJECT_ROOT, "instance", "elcms.db")

ADMIN_EMAIL, ADMIN_PW = "admin@test.local", "AdminPass#123"
EMP_EMAIL, EMP_PW = "emp@test.local", "EmployeePass#123"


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


class AdminTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_admin_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.assertNotEqual(os.path.abspath(db_path), os.path.abspath(REAL_DB))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-only-secret",
                               "DATABASE": db_path})
        with self.app.app_context():
            database.init_db()
        self.admin_id = self.make_user("Test Admin", ADMIN_EMAIL, ADMIN_PW, "admin", "Administration")
        self.emp_id = self.make_user("Test Employee", EMP_EMAIL, EMP_PW, "employee", "Engineering")
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---------- database helpers ----------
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
            (name, email, generate_password_hash(password), role, dept))

    def make_course(self, title="Safety 101", category="compliance", cert=1, validity=365):
        return self.sql(
            "INSERT INTO courses (title, description, content, category, "
            "certificate_enabled, validity_days, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, "Description", "Original content", category, cert, validity, self.admin_id))

    def make_assessment(self, course_id, questions=2, passing=70):
        aid = self.sql("INSERT INTO assessments (course_id, title, passing_score) "
                       "VALUES (?, ?, ?)", (course_id, "Assessment", passing))
        qids = [self.sql(
            "INSERT INTO questions (assessment_id, question_text, option_a, option_b, "
            "option_c, option_d, correct_option) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (aid, f"Question {i + 1}?", "a", "b", "c", "d", "A")) for i in range(questions)]
        return aid, qids

    def make_enrollment(self, user_id, course_id, status="not_started", due=None):
        return self.sql("INSERT INTO enrollments (user_id, course_id, status, due_date) "
                        "VALUES (?, ?, ?, ?)", (user_id, course_id, status, due))

    # ---------- HTTP helpers ----------
    def token(self, url="/login"):
        html = self.client.get(url).get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match, "no CSRF token on " + url)
        return match.group(1)

    def login(self, email, password):
        return self.client.post("/login", data={
            "email": email, "password": password, "csrf_token": self.token("/login")})

    def login_admin(self):
        self.assertEqual(self.login(ADMIN_EMAIL, ADMIN_PW).status_code, 302)

    def login_employee(self):
        self.assertEqual(self.login(EMP_EMAIL, EMP_PW).status_code, 302)

    def post(self, url, data=None, token_url="/admin/dashboard"):
        data = dict(data or {})
        data["csrf_token"] = self.token(token_url)
        return self.client.post(url, data=data)

    def stat(self, body, name):
        match = re.search(r'data-stat="%s">([^<]*)<' % name, body)
        self.assertIsNotNone(match, name)
        return match.group(1).strip()

    def employee_form(self, **overrides):
        data = {"name": "Emma Wilson", "email": "emma@example.com",
                "department": "Operations", "password": "Demo@12345",
                "confirm_password": "Demo@12345"}
        data.update(overrides)
        return data

    def course_form(self, **overrides):
        data = {"title": "Workplace Safety", "description": "Stay safe.",
                "content": "Training text.", "category": "compliance",
                "certificate_enabled": "1", "validity_days": "365"}
        data.update(overrides)
        return data

    def question_form(self, **overrides):
        data = {"question_text": "What?", "option_a": "A1", "option_b": "B1",
                "option_c": "C1", "option_d": "D1", "correct_option": "B"}
        data.update(overrides)
        return data

    # ---------- dashboard ----------
    def test_01_dashboard_statistics_are_correct(self):
        emp2 = self.make_user("Second Employee", "emp2@test.local", "Password#123")
        comp = self.make_course("Comp", "compliance", 1, 365)
        skill = self.make_course("Skill", "skill", 0, None)
        self.make_enrollment(self.emp_id, comp, "completed")
        self.make_enrollment(self.emp_id, skill)
        self.make_enrollment(emp2, comp, "in_progress")
        self.login_admin()
        body = self.client.get("/admin/dashboard").get_data(as_text=True)
        expected = {"employees": "2", "courses": "2", "compliance": "1", "skill": "1",
                    "assignments": "3", "completed": "1", "completion_pct": "33.3%"}
        for name, value in expected.items():
            self.assertEqual(self.stat(body, name), value, name)

    def test_02_dashboard_handles_zero_enrollments(self):
        self.login_admin()
        body = self.client.get("/admin/dashboard").get_data(as_text=True)
        self.assertEqual(self.stat(body, "completion_pct"), "0.0%")
        self.assertEqual(self.stat(body, "assignments"), "0")
        self.assertIn("No training has been assigned yet", body)

    # ---------- access control ----------
    def test_03_employee_denied_admin_pages(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid)
        self.login_employee()
        urls = ["/admin/dashboard", "/admin/employees", "/admin/employees/add",
                f"/admin/employees/{self.emp_id}/edit", "/admin/courses",
                "/admin/courses/add", f"/admin/courses/{cid}",
                f"/admin/courses/{cid}/edit", "/admin/assessments",
                f"/admin/assessments/{cid}", f"/admin/questions/{qids[0]}/edit",
                "/admin/assignments"]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_04_employee_denied_admin_posts(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid)
        self.login_employee()
        urls = ["/admin/employees/add", f"/admin/employees/{self.emp_id}/edit",
                "/admin/courses/add", f"/admin/courses/{cid}/edit",
                f"/admin/assessments/{cid}", f"/admin/assessments/{cid}/questions/add",
                f"/admin/questions/{qids[0]}/edit", f"/admin/questions/{qids[0]}/delete",
                "/admin/assignments"]
        for url in urls:
            with self.subTest(url=url):
                response = self.post(url, self.employee_form(), "/employee/dashboard")
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions"), 2)

    def test_05_unauthenticated_users_are_redirected(self):
        for url in ("/admin/employees", "/admin/courses", "/admin/assessments",
                    "/admin/assignments", "/admin/employees/add"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.headers["Location"].endswith("/login"))
        response = self.post("/admin/employees/add", self.employee_form(), "/login")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 2)

    # ---------- employees ----------
    def test_06_create_employee(self):
        self.login_admin()
        response = self.post("/admin/employees/add",
                             self.employee_form(email="  EMMA@Example.com ", role="admin"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/admin/employees"))
        user = self.row("SELECT * FROM users WHERE email = ?", ("emma@example.com",))
        self.assertIsNotNone(user)
        self.assertEqual(user["role"], "employee")      # form role ignored
        self.assertEqual(user["department"], "Operations")

    def test_07_duplicate_email_rejected(self):
        self.login_admin()
        for email in (EMP_EMAIL, EMP_EMAIL.upper(), ADMIN_EMAIL):
            with self.subTest(email=email):
                response = self.post("/admin/employees/add", self.employee_form(email=email))
                self.assertEqual(response.status_code, 400)
                self.assertIn("already in use", response.get_data(as_text=True))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 2)

    def test_08_password_is_stored_as_hash(self):
        self.login_admin()
        self.post("/admin/employees/add", self.employee_form())
        stored = self.row("SELECT password_hash FROM users WHERE email = ?",
                          ("emma@example.com",))["password_hash"]
        self.assertNotEqual(stored, "Demo@12345")
        self.assertNotIn("Demo@12345", stored)
        self.assertTrue(check_password_hash(stored, "Demo@12345"))

    def test_09_invalid_employee_input_rejected(self):
        self.login_admin()
        bad_inputs = [
            {"name": ""}, {"name": "x" * 101}, {"email": ""},
            {"email": "not-an-email"}, {"email": "a" * 250 + "@x.com"},
            {"department": ""}, {"password": "short", "confirm_password": "short"},
            {"password": "Demo@12345", "confirm_password": "Different@1"},
            {"password": "p" * 129, "confirm_password": "p" * 129},
        ]
        for override in bad_inputs:
            with self.subTest(override=list(override)):
                response = self.post("/admin/employees/add", self.employee_form(**override))
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 2)

    def test_10_edit_employee_keeps_password_when_blank(self):
        before = self.row("SELECT password_hash FROM users WHERE id = ?", (self.emp_id,))
        self.login_admin()
        response = self.post(f"/admin/employees/{self.emp_id}/edit", {
            "name": "Renamed Employee", "email": "renamed@test.local",
            "department": "Legal", "password": "", "confirm_password": ""})
        self.assertEqual(response.status_code, 302)
        after = self.row("SELECT * FROM users WHERE id = ?", (self.emp_id,))
        self.assertEqual((after["name"], after["email"], after["department"]),
                         ("Renamed Employee", "renamed@test.local", "Legal"))
        self.assertEqual(after["password_hash"], before["password_hash"])
        self.assertEqual(after["role"], "employee")

    def test_11_edit_employee_can_replace_password(self):
        self.login_admin()
        response = self.post(f"/admin/employees/{self.emp_id}/edit", {
            "name": "Test Employee", "email": EMP_EMAIL, "department": "Engineering",
            "password": "BrandNew#123", "confirm_password": "BrandNew#123"})
        self.assertEqual(response.status_code, 302)
        stored = self.row("SELECT password_hash FROM users WHERE id = ?",
                          (self.emp_id,))["password_hash"]
        self.assertTrue(check_password_hash(stored, "BrandNew#123"))

    def test_12_edit_rejects_duplicate_email(self):
        other = self.make_user("Other", "other@test.local", "Password#123")
        self.login_admin()
        response = self.post(f"/admin/employees/{other}/edit", {
            "name": "Other", "email": EMP_EMAIL, "department": "Ops"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.row("SELECT email FROM users WHERE id = ?", (other,))["email"],
                         "other@test.local")

    def test_13_admin_and_missing_ids_return_404(self):
        self.login_admin()
        for target in (self.admin_id, 9999):
            with self.subTest(target=target):
                self.assertEqual(self.client.get(f"/admin/employees/{target}/edit").status_code, 404)
                response = self.post(f"/admin/employees/{target}/edit", {
                    "name": "Hacked", "email": "hacked@test.local", "department": "X"})
                self.assertEqual(response.status_code, 404)
        self.assertEqual(self.row("SELECT name FROM users WHERE id = ?",
                                  (self.admin_id,))["name"], "Test Admin")

    def test_14_listing_excludes_admins_and_supports_search(self):
        self.make_user("Zed Quinn", "zed@test.local", "Password#123", "employee", "Legal")
        self.login_admin()
        body = self.client.get("/admin/employees").get_data(as_text=True)
        self.assertIn(EMP_EMAIL, body)
        self.assertIn("zed@test.local", body)
        self.assertNotIn(ADMIN_EMAIL, body)
        found = self.client.get("/admin/employees?q=legal").get_data(as_text=True)
        self.assertIn("zed@test.local", found)
        self.assertNotIn(EMP_EMAIL, found)
        self.assertIn("No employees match",
                      self.client.get("/admin/employees?q=zzzz").get_data(as_text=True))

    # ---------- courses ----------
    def test_15_create_course(self):
        self.login_admin()
        response = self.post("/admin/courses/add", self.course_form())
        self.assertEqual(response.status_code, 302)
        course = self.row("SELECT * FROM courses WHERE title = ?", ("Workplace Safety",))
        self.assertEqual((course["category"], course["certificate_enabled"],
                          course["validity_days"], course["created_by"]),
                         ("compliance", 1, 365, self.admin_id))

    def test_16_invalid_course_category_and_validity_rejected(self):
        self.login_admin()
        bad_inputs = [{"category": "other"}, {"certificate_enabled": "2"},
                      {"validity_days": "0"}, {"validity_days": "3651"},
                      {"validity_days": "abc"}, {"validity_days": "-5"},
                      {"title": ""}, {"description": ""}, {"content": ""}]
        for override in bad_inputs:
            with self.subTest(override=override):
                response = self.post("/admin/courses/add", self.course_form(**override))
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM courses"), 0)

    def test_17_duplicate_course_title_rejected_case_insensitively(self):
        self.make_course("Workplace Safety")
        self.login_admin()
        response = self.post("/admin/courses/add", self.course_form(title="WORKPLACE safety"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("already exists", response.get_data(as_text=True))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM courses"), 1)

    def test_18_validity_rules_follow_certificate_setting(self):
        self.login_admin()
        rejected = self.post("/admin/courses/add", self.course_form(
            title="No cert", certificate_enabled="0", validity_days="365"))
        self.assertEqual(rejected.status_code, 400)
        ok_no_cert = self.post("/admin/courses/add", self.course_form(
            title="Skill course", category="skill", certificate_enabled="0", validity_days=""))
        self.assertEqual(ok_no_cert.status_code, 302)
        ok_forever = self.post("/admin/courses/add", self.course_form(
            title="Forever cert", validity_days=""))
        self.assertEqual(ok_forever.status_code, 302)
        self.assertIsNone(self.row("SELECT validity_days FROM courses WHERE title = ?",
                                   ("Skill course",))["validity_days"])
        self.assertIsNone(self.row("SELECT validity_days FROM courses WHERE title = ?",
                                   ("Forever cert",))["validity_days"])

    def test_19_course_is_locked_after_completed_enrollment(self):
        cid = self.make_course("Locked", "compliance", 1, 365)
        self.make_enrollment(self.emp_id, cid, "completed")
        self.login_admin()
        response = self.post(f"/admin/courses/{cid}/edit", self.course_form(
            title="Locked Renamed", content="New content", category="skill",
            certificate_enabled="0", validity_days=""))
        self.assertEqual(response.status_code, 302)
        course = self.row("SELECT * FROM courses WHERE id = ?", (cid,))
        self.assertEqual(course["title"], "Locked Renamed")      # still editable
        self.assertEqual(course["category"], "compliance")       # locked
        self.assertEqual(course["content"], "Original content")  # locked
        self.assertEqual((course["certificate_enabled"], course["validity_days"]), (1, 365))

    def test_20_course_readiness_is_displayed(self):
        cid = self.make_course("Cert course", "compliance", 1, 365)
        self.login_admin()
        page = f"/admin/courses/{cid}"
        self.assertIn("Not ready for assignment", self.client.get(page).get_data(as_text=True))
        aid, _ = self.make_assessment(cid, questions=0)
        self.assertIn("Not ready for assignment", self.client.get(page).get_data(as_text=True))
        self.sql("INSERT INTO questions (assessment_id, question_text, option_a, option_b, "
                 "option_c, option_d, correct_option) VALUES (?, 'Q?', 'a', 'b', 'c', 'd', 'A')",
                 (aid,))
        body = self.client.get(page).get_data(as_text=True)
        self.assertIn("Ready for assignment", body)
        self.assertNotIn("Not ready for assignment", body)

    # ---------- assessments ----------
    def test_21_create_assessment(self):
        cid = self.make_course()
        self.login_admin()
        response = self.post(f"/admin/assessments/{cid}",
                             {"title": "Safety Assessment", "passing_score": "80"})
        self.assertEqual(response.status_code, 302)
        row = self.row("SELECT * FROM assessments WHERE course_id = ?", (cid,))
        self.assertEqual((row["title"], row["passing_score"]), ("Safety Assessment", 80))
        # Editing settings afterwards
        self.post(f"/admin/assessments/{cid}", {"title": "Renamed", "passing_score": "90"})
        row = self.row("SELECT * FROM assessments WHERE course_id = ?", (cid,))
        self.assertEqual((row["title"], row["passing_score"]), ("Renamed", 90))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM assessments"), 1)
        self.assertEqual(self.client.get("/admin/assessments/9999").status_code, 404)

    def test_22_invalid_passing_score_rejected(self):
        cid = self.make_course()
        self.login_admin()
        for score in ("0", "101", "abc", "", "70.5"):
            with self.subTest(score=score):
                response = self.post(f"/admin/assessments/{cid}",
                                     {"title": "T", "passing_score": score})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM assessments"), 0)

    def test_23_add_and_edit_questions(self):
        cid = self.make_course()
        aid, _ = self.make_assessment(cid, questions=0)
        self.login_admin()
        for _ in range(2):
            response = self.post(f"/admin/assessments/{cid}/questions/add", self.question_form())
            self.assertEqual(response.status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions WHERE assessment_id = ?", (aid,)), 2)
        qid = self.scalar("SELECT MIN(id) FROM questions")
        self.assertEqual(self.client.get(f"/admin/questions/{qid}/edit").status_code, 200)
        response = self.post(f"/admin/questions/{qid}/edit",
                             self.question_form(question_text="Edited?", correct_option="d"))
        self.assertEqual(response.status_code, 302)
        row = self.row("SELECT * FROM questions WHERE id = ?", (qid,))
        self.assertEqual((row["question_text"], row["correct_option"]), ("Edited?", "D"))

    def test_24_invalid_question_input_rejected(self):
        cid = self.make_course()
        _, qids = self.make_assessment(cid, questions=1)
        self.login_admin()
        for override in ({"correct_option": "E"}, {"correct_option": ""},
                         {"option_c": ""}, {"question_text": ""}):
            with self.subTest(override=override):
                add = self.post(f"/admin/assessments/{cid}/questions/add",
                                self.question_form(**override))
                self.assertEqual(add.status_code, 400)
                edit = self.post(f"/admin/questions/{qids[0]}/edit",
                                 self.question_form(**override))
                self.assertEqual(edit.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions"), 1)
        self.assertEqual(self.row("SELECT correct_option FROM questions")["correct_option"], "A")

    def test_25_new_assessment_blocked_when_course_has_enrollments(self):
        cid = self.make_course("Skill", "skill", 0, None)
        self.make_enrollment(self.emp_id, cid)
        self.login_admin()
        response = self.post(f"/admin/assessments/{cid}",
                             {"title": "Late", "passing_score": "70"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM assessments"), 0)

    def test_26_question_delete_rules(self):
        busy = self.make_course("Busy")
        _, busy_q = self.make_assessment(busy, questions=2)
        self.make_enrollment(self.emp_id, busy)
        free = self.make_course("Free")
        _, free_q = self.make_assessment(free, questions=1)
        self.login_admin()
        # GET must not delete
        self.assertEqual(self.client.get(f"/admin/questions/{busy_q[0]}/delete").status_code, 405)
        self.post(f"/admin/questions/{busy_q[0]}/delete")          # allowed: 2 -> 1
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions"), 2)
        self.post(f"/admin/questions/{busy_q[1]}/delete")          # final + enrollments: blocked
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions WHERE id = ?", (busy_q[1],)), 1)
        self.post(f"/admin/questions/{free_q[0]}/delete")          # final but no enrollments
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions WHERE id = ?", (free_q[0],)), 0)
        self.assertEqual(self.post("/admin/questions/9999/delete").status_code, 404)

    # ---------- assignments ----------
    def ready_course(self, title="Ready course"):
        cid = self.make_course(title)
        self.make_assessment(cid, questions=1)
        return cid

    def test_27_create_assignment(self):
        cid = self.ready_course()
        due = (date.today() + timedelta(days=30)).isoformat()
        self.login_admin()
        response = self.post("/admin/assignments", {
            "employee_id": str(self.emp_id), "course_id": str(cid), "due_date": due})
        self.assertEqual(response.status_code, 302)
        row = self.row("SELECT * FROM enrollments WHERE user_id = ? AND course_id = ?",
                       (self.emp_id, cid))
        self.assertEqual((row["status"], row["due_date"]), ("not_started", due))

    def test_28_duplicate_assignment_rejected_and_progress_kept(self):
        cid = self.ready_course()
        self.login_admin()
        data = {"employee_id": str(self.emp_id), "course_id": str(cid), "due_date": ""}
        self.assertEqual(self.post("/admin/assignments", data).status_code, 302)
        self.sql("UPDATE enrollments SET status = 'in_progress'")
        response = self.post("/admin/assignments", data)
        self.assertEqual(response.status_code, 400)
        self.assertIn("already assigned", response.get_data(as_text=True))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 1)
        self.assertEqual(self.row("SELECT status FROM enrollments")["status"], "in_progress")

    def test_29_invalid_employee_or_course_rejected(self):
        cid = self.ready_course()
        self.login_admin()
        bad_inputs = [
            {"employee_id": str(self.admin_id), "course_id": str(cid)},   # an administrator
            {"employee_id": "99999", "course_id": str(cid)},
            {"employee_id": "abc", "course_id": str(cid)},
            {"employee_id": "", "course_id": str(cid)},
            {"employee_id": str(self.emp_id), "course_id": "99999"},
            {"employee_id": str(self.emp_id), "course_id": ""},
        ]
        for data in bad_inputs:
            with self.subTest(data=data):
                self.assertEqual(self.post("/admin/assignments", data).status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 0)

    def test_30_assignment_readiness_rules(self):
        cert_no_assessment = self.make_course("Cert none", "compliance", 1, 365)
        cert_empty = self.make_course("Cert empty", "compliance", 1, 365)
        self.make_assessment(cert_empty, questions=0)
        skill_empty = self.make_course("Skill empty", "skill", 0, None)
        self.make_assessment(skill_empty, questions=0)
        skill_none = self.make_course("Skill none", "skill", 0, None)
        self.login_admin()
        for cid in (cert_no_assessment, cert_empty, skill_empty):
            with self.subTest(course=cid):
                response = self.post("/admin/assignments", {
                    "employee_id": str(self.emp_id), "course_id": str(cid)})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 0)
        ok = self.post("/admin/assignments", {
            "employee_id": str(self.emp_id), "course_id": str(skill_none)})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 1)

    def test_31_deadline_validation(self):
        cid = self.ready_course()
        self.login_admin()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        for bad in (yesterday, "2026-13-45", "tomorrow", "12/31/2030"):
            with self.subTest(due=bad):
                response = self.post("/admin/assignments", {
                    "employee_id": str(self.emp_id), "course_id": str(cid), "due_date": bad})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 0)
        today = date.today().isoformat()
        ok = self.post("/admin/assignments", {
            "employee_id": str(self.emp_id), "course_id": str(cid), "due_date": today})
        self.assertEqual(ok.status_code, 302)

    def test_32_filters_and_overdue_marking(self):
        c1, c2 = self.make_course("One"), self.make_course("Two")
        other = self.make_user("Other", "other@test.local", "Password#123")
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        future = (date.today() + timedelta(days=10)).isoformat()
        overdue = self.make_enrollment(self.emp_id, c1, "in_progress", yesterday)
        upcoming = self.make_enrollment(self.emp_id, c2, "not_started", future)
        finished = self.make_enrollment(other, c1, "completed", yesterday)
        self.login_admin()

        def ids(query):
            body = self.client.get("/admin/assignments" + query).get_data(as_text=True)
            return {int(i) for i in re.findall(r'data-assignment-id="(\d+)"', body)}

        self.assertEqual(ids(""), {overdue, upcoming, finished})
        self.assertEqual(ids("?status=overdue"), {overdue})     # completed is never overdue
        self.assertEqual(ids("?status=completed"), {finished})
        self.assertEqual(ids(f"?employee={other}"), {finished})
        self.assertEqual(ids(f"?course={c2}"), {upcoming})

    def test_33_modifications_blocked_after_results_exist(self):
        cid = self.make_course()
        aid, qids = self.make_assessment(cid, questions=2)
        enrollment = self.make_enrollment(self.emp_id, cid, "learning_completed")
        self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
                 "total_questions, score, passed) VALUES (?, ?, 1, 2, 50.0, 0)",
                 (enrollment, aid))
        self.login_admin()
        self.post(f"/admin/assessments/{cid}", {"title": "Changed", "passing_score": "99"})
        self.post(f"/admin/assessments/{cid}/questions/add", self.question_form())
        self.post(f"/admin/questions/{qids[0]}/edit", self.question_form(question_text="Changed?"))
        self.post(f"/admin/questions/{qids[0]}/delete")
        assessment = self.row("SELECT * FROM assessments WHERE id = ?", (aid,))
        self.assertEqual((assessment["title"], assessment["passing_score"]), ("Assessment", 70))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM questions"), 2)
        self.assertEqual(self.row("SELECT question_text FROM questions WHERE id = ?",
                                  (qids[0],))["question_text"], "Question 1?")

    # ---------- security regression ----------
    def test_34_csrf_protection_still_enforced(self):
        cid = self.ready_course()
        self.login_admin()
        for url, data in [("/admin/employees/add", self.employee_form()),
                          ("/admin/courses/add", self.course_form()),
                          ("/admin/assignments", {"employee_id": str(self.emp_id),
                                                  "course_id": str(cid)})]:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, data=data).status_code, 400)
                bad = dict(data, csrf_token="forged")
                self.assertEqual(self.client.post(url, data=bad).status_code, 400)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM users"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 0)
        self.assertEqual(self.client.post("/login", data={
            "email": ADMIN_EMAIL, "password": ADMIN_PW}).status_code, 400)

    def test_35_password_hashes_never_rendered(self):
        self.login_admin()
        for url in ("/admin/employees", f"/admin/employees/{self.emp_id}/edit",
                    "/admin/dashboard", "/admin/assignments"):
            with self.subTest(url=url):
                body = self.client.get(url).get_data(as_text=True)
                self.assertNotIn("scrypt:", body)
                self.assertNotIn("pbkdf2:", body)
                self.assertNotIn("password_hash", body)


if __name__ == "__main__":
    unittest.main()