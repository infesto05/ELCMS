"""Employee learning module tests (temporary database, CSRF enabled).

Run everything:  python -m unittest discover -s tests -v
Run this file:   python -m unittest tests.test_employee -v
instance/elcms.db is never written; the module checks it is unchanged.
"""
import os
import re
import shutil
import tempfile
import unittest
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

import database
from app import create_app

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


class EmployeeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_emp_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.assertNotEqual(os.path.abspath(db_path), os.path.abspath(REAL_DB))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test-only-secret",
                               "DATABASE": db_path})
        with self.app.app_context():
            database.init_db()
        self.admin_id = self.make_user("Test Admin", ADMIN_EMAIL, ADMIN_PW, "admin")
        self.emp_id = self.make_user("Test Employee", EMP_EMAIL, EMP_PW)
        self.other_id = self.make_user("Other Employee", OTHER_EMAIL, OTHER_PW)
        self.client = self.app.test_client()         # employee (or anonymous)
        self.admin_client = self.app.test_client()   # administrator

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---------- database helpers ----------
    def sql(self, query, params=()):
        with self.app.app_context():
            db = database.get_db()
            cursor = db.execute(query, params)
            db.commit()
            return cursor.lastrowid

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
            (title, "Description", "Original content", category, cert, validity,
             self.admin_id))

    def make_assessment(self, course_id, questions=2, passing=70):
        aid = self.sql("INSERT INTO assessments (course_id, title, passing_score) "
                       "VALUES (?, ?, ?)", (course_id, "Assessment", passing))
        for i in range(questions):
            self.sql(
                "INSERT INTO questions (assessment_id, question_text, option_a, option_b, "
                "option_c, option_d, correct_option) VALUES (?, ?, 'a', 'b', 'c', 'd', 'A')",
                (aid, f"Question {i + 1}?"))
        return aid

    def plain_course(self, title="Plain course"):
        """Skill course: no certificate, no assessment (completes directly)."""
        return self.make_course(title, "skill", 0, None)

    def quiz_course(self, title="Quiz course"):
        """Compliance course with a certificate and a ready assessment."""
        cid = self.make_course(title, "compliance", 1, 365)
        self.make_assessment(cid, questions=2)
        return cid

    def make_enrollment(self, user_id, course_id, status="not_started", due=None):
        return self.sql("INSERT INTO enrollments (user_id, course_id, status, due_date) "
                        "VALUES (?, ?, ?, ?)", (user_id, course_id, status, due))

    def enrollment(self, eid):
        return self.row("SELECT * FROM enrollments WHERE id = ?", (eid,))

    # ---------- HTTP helpers ----------
    def token(self, client, url):
        html = client.get(url).get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match, "no CSRF token on " + url)
        return match.group(1)

    def login(self, client, email, password):
        return client.post("/login", data={
            "email": email, "password": password,
            "csrf_token": self.token(client, "/login")})

    def as_employee(self):
        self.assertEqual(self.login(self.client, EMP_EMAIL, EMP_PW).status_code, 302)

    def as_admin(self):
        self.assertEqual(self.login(self.admin_client, ADMIN_EMAIL, ADMIN_PW).status_code, 302)

    def post(self, url, data=None, client=None, token_url="/employee/dashboard"):
        client = client or self.client
        data = dict(data or {})
        data["csrf_token"] = self.token(client, token_url)
        return client.post(url, data=data)

    def admin_post(self, url, data):
        return self.post(url, data, client=self.admin_client, token_url="/admin/dashboard")

    def get(self, url, client=None):
        return (client or self.client).get(url).get_data(as_text=True)

    def stat(self, body, name):
        match = re.search(r'data-stat="%s">([^<]*)<' % name, body)
        self.assertIsNotNone(match, name)
        return match.group(1).strip()

    def course_form(self, **overrides):
        data = {"title": "Safety 101", "description": "Description",
                "content": "Original content", "category": "compliance",
                "certificate_enabled": "1", "validity_days": "365"}
        data.update(overrides)
        return data

    @staticmethod
    def days(offset):
        return (date.today() + timedelta(days=offset)).isoformat()

    # ---------- dashboard ----------
    def test_01_dashboard_statistics_are_correct(self):
        c = [self.plain_course(f"Course {i}") for i in range(4)]
        self.make_enrollment(self.emp_id, c[0], "not_started", self.days(10))
        self.make_enrollment(self.emp_id, c[1], "in_progress", self.days(-1))
        self.make_enrollment(self.emp_id, c[2], "learning_completed")
        self.make_enrollment(self.emp_id, c[3], "completed")
        extra = self.plain_course("Someone else's")
        self.make_enrollment(self.other_id, extra, "completed")   # must not count
        self.as_employee()
        body = self.get("/employee/dashboard")
        expected = {"total": "4", "not_started": "1", "in_progress": "1",
                    "learning_completed": "1", "completed": "1",
                    "overdue": "1", "completion_pct": "25.0%"}
        for name, value in expected.items():
            self.assertEqual(self.stat(body, name), value, name)

    def test_02_dashboard_handles_zero_assignments(self):
        self.as_employee()
        body = self.get("/employee/dashboard")
        self.assertEqual(self.stat(body, "total"), "0")
        self.assertEqual(self.stat(body, "completion_pct"), "0.0%")
        self.assertIn("No training has been assigned", body)

    # ---------- My Learning ----------
    def test_03_employee_sees_only_own_courses(self):
        mine, theirs = self.plain_course("My Course"), self.plain_course("Their Course")
        self.make_enrollment(self.emp_id, mine)
        self.make_enrollment(self.other_id, theirs)
        self.as_employee()
        body = self.get("/employee/courses")
        self.assertIn("My Course", body)
        self.assertNotIn("Their Course", body)

    def test_04_category_and_status_filters_work(self):
        skill = self.plain_course("Skill One")
        comp = self.make_course("Comp One", "compliance", 0, None)
        self.make_enrollment(self.emp_id, skill, "not_started")
        self.make_enrollment(self.emp_id, comp, "in_progress")
        self.as_employee()
        body = self.get("/employee/courses?category=skill")
        self.assertIn("Skill One", body); self.assertNotIn("Comp One", body)
        body = self.get("/employee/courses?category=compliance")
        self.assertIn("Comp One", body); self.assertNotIn("Skill One", body)
        body = self.get("/employee/courses?status=in_progress")
        self.assertIn("Comp One", body); self.assertNotIn("Skill One", body)
        body = self.get("/employee/courses?status=not_started")
        self.assertIn("Skill One", body); self.assertNotIn("Comp One", body)
        self.assertIn("No courses match", self.get("/employee/courses?status=overdue"))
        body = self.get("/employee/courses?category=bogus&status=bogus")   # ignored
        self.assertIn("Skill One", body); self.assertIn("Comp One", body)

    # ---------- details and ownership ----------
    def test_05_employee_can_view_own_started_enrollment(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course("Safety 101"), "in_progress")
        self.as_employee()
        response = self.client.get(f"/employee/courses/{eid}")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Safety 101", body)
        self.assertIn("Original content", body)

    def test_06_not_started_hides_content_and_offers_start(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course())
        self.as_employee()
        body = self.get(f"/employee/courses/{eid}")
        self.assertIn("Start Learning", body)
        self.assertNotIn("Original content", body)

    def test_07_cannot_view_another_employees_enrollment(self):
        eid = self.make_enrollment(self.other_id, self.plain_course())
        self.as_employee()
        self.assertEqual(self.client.get(f"/employee/courses/{eid}").status_code, 404)

    def test_08_cannot_start_another_employees_enrollment(self):
        eid = self.make_enrollment(self.other_id, self.plain_course())
        self.as_employee()
        self.assertEqual(self.post(f"/employee/courses/{eid}/start").status_code, 404)
        self.assertEqual(self.enrollment(eid)["status"], "not_started")

    def test_09_cannot_complete_another_employees_enrollment(self):
        eid = self.make_enrollment(self.other_id, self.plain_course(), "in_progress")
        self.as_employee()
        self.assertEqual(self.post(f"/employee/courses/{eid}/complete").status_code, 404)
        self.assertEqual(self.enrollment(eid)["status"], "in_progress")

    def test_10_nonexistent_enrollment_returns_404(self):
        self.as_employee()
        self.assertEqual(self.client.get("/employee/courses/99999").status_code, 404)
        self.assertEqual(self.post("/employee/courses/99999/start").status_code, 404)
        self.assertEqual(self.post("/employee/courses/99999/complete").status_code, 404)

    # ---------- access control ----------
    def test_11_administrator_cannot_access_employee_routes(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course())
        self.as_admin()
        for url in ("/employee/dashboard", "/employee/courses",
                    f"/employee/courses/{eid}"):
            with self.subTest(url=url):
                self.assertEqual(self.admin_client.get(url).status_code, 403)
        response = self.admin_post(f"/employee/courses/{eid}/start", {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.enrollment(eid)["status"], "not_started")

    def test_12_unauthenticated_users_are_redirected(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course())
        for url in ("/employee/dashboard", "/employee/courses",
                    f"/employee/courses/{eid}"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.headers["Location"].endswith("/login"))
        response = self.post(f"/employee/courses/{eid}/start", token_url="/login")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.enrollment(eid)["status"], "not_started")

    # ---------- GET is read-only; start ----------
    def test_13_get_requests_do_not_change_status(self):
        eids = {}
        for status in ("not_started", "in_progress", "learning_completed", "completed"):
            eids[status] = self.make_enrollment(
                self.emp_id, self.plain_course("C-" + status), status)
        self.as_employee()
        for status, eid in eids.items():
            self.client.get(f"/employee/courses/{eid}")
        self.client.get("/employee/courses")
        self.client.get("/employee/dashboard")
        for status, eid in eids.items():
            row = self.enrollment(eid)
            self.assertEqual(row["status"], status)
            self.assertIsNone(row["completed_at"])

    def test_14_start_changes_not_started_to_in_progress(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course())
        self.as_employee()
        response = self.post(f"/employee/courses/{eid}/start")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith(f"/employee/courses/{eid}"))
        row = self.enrollment(eid)
        self.assertEqual(row["status"], "in_progress")
        self.assertIsNone(row["completed_at"])

    def test_15_repeated_start_does_not_reset_progress(self):
        ids = {s: self.make_enrollment(self.emp_id, self.plain_course("S-" + s), s)
               for s in ("in_progress", "learning_completed", "completed")}
        self.sql("UPDATE enrollments SET completed_at = '2020-01-01 00:00:00' "
                 "WHERE id = ?", (ids["completed"],))
        self.as_employee()
        for status, eid in ids.items():
            self.post(f"/employee/courses/{eid}/start")
            self.post(f"/employee/courses/{eid}/start")
            self.assertEqual(self.enrollment(eid)["status"], status)
        self.assertEqual(self.enrollment(ids["completed"])["completed_at"],
                         "2020-01-01 00:00:00")

    def test_16_forged_form_fields_are_ignored(self):
        mine = self.make_enrollment(self.emp_id, self.plain_course("A"))
        theirs = self.make_enrollment(self.other_id, self.plain_course("B"))
        self.as_employee()
        self.post(f"/employee/courses/{mine}/start", {
            "status": "completed", "user_id": str(self.other_id),
            "course_id": "999", "enrollment_id": str(theirs)})
        self.assertEqual(self.enrollment(mine)["status"], "in_progress")
        self.assertEqual(self.enrollment(mine)["user_id"], self.emp_id)
        self.assertEqual(self.enrollment(theirs)["status"], "not_started")

    # ---------- complete ----------
    def test_17_completing_with_assessment_sets_learning_completed(self):
        eid = self.make_enrollment(self.emp_id, self.quiz_course(), "in_progress")
        self.as_employee()
        response = self.post(f"/employee/courses/{eid}/complete")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.enrollment(eid)["status"], "learning_completed")

    def test_18_completed_at_stays_null_while_assessment_pending(self):
        eid = self.make_enrollment(self.emp_id, self.quiz_course(), "in_progress")
        self.as_employee()
        self.post(f"/employee/courses/{eid}/complete")
        self.assertIsNone(self.enrollment(eid)["completed_at"])

    def test_19_course_without_assessment_or_certificate_completes(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course(), "in_progress")
        self.as_employee()
        self.post(f"/employee/courses/{eid}/complete")
        self.assertEqual(self.enrollment(eid)["status"], "completed")

    def test_20_completed_at_is_recorded_for_direct_completion(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course(), "in_progress")
        self.as_employee()
        self.post(f"/employee/courses/{eid}/complete")
        stamp = self.enrollment(eid)["completed_at"]
        self.assertIsNotNone(stamp)
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_21_completion_before_starting_is_rejected(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course())
        self.as_employee()
        response = self.post(f"/employee/courses/{eid}/complete")
        self.assertEqual(response.status_code, 302)
        row = self.enrollment(eid)
        self.assertEqual(row["status"], "not_started")
        self.assertIsNone(row["completed_at"])

    def test_22_repeated_completion_does_not_overwrite_or_regress(self):
        direct = self.make_enrollment(self.emp_id, self.plain_course(), "in_progress")
        quiz = self.make_enrollment(self.emp_id, self.quiz_course(), "in_progress")
        self.as_employee()
        self.post(f"/employee/courses/{direct}/complete")
        self.sql("UPDATE enrollments SET completed_at = '2020-01-01 00:00:00' "
                 "WHERE id = ?", (direct,))
        self.post(f"/employee/courses/{direct}/complete")
        row = self.enrollment(direct)
        self.assertEqual((row["status"], row["completed_at"]),
                         ("completed", "2020-01-01 00:00:00"))
        self.post(f"/employee/courses/{quiz}/complete")
        self.post(f"/employee/courses/{quiz}/complete")
        row = self.enrollment(quiz)
        self.assertEqual((row["status"], row["completed_at"]),
                         ("learning_completed", None))

    def test_23_invalid_course_configuration_cannot_be_completed(self):
        cert_none = self.make_course("Cert none", "compliance", 1, 365)
        cert_empty = self.make_course("Cert empty", "compliance", 1, 365)
        self.make_assessment(cert_empty, questions=0)
        skill_empty = self.plain_course("Skill empty")
        self.make_assessment(skill_empty, questions=0)
        self.as_employee()
        for cid in (cert_none, cert_empty, skill_empty):
            with self.subTest(course=cid):
                eid = self.make_enrollment(self.emp_id, cid, "in_progress")
                self.post(f"/employee/courses/{eid}/complete")
                row = self.enrollment(eid)
                self.assertEqual(row["status"], "in_progress")
                self.assertIsNone(row["completed_at"])
                body = self.get(f"/employee/courses/{eid}")
                self.assertIn("administrator attention", body)

    def test_24_overdue_training_can_still_be_completed(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course(), "in_progress",
                                   self.days(-3))
        self.as_employee()
        self.assertIn("Overdue", self.get("/employee/courses"))
        self.post(f"/employee/courses/{eid}/complete")
        self.assertEqual(self.enrollment(eid)["status"], "completed")

    def test_25_missing_or_invalid_csrf_tokens_are_rejected(self):
        fresh = self.make_enrollment(self.emp_id, self.plain_course("Fresh"))
        busy = self.make_enrollment(self.emp_id, self.plain_course("Busy"), "in_progress")
        self.as_employee()
        for url in (f"/employee/courses/{fresh}/start",
                    f"/employee/courses/{busy}/complete"):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 400)
                self.assertEqual(
                    self.client.post(url, data={"csrf_token": "forged"}).status_code, 400)
        self.assertEqual(self.enrollment(fresh)["status"], "not_started")
        self.assertEqual(self.enrollment(busy)["status"], "in_progress")

    # ---------- course locking (administrator side) ----------
    def test_26_course_locks_once_an_employee_starts_learning(self):
        cid = self.quiz_course("Locked course")
        eid = self.make_enrollment(self.emp_id, cid, "in_progress")
        self.as_admin()
        response = self.admin_post(f"/admin/courses/{cid}/edit", self.course_form(
            title="Renamed", description="New description", content="Hacked",
            category="skill", certificate_enabled="0", validity_days=""))
        self.assertEqual(response.status_code, 302)
        course = self.row("SELECT * FROM courses WHERE id = ?", (cid,))
        self.assertEqual((course["title"], course["description"]),
                         ("Renamed", "New description"))          # still editable
        self.assertEqual(course["content"], "Original content")   # locked
        self.assertEqual(course["category"], "compliance")        # locked
        self.assertEqual((course["certificate_enabled"], course["validity_days"]), (1, 365))
        self.assertIn("started learning", self.get(f"/admin/courses/{cid}/edit",
                                                   self.admin_client))
        self.assertIn("started learning", self.get(f"/admin/courses/{cid}",
                                                   self.admin_client))
        self.assertEqual(self.enrollment(eid)["status"], "in_progress")

    def test_27_course_stays_editable_while_nobody_has_started(self):
        cid = self.plain_course("Free course")
        self.make_enrollment(self.emp_id, cid, "not_started")
        self.as_admin()
        response = self.admin_post(f"/admin/courses/{cid}/edit", self.course_form(
            title="Free course", content="New content", category="compliance",
            certificate_enabled="0", validity_days=""))
        self.assertEqual(response.status_code, 302)
        course = self.row("SELECT * FROM courses WHERE id = ?", (cid,))
        self.assertEqual((course["content"], course["category"]),
                         ("New content", "compliance"))

    def test_28_course_locks_when_a_result_exists(self):
        cid = self.make_course("Result course", "compliance", 1, 365)
        aid = self.make_assessment(cid, questions=2)
        eid = self.make_enrollment(self.emp_id, cid, "not_started")
        self.sql("INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
                 "total_questions, score, passed) VALUES (?, ?, 1, 2, 50.0, 0)",
                 (eid, aid))
        self.as_admin()
        self.admin_post(f"/admin/courses/{cid}/edit", self.course_form(
            title="Result course", category="skill", certificate_enabled="0",
            validity_days=""))
        course = self.row("SELECT * FROM courses WHERE id = ?", (cid,))
        self.assertEqual((course["category"], course["certificate_enabled"]),
                         ("compliance", 1))

    def test_29_assigned_course_cannot_become_unassignable(self):
        bare = self.plain_course("Bare")                 # no assessment
        self.make_enrollment(self.emp_id, bare, "not_started")
        with_quiz = self.plain_course("With quiz")
        self.make_assessment(with_quiz, questions=1)
        self.make_enrollment(self.emp_id, with_quiz, "not_started")
        self.as_admin()
        refused = self.admin_post(f"/admin/courses/{bare}/edit", self.course_form(
            title="Bare", category="skill", certificate_enabled="1", validity_days="365"))
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(self.row("SELECT certificate_enabled FROM courses WHERE id = ?",
                                  (bare,))["certificate_enabled"], 0)
        allowed = self.admin_post(f"/admin/courses/{with_quiz}/edit", self.course_form(
            title="With quiz", category="skill", certificate_enabled="1", validity_days="365"))
        self.assertEqual(allowed.status_code, 302)
        self.assertEqual(self.row("SELECT certificate_enabled FROM courses WHERE id = ?",
                                  (with_quiz,))["certificate_enabled"], 1)

    # ---------- display rules ----------
    def test_30_workflow_progress_milestones_are_displayed(self):
        for status in ("not_started", "in_progress", "learning_completed", "completed"):
            self.make_enrollment(self.emp_id, self.plain_course("P-" + status), status)
        self.as_employee()
        body = self.get("/employee/courses")
        values = set(re.findall(r'<progress[^>]*value="(\d+)"', body))
        self.assertEqual(values, {"0", "50", "75", "100"})
        self.assertIn("Workflow progress", body)
        self.assertIn("not a measure of how much you have read", body)

    def test_31_action_labels_follow_status(self):
        for status in ("not_started", "in_progress", "learning_completed", "completed"):
            self.make_enrollment(self.emp_id, self.plain_course("L-" + status), status)
        self.as_employee()
        body = self.get("/employee/courses")
        for label in ("Start Learning", "Continue Learning", "View Learning",
                      "Review Learning"):
            self.assertIn(label, body)

    def test_32_learning_completed_shows_pending_and_hides_answers(self):
        cid = self.quiz_course()
        eid = self.make_enrollment(self.emp_id, cid, "learning_completed")
        self.as_employee()
        body = self.get(f"/employee/courses/{eid}")
        self.assertIn("Take Assessment", body)
        self.assertIn(f'href="/employee/assessment/{eid}"', body)
        self.assertIn("70%", body)
        self.assertNotIn("Question 1?", body)
        self.assertNotIn("correct_option", body)

    def test_33_in_progress_page_has_confirmed_complete_form(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course(), "in_progress")
        self.as_employee()
        body = self.get(f"/employee/courses/{eid}")
        self.assertIn("Mark Learning as Completed", body)
        self.assertIn("data-confirm", body)

    def test_34_administrator_sees_the_updated_status(self):
        eid = self.make_enrollment(self.emp_id, self.quiz_course(), "not_started")
        self.as_employee()
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")
        self.as_admin()
        body = self.get("/admin/assignments", self.admin_client)
        self.assertIn("tag-learning_completed", body)

    def test_35_dashboard_lists_only_own_deadlines(self):
        self.make_enrollment(self.emp_id, self.plain_course("Mine upcoming"),
                             "not_started", self.days(10))
        self.make_enrollment(self.emp_id, self.plain_course("Mine overdue"),
                             "in_progress", self.days(-2))
        self.make_enrollment(self.other_id, self.plain_course("Theirs"),
                             "in_progress", self.days(-2))
        self.as_employee()
        body = self.get("/employee/dashboard")
        self.assertIn("Mine upcoming", body)
        self.assertIn("Mine overdue", body)
        self.assertNotIn("Theirs", body)

    def test_36_sidebar_enables_only_implemented_employee_links(self):
        self.as_employee()
        body = self.get("/employee/dashboard")
        self.assertIn('href="/employee/courses"', body)
        self.assertIn('href="/employee/assessments"', body)
        self.assertIn('href="/employee/results"', body)
        self.assertIn('href="/employee/certifications"', body)
        self.assertNotIn('href="/employee/reminders', body)
        self.assertGreaterEqual(body.count("Coming soon"), 1)

    def test_37_password_hashes_never_rendered(self):
        eid = self.make_enrollment(self.emp_id, self.plain_course(), "in_progress")
        self.as_employee()
        for url in ("/employee/dashboard", "/employee/courses",
                    f"/employee/courses/{eid}"):
            with self.subTest(url=url):
                body = self.get(url)
                self.assertNotIn("scrypt:", body)
                self.assertNotIn("pbkdf2:", body)
                self.assertNotIn("password_hash", body)


if __name__ == "__main__":
    unittest.main()