"""Database migration and certificate renewal tests (Phase 10).

Run:  python -m unittest tests.test_renewal -v
instance/elcms.db is never modified; verified via file stat fingerprint.
"""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from werkzeug.security import generate_password_hash

import database
from app import create_app
from services import certification as cert_service
from services import compliance as compliance_service
from services import renewal as renewal_service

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


class RenewalTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="elcms_renewal_test_")
        db_path = os.path.join(self.tmp_dir, "test.db")
        self.assertNotEqual(os.path.abspath(db_path), os.path.abspath(REAL_DB))
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-only-secret",
            "DATABASE": db_path,
        })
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

    def create_completed_certified_enrollment(
        self,
        user_id=None,
        expiry_offset_days=10,
        validity_days=365,
        due_offset_days=30,
        title="Workplace Safety",
        answers=("A", "B"),
        passing=70,
    ):
        """Seed a completed enrollment with 1 passing result and 1 certificate."""
        user_id = user_id or self.emp_id
        cid = self.make_course(title=title, category="compliance", cert=1, validity=validity_days)
        aid, qids = self.make_assessment(cid, passing=passing, answers=answers)
        utc_now = datetime.now(timezone.utc).date()
        due_date = (utc_now + timedelta(days=due_offset_days)).isoformat() if due_offset_days is not None else None
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, assigned_at, due_date, status, completed_at) "
            "VALUES (?, ?, '2026-01-01 08:00:00', ?, 'completed', '2026-01-02 10:00:00')",
            (user_id, cid, due_date),
        )
        rid = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed, attempted_at) "
            "VALUES (?, ?, ?, ?, 100.0, 1, '2026-01-02 10:00:00')",
            (eid, aid, len(answers), len(answers)),
        )
        issued_date = (utc_now - timedelta(days=30)).isoformat()
        expiry_date = (
            (utc_now + timedelta(days=expiry_offset_days)).isoformat()
            if expiry_offset_days is not None
            else None
        )
        cert_id = self.sql(
            "INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) "
            "VALUES (?, ?, ?, ?)",
            (cert_service.generate_certificate_code(), rid, issued_date, expiry_date),
        )
        return {
            "course_id": cid,
            "assessment_id": aid,
            "question_ids": qids,
            "enrollment_id": eid,
            "result_id": rid,
            "certificate_id": cert_id,
        }

    # ---------- HTTP helpers ----------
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

    def post(self, url, data=None, client=None, token_url="/employee/dashboard"):
        client = client or self.client
        payload = dict(data or {})
        payload["csrf_token"] = self.token(client, token_url)
        return client.post(url, data=payload)

    def get(self, url, client=None):
        return (client or self.client).get(url).get_data(as_text=True)

    # ---------- Migration Tests (1–3) ----------
    def test_01_migration_preserves_existing_records(self):
        legacy_path = os.path.join(self.tmp_dir, "legacy.db")
        conn = sqlite3.connect(legacy_path)
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                department TEXT,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE courses (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                content TEXT NOT NULL,
                category TEXT NOT NULL,
                certificate_enabled INTEGER NOT NULL DEFAULT 1,
                validity_days INTEGER,
                created_by INTEGER NOT NULL REFERENCES users(id),
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE enrollments (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                course_id INTEGER NOT NULL REFERENCES courses(id),
                assigned_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                due_date DATE,
                status TEXT NOT NULL DEFAULT 'not_started',
                completed_at DATETIME,
                UNIQUE (user_id, course_id)
            );
            INSERT INTO users (id, name, email, password_hash, role, department)
            VALUES (1, 'Legacy User', 'legacy@test.local', 'hash', 'employee', 'Ops');
            INSERT INTO courses (id, title, description, content, category, certificate_enabled, validity_days, created_by)
            VALUES (1, 'Legacy Course', 'Desc', 'Body', 'compliance', 1, 365, 1);
            INSERT INTO enrollments (id, user_id, course_id, status, completed_at)
            VALUES (1, 1, 1, 'completed', '2026-12-01 12:00:00');
            """
        )
        conn.commit()
        conn.close()

        legacy_app = create_app({"TESTING": True, "SECRET_KEY": "s", "DATABASE": legacy_path})
        res = legacy_app.test_cli_runner().invoke(args=["migrate-db"])
        self.assertEqual(res.exit_code, 0, msg=f"{res.output!r} {res.exception!r}")
        self.assertIn("Migration complete", res.output)

        check = sqlite3.connect(legacy_path)
        check.row_factory = sqlite3.Row
        cols = {r["name"] for r in check.execute("PRAGMA table_info(enrollments)").fetchall()}
        self.assertIn("renewal_started_at", cols)
        enr = check.execute("SELECT * FROM enrollments WHERE id = 1").fetchone()
        self.assertEqual(enr["status"], "completed")
        self.assertEqual(enr["completed_at"], "2026-12-01 12:00:00")
        self.assertIsNone(enr["renewal_started_at"])
        check.close()

    def test_02_repeated_migration_is_idempotent(self):
        runner = self.app.test_cli_runner()
        first = runner.invoke(args=["migrate-db"])
        second = runner.invoke(args=["migrate-db"])
        self.assertEqual(first.exit_code, 0)
        self.assertEqual(second.exit_code, 0)
        self.assertIn("Migration skipped", second.output)

    def test_03_fresh_database_contains_renewal_started_at(self):
        with self.app.app_context():
            cols = {
                r["name"]
                for r in database.get_db().execute("PRAGMA table_info(enrollments)").fetchall()
            }
        self.assertIn("renewal_started_at", cols)

    # ---------- Renewal Eligibility & Security Tests (4–13) ----------
    def test_04_valid_certificate_over_30_days_cannot_renew(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=31)
        self.as_employee()
        resp = self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.assertEqual(resp.status_code, 302)
        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        self.assertEqual(enr["status"], "completed")
        self.assertIsNone(enr["renewal_started_at"])

    def test_05_certificate_with_30_days_remaining_can_renew(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=30)
        self.as_employee()
        resp = self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].endswith(f"/employee/courses/{seeded['enrollment_id']}"))
        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        self.assertEqual(enr["status"], "not_started")
        self.assertIsNotNone(enr["renewal_started_at"])

    def test_06_certificate_expiring_today_can_renew(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=0)
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        self.assertEqual(enr["status"], "not_started")
        self.assertIsNotNone(enr["renewal_started_at"])

    def test_07_expired_certificate_can_renew(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=-5)
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        self.assertEqual(enr["status"], "not_started")
        self.assertIsNotNone(enr["renewal_started_at"])

    def test_08_non_expiring_certificate_cannot_renew(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=None, validity_days=None)
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        self.assertEqual(enr["status"], "completed")
        self.assertIsNone(enr["renewal_started_at"])

    def test_09_other_employee_and_admin_cannot_renew_certificate(self):
        seeded = self.create_completed_certified_enrollment(user_id=self.other_id, expiry_offset_days=5)
        self.as_employee()
        self.assertEqual(self.post(f"/employee/renew/{seeded['certificate_id']}").status_code, 404)

        self.as_admin()
        admin_resp = self.post(
            f"/employee/renew/{seeded['certificate_id']}",
            client=self.admin_client,
            token_url="/admin/dashboard",
        )
        self.assertEqual(admin_resp.status_code, 403)
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))["status"], "completed")

    def test_10_historical_superseded_certificate_cannot_initiate_renewal(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=-10)
        # Add a second newer result & certificate on the same enrollment
        rid2 = self.sql(
            "INSERT INTO results (enrollment_id, assessment_id, correct_answers, "
            "total_questions, score, passed, attempted_at) "
            "VALUES (?, ?, 2, 2, 100.0, 1, '2026-06-01 10:00:00')",
            (seeded["enrollment_id"], seeded["assessment_id"]),
        )
        today = datetime.now(timezone.utc).date()
        self.sql(
            "INSERT INTO certifications (certificate_code, result_id, issued_date, expiry_date) "
            "VALUES (?, ?, ?, ?)",
            (
                cert_service.generate_certificate_code(),
                rid2,
                today.isoformat(),
                (today + timedelta(days=10)).isoformat(),
            ),
        )
        self.as_employee()
        # Attempt to renew using the old superseded certificate_id
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        self.assertEqual(enr["status"], "completed")
        self.assertIsNone(enr["renewal_started_at"])

    def test_11_duplicate_renewal_requests_rejected(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        first_stamp = self.row("SELECT renewal_started_at FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))["renewal_started_at"]
        self.assertIsNotNone(first_stamp)

        # Second POST while renewal is already active
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        second_stamp = self.row("SELECT renewal_started_at FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))["renewal_started_at"]
        self.assertEqual(first_stamp, second_stamp)

    def test_12_missing_csrf_and_get_requests_rejected(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        self.as_employee()
        self.assertEqual(self.client.get(f"/employee/renew/{seeded['certificate_id']}").status_code, 405)
        self.assertEqual(self.client.post(f"/employee/renew/{seeded['certificate_id']}").status_code, 400)
        self.assertEqual(self.row("SELECT status FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))["status"], "completed")

    def test_13_renewal_preserves_history_and_original_dates(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        before_enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        before_cert = self.row("SELECT * FROM certifications WHERE id = ?", (seeded["certificate_id"],))

        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")

        after_enr = self.row("SELECT * FROM enrollments WHERE id = ?", (seeded["enrollment_id"],))
        after_cert = self.row("SELECT * FROM certifications WHERE id = ?", (seeded["certificate_id"],))
        self.assertEqual(after_enr["assigned_at"], before_enr["assigned_at"])
        self.assertEqual(after_enr["due_date"], before_enr["due_date"])
        self.assertEqual(after_enr["completed_at"], before_enr["completed_at"])
        self.assertEqual(after_cert, before_cert)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enrollments"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)

    # ---------- Cycle-Aware Learning, Assessment & Certification Tests (14–23) ----------
    def test_14_learning_must_be_completed_again_before_assessment(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        eid = seeded["enrollment_id"]
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")

        # not_started -> cannot attend assessment yet
        self.assertEqual(self.client.get(f"/employee/assessment/{eid}").status_code, 302)
        self.post(f"/employee/courses/{eid}/start")
        # in_progress -> still cannot attend assessment yet
        self.assertEqual(self.client.get(f"/employee/assessment/{eid}").status_code, 302)
        self.post(f"/employee/courses/{eid}/complete")
        # learning_completed -> now accessible
        self.assertEqual(self.client.get(f"/employee/assessment/{eid}").status_code, 200)

    def test_15_historical_passing_results_do_not_block_renewal_assessment(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")

        resp = self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ? AND passed = 1", (eid,)), 2)

    def test_16_failed_renewal_assessment_recorded_without_certificate(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")

        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "D", f"answer_{qids[1]}": "D"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)
        enr = self.row("SELECT status, renewal_started_at FROM enrollments WHERE id = ?", (eid,))
        self.assertEqual(enr["status"], "learning_completed")
        self.assertIsNotNone(enr["renewal_started_at"])

    def test_17_passing_renewal_creates_new_certificate_and_clears_renewal(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10, validity_days=365)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]
        old_cert = self.row("SELECT * FROM certifications WHERE id = ?", (seeded["certificate_id"],))

        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        enr = self.row("SELECT * FROM enrollments WHERE id = ?", (eid,))
        self.assertEqual(enr["status"], "completed")
        self.assertEqual(enr["completed_at"], "2026-01-02 10:00:00")
        self.assertIsNone(enr["renewal_started_at"])

        certs = [
            dict(r)
            for r in self.app.app_context() and []
        ]
        with self.app.app_context():
            certs = [
                dict(r)
                for r in database.get_db().execute("SELECT * FROM certifications ORDER BY id").fetchall()
            ]
        self.assertEqual(len(certs), 2)
        self.assertEqual(certs[0], old_cert)
        self.assertNotEqual(certs[1]["certificate_code"], old_cert["certificate_code"])
        issued = date.fromisoformat(certs[1]["issued_date"])
        expiry = date.fromisoformat(certs[1]["expiry_date"])
        self.assertEqual((expiry - issued).days, 365)

    def test_18_duplicate_passing_requests_in_renewal_cannot_create_extra_certificates(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")

        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 2)

    def test_19_failed_certificate_issuance_rolls_back_renewal_completion(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=10)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]
        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")

        with patch.object(
            cert_service,
            "issue_certificate",
            side_effect=sqlite3.IntegrityError("Simulated cert failure"),
        ):
            self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 1)
        enr = self.row("SELECT status, renewal_started_at FROM enrollments WHERE id = ?", (eid,))
        self.assertEqual(enr["status"], "learning_completed")
        self.assertIsNotNone(enr["renewal_started_at"])

    def test_20_same_second_timestamp_boundary_handled(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=5)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]

        # Simulate historical result and renewal_started_at occurring in the exact same second
        same_sec = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        self.sql("UPDATE results SET attempted_at = ? WHERE id = ?", (same_sec, seeded["result_id"]))
        self.sql(
            "UPDATE enrollments SET status = 'learning_completed', renewal_started_at = ? WHERE id = ?",
            (same_sec + ".000001", eid),
        )

        self.as_employee()
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 2)
        self.assertIsNone(self.row("SELECT renewal_started_at FROM enrollments WHERE id = ?", (eid,))["renewal_started_at"])

    def test_21_multiple_consecutive_renewal_cycles_work(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=5)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]
        self.as_employee()

        # Cycle 1 renewal
        self.post(f"/employee/renew/{seeded['certificate_id']}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        cert2_id = self.scalar("SELECT MAX(id) FROM certifications")
        # Expire cert2 validly (expiry_date >= issued_date) so Cycle 2 renewal becomes eligible
        past_issued = (datetime.now(timezone.utc).date() - timedelta(days=10)).isoformat()
        expired_day = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        self.sql(
            "UPDATE certifications SET issued_date = ?, expiry_date = ? WHERE id = ?",
            (past_issued, expired_day, cert2_id),
        )

        # Cycle 2 renewal
        self.post(f"/employee/renew/{cert2_id}")
        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        self.assertEqual(self.scalar("SELECT COUNT(*) FROM results WHERE enrollment_id = ?", (eid,)), 3)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 3)
        enr = self.row("SELECT status, completed_at, renewal_started_at FROM enrollments WHERE id = ?", (eid,))
        self.assertEqual(enr["status"], "completed")
        self.assertEqual(enr["completed_at"], "2026-01-02 10:00:00")
        self.assertIsNone(enr["renewal_started_at"])

    def test_22_exact_integer_grading_threshold_29_of_50_at_58_percent(self):
        answers = tuple("A" for _ in range(50))
        cid = self.make_course(title="Precision Exam", cert=0, validity=None)
        _, qids = self.make_assessment(cid, passing=58, answers=answers)
        eid = self.sql(
            "INSERT INTO enrollments (user_id, course_id, status) VALUES (?, ?, 'learning_completed')",
            (self.emp_id, cid),
        )

        self.as_employee()
        # 28/50 = 56% -> must fail
        payload_28 = {f"answer_{qid}": ("A" if i < 28 else "B") for i, qid in enumerate(qids)}
        self.post(f"/employee/assessment/{eid}", payload_28)
        self.assertEqual(self.row("SELECT passed FROM results WHERE enrollment_id = ?", (eid,))["passed"], 0)

        # 29/50 = 58% (29/50*100 == 57.99999999999999 in float) -> must pass via integer check
        payload_29 = {f"answer_{qid}": ("A" if i < 29 else "B") for i, qid in enumerate(qids)}
        self.post(f"/employee/assessment/{eid}", payload_29)
        passed_row = self.row("SELECT passed FROM results WHERE enrollment_id = ? ORDER BY id DESC LIMIT 1", (eid,))
        self.assertEqual(passed_row["passed"], 1)

    def test_23_backfill_safe_and_historical_expired_cert_no_false_reminders(self):
        seeded = self.create_completed_certified_enrollment(expiry_offset_days=-3, due_offset_days=-15)
        eid = seeded["enrollment_id"]
        qids = seeded["question_ids"]

        self.as_employee()
        self.post(f"/employee/renew/{seeded['certificate_id']}")

        # While renewal is in progress, past due_date must NOT mark enrollment overdue
        with self.app.app_context():
            db = database.get_db()
            enr = db.execute("SELECT * FROM enrollments WHERE id = ?", (eid,)).fetchone()
            self.assertFalse(compliance_service.is_enrollment_overdue(dict(enr)))

        self.post(f"/employee/courses/{eid}/start")
        self.post(f"/employee/courses/{eid}/complete")
        self.post(f"/employee/assessment/{eid}", {f"answer_{qids[0]}": "A", f"answer_{qids[1]}": "B"})

        # Backfill must create 0 duplicates
        res = self.app.test_cli_runner().invoke(args=["backfill-certificates"])
        self.assertIn("created=0", res.output)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM certifications"), 2)

        # Historical expired cert #1 must not generate false reminders after Cert #2 is issued
        with self.app.app_context():
            reminders = compliance_service.get_employee_reminders(database.get_db(), self.emp_id)
            self.assertEqual(reminders, [])

    def test_24_timestamp_microsecond_overflow(self):
        from services.assessment import _utc_attempt_timestamp

        result = _utc_attempt_timestamp(
            "2099-12-31 23:59:59.999999"
        )

        self.assertEqual(
            result, "2100-01-01 00:00:00.000000"
        )

    def test_25_active_renewal_reminder_severity(self):
        for days, expected in [
            (-1, "danger"),
            (10, "warning"),
            (60, "info"),
        ]:
            with self.subTest(days=days):
                seeded = self.create_completed_certified_enrollment(
                    expiry_offset_days=days,
                    title=f"Severity Test {days}",
                )

                self.sql(
                    "UPDATE enrollments SET status = 'not_started', "
                    "renewal_started_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (seeded["enrollment_id"],),
                )

                with self.app.app_context():
                    reminders = compliance_service.get_employee_reminders(
                        database.get_db(), self.emp_id
                    )

                reminder = next(
                    r for r in reminders
                    if r["enrollment_id"] == seeded["enrollment_id"]
                    and r["kind"] == "renewal_in_progress"
                )

                self.assertEqual(reminder["severity"], expected)


if __name__ == "__main__":
    unittest.main()