"""Authentication and role-based access tests.

Every test builds its own app on a TEMPORARY database. instance/elcms.db is
never opened for writing. CSRF protection stays ENABLED: each POST first
fetches a real token from the page, exactly as a browser would.

Run from the project root:  python -m unittest tests.test_auth -v
"""
import os
import re
import shutil
import tempfile
import unittest

from werkzeug.security import generate_password_hash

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


class AuthTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.assertNotEqual(os.path.abspath(db_path), os.path.abspath(REAL_DB))

        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-only-secret",
            "DATABASE": db_path,
        })
        with self.app.app_context():
            database.init_db()
            db = database.get_db()
            for name, email, pw, role, dept in [
                ("Test Admin", ADMIN_EMAIL, ADMIN_PW, "admin", "Administration"),
                ("Test Employee", EMP_EMAIL, EMP_PW, "employee", "Engineering"),
            ]:
                db.execute(
                    "INSERT INTO users (name, email, password_hash, role, department) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (name, email, generate_password_hash(pw), role, dept),
                )
            db.commit()
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---------- helpers ----------
    def csrf_token(self, url="/login"):
        """Fetch a page and pull the CSRF token out of its HTML."""
        html = self.client.get(url).get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match, "No CSRF token found on " + url)
        return match.group(1)

    def login(self, email, password):
        token = self.csrf_token("/login")
        return self.client.post("/login", data={
            "email": email, "password": password, "csrf_token": token})

    def login_admin(self):
        return self.login(ADMIN_EMAIL, ADMIN_PW)

    def login_employee(self):
        return self.login(EMP_EMAIL, EMP_PW)

    def db_scalar(self, sql, params=()):
        with self.app.app_context():
            return database.get_db().execute(sql, params).fetchone()[0]

    def db_execute(self, sql, params=()):
        with self.app.app_context():
            db = database.get_db()
            db.execute(sql, params)
            db.commit()

    def assert_redirect(self, response, path):
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith(path),
                        response.headers["Location"])

    def session_has_user(self):
        with self.client.session_transaction() as sess:
            return "user_id" in sess

    # ---------- tests ----------
    def test_01_root_redirects_to_login_when_unauthenticated(self):
        self.assert_redirect(self.client.get("/"), "/login")

    def test_02_admin_login_redirects_to_admin_dashboard(self):
        self.assert_redirect(self.login_admin(), "/admin/dashboard")
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)

    def test_03_employee_login_redirects_to_employee_dashboard(self):
        self.assert_redirect(self.login_employee(), "/employee/dashboard")
        self.assertEqual(self.client.get("/employee/dashboard").status_code, 200)

    def test_04_email_is_trimmed_and_case_insensitive(self):
        response = self.login("  ADMIN@Test.Local  ", ADMIN_PW)
        self.assert_redirect(response, "/admin/dashboard")

    def test_05_invalid_password_rejected(self):
        response = self.login(ADMIN_EMAIL, "wrong-password")
        self.assertEqual(response.status_code, 401)
        self.assertIn("Invalid email or password", response.get_data(as_text=True))
        self.assertFalse(self.session_has_user())

    def test_06_unknown_email_rejected_with_same_message(self):
        response = self.login("nobody@test.local", "whatever")
        self.assertEqual(response.status_code, 401)
        self.assertIn("Invalid email or password", response.get_data(as_text=True))
        self.assertFalse(self.session_has_user())

    def test_07_empty_fields_handled(self):
        for email, password in [("", ""), (ADMIN_EMAIL, ""), ("", ADMIN_PW), ("   ", "x")]:
            response = self.login(email, password)
            self.assertEqual(response.status_code, 400)
            self.assertIn("enter both", response.get_data(as_text=True))
        self.assertFalse(self.session_has_user())

    def test_08_employee_cannot_access_admin_dashboard(self):
        self.login_employee()
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)

    def test_09_admin_cannot_access_employee_dashboard(self):
        self.login_admin()
        self.assertEqual(self.client.get("/employee/dashboard").status_code, 403)

    def test_10_unauthenticated_cannot_access_dashboards(self):
        for url in ("/admin/dashboard", "/employee/dashboard"):
            self.assert_redirect(self.client.get(url), "/login")

    def test_11_logout_clears_session(self):
        self.login_admin()
        token = self.csrf_token("/admin/dashboard")
        response = self.client.post("/logout", data={"csrf_token": token})
        self.assert_redirect(response, "/login")
        self.assertFalse(self.session_has_user())
        self.assertIn("logged out", self.client.get("/login").get_data(as_text=True))

    def test_12_protected_routes_blocked_after_logout(self):
        self.login_employee()
        token = self.csrf_token("/employee/dashboard")
        self.client.post("/logout", data={"csrf_token": token})
        self.assert_redirect(self.client.get("/employee/dashboard"), "/login")
        self.assert_redirect(self.client.get("/admin/dashboard"), "/login")

    def test_13_login_without_csrf_token_rejected(self):
        response = self.client.post("/login", data={
            "email": ADMIN_EMAIL, "password": ADMIN_PW})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.session_has_user())

    def test_14_login_with_invalid_csrf_token_rejected(self):
        self.client.get("/login")   # start a session
        response = self.client.post("/login", data={
            "email": ADMIN_EMAIL, "password": ADMIN_PW, "csrf_token": "bad-token"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.session_has_user())

    def test_15_logout_without_csrf_token_rejected(self):
        self.login_admin()
        response = self.client.post("/logout")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)

    def test_16_logout_rejects_get_requests(self):
        self.login_admin()
        self.assertEqual(self.client.get("/logout").status_code, 405)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)

    def test_17_health_endpoint_still_works(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(),
                         {"status": "ok", "database": "connected"})

    def test_18_login_attempts_do_not_change_record_counts(self):
        before = self.db_scalar("SELECT COUNT(*) FROM users")
        self.login(ADMIN_EMAIL, "wrong")
        self.login_admin()
        self.assertEqual(self.db_scalar("SELECT COUNT(*) FROM users"), before)
        self.assertEqual(before, 2)

    def test_19_stale_session_for_deleted_user_is_cleared(self):
        self.login_employee()
        self.db_execute("DELETE FROM users WHERE email = ?", (EMP_EMAIL,))
        self.assert_redirect(self.client.get("/employee/dashboard"), "/login")
        self.assertFalse(self.session_has_user())

    def test_20_role_change_in_database_takes_effect_immediately(self):
        self.login_employee()
        self.db_execute("UPDATE users SET role = 'admin' WHERE email = ?", (EMP_EMAIL,))
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/employee/dashboard").status_code, 403)

    def test_21_logged_in_user_visiting_login_is_redirected(self):
        self.login_admin()
        self.assert_redirect(self.client.get("/login"), "/admin/dashboard")
        self.assert_redirect(self.client.get("/"), "/admin/dashboard")

    def test_22_password_hash_never_rendered(self):
        with self.app.app_context():
            stored = database.get_db().execute(
                "SELECT password_hash FROM users WHERE email = ?", (ADMIN_EMAIL,)
            ).fetchone()[0]
        self.login_admin()
        body = self.client.get("/admin/dashboard").get_data(as_text=True)
        self.assertNotIn(stored, body)
        self.assertNotIn("scrypt:", body)
        self.assertNotIn("pbkdf2:", body)

    def test_23_dashboards_show_the_real_user_details(self):
        self.login_admin()
        body = self.client.get("/admin/dashboard").get_data(as_text=True)
        self.assertIn("Test Admin", body)
        self.assertIn("Administrator", body)
        self.client.get("/")  # no-op, keeps flow readable

        other = self.app.test_client()
        self.client = other
        self.login_employee()
        body = other.get("/employee/dashboard").get_data(as_text=True)
        self.assertIn("Test Employee", body)
        self.assertIn("Engineering", body)
        self.assertIn("Employee", body)

    def test_24_403_page_links_back_to_the_users_dashboard(self):
        self.login_employee()
        response = self.client.get("/admin/dashboard")
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 403)
        self.assertIn("Access denied", body)
        self.assertIn('href="/employee/dashboard"', body)

    def test_25_session_stores_only_the_user_id(self):
        self.login_admin()
        self.client.get("/admin/dashboard")
        with self.client.session_transaction() as sess:
            self.assertIn("user_id", sess)
            allowed = {"user_id", "csrf_token", "_flashes"}
            self.assertTrue(set(sess.keys()) <= allowed, set(sess.keys()))


if __name__ == "__main__":
    unittest.main()