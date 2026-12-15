"""Idempotent demonstration data for ELCMS.

Run:  python seed.py
Safe to run repeatedly. Existing rows are detected and skipped, so no
records are duplicated and no employee progress is reset.

LOCAL DEMONSTRATION CREDENTIALS ONLY. Never use these in a real deployment.
"""
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

import database
from app import create_app

# ---------------------------------------------------------------------------
# Demonstration accounts (DEMO ONLY)
# ---------------------------------------------------------------------------
ADMIN_PASSWORD = "Admin@12345"
EMPLOYEE_PASSWORD = "Employee@12345"

ADMIN = ("System Administrator", "admin@example.com", ADMIN_PASSWORD,
         "admin", "Administration")

EMPLOYEES = [
    ("Alice Johnson", "alice@example.com", EMPLOYEE_PASSWORD, "employee", "IT"),
    ("Bob Smith",     "bob@example.com",   EMPLOYEE_PASSWORD, "employee", "Finance"),
    ("Carol Davis",   "carol@example.com", EMPLOYEE_PASSWORD, "employee", "HR"),
    ("David Lee", "david@example.com", EMPLOYEE_PASSWORD, "employee", "Sales"),
]

# ---------------------------------------------------------------------------
# Courses, learning content, assessments and questions
# Question tuple: (text, option A, option B, option C, option D, correct)
# ---------------------------------------------------------------------------
COURSES = [
    {
        "title": "Cybersecurity Awareness",
        "description": "Recognise and respond to common cyber threats at work.",
        "category": "compliance",
        "certificate_enabled": 1,
        "validity_days": 365,
        "content": (
            "1. Why security matters\n"
            "Most security incidents begin with a human mistake, such as "
            "clicking a malicious link or reusing a password. Everyone in the "
            "company is part of our defence.\n\n"
            "2. Phishing\n"
            "Phishing messages pretend to come from trusted senders and push "
            "you to act quickly. Check the sender address, hover over links "
            "before clicking, and never share passwords by email. Report "
            "suspicious messages to IT security instead of forwarding them.\n\n"
            "3. Passwords and MFA\n"
            "Use long, unique passphrases and a password manager. Turn on "
            "multi-factor authentication (MFA) wherever it is offered, so a "
            "stolen password alone is not enough to break in.\n\n"
            "4. Devices and updates\n"
            "Lock your screen when you step away. Install security updates "
            "promptly. Never plug unknown USB drives into company equipment; "
            "hand them to IT security.\n\n"
            "5. Reporting\n"
            "If you suspect an incident, report it immediately. Early "
            "reporting limits damage and is never treated as a mistake."
        ),
        "assessment_title": "Cybersecurity Awareness Assessment",
        "passing_score": 70,
        "questions": [
            ("What is the best response to an unexpected email asking you to "
             "confirm your password through a link?",
             "Click the link and confirm quickly",
             "Reply with your password",
             "Report it to IT security and do not click the link",
             "Forward it to all colleagues as a warning", "C"),
            ("Which password is the strongest?",
             "Company2024",
             "A long, unique passphrase used only for this account",
             "Your birthday",
             "The same password you use on social media", "B"),
            ("What does multi-factor authentication add?",
             "A second proof of identity beyond the password",
             "A faster login",
             "Automatic password changes every day",
             "Protection against power cuts", "A"),
            ("You find a USB drive in the car park. What should you do?",
             "Plug it into your laptop to find the owner",
             "Format it and keep it",
             "Leave it on a colleague's desk",
             "Hand it to IT security without plugging it in", "D"),
            ("When should you install security updates on your work device?",
             "As soon as practical after they are released",
             "Only when the device stops working",
             "Once a year",
             "Never, updates are optional", "A"),
        ],
    },
    {
        "title": "Data Privacy",
        "description": "Handle personal and confidential data responsibly.",
        "category": "compliance",
        "certificate_enabled": 1,
        "validity_days": 365,
        "content": (
            "1. What is personal data?\n"
            "Personal data is any information that relates to an identifiable "
            "person, such as a name, email address, employee number or "
            "photograph.\n\n"
            "2. Core principles\n"
            "Collect only the data you need for a clear purpose (data "
            "minimisation). Use it only for that purpose. Keep it accurate, "
            "and do not keep it longer than necessary.\n\n"
            "3. Sharing data safely\n"
            "Share confidential files only through approved company tools "
            "with access controls. Double-check recipients before sending, "
            "especially external addresses.\n\n"
            "4. Data breaches\n"
            "If data is sent to the wrong person, lost, or accessed without "
            "permission, report it immediately to your manager or the privacy "
            "officer. Do not try to hide or fix it alone.\n\n"
            "5. Retention\n"
            "Follow the retention schedule. When data is no longer needed or "
            "legally required, it must be securely deleted."
        ),
        "assessment_title": "Data Privacy Assessment",
        "passing_score": 70,
        "questions": [
            ("What is personal data?",
             "Only financial information",
             "Any information relating to an identifiable person",
             "Only information stored in paper files",
             "Only data about customers, not employees", "B"),
            ("What does data minimisation mean?",
             "Collecting as much data as possible",
             "Keeping data forever in case it is useful",
             "Collecting and keeping only the data needed for a stated purpose",
             "Compressing data to save disk space", "C"),
            ("You email a customer spreadsheet to the wrong external "
             "recipient. What should you do first?",
             "Delete the sent email and say nothing",
             "Wait to see whether the recipient replies",
             "Mention it informally to a colleague next week",
             "Report it immediately to your manager or privacy officer", "D"),
            ("Which is an appropriate way to share confidential files?",
             "An approved company tool with access controls",
             "A personal email account",
             "A public file-sharing link posted in chat",
             "A USB drive left on a shared desk", "A"),
            ("How long should personal data be kept?",
             "Indefinitely",
             "Only as long as needed for its purpose or required by law",
             "Until the next audit",
             "For exactly one year in every case", "B"),
        ],
    },
    {
        "title": "Python Fundamentals",
        "description": "Core Python syntax, data types and control flow.",
        "category": "skill",
        "certificate_enabled": 1,
        "validity_days": None,   # non-expiring certificate
        "content": (
            "1. Variables and types\n"
            "Python is dynamically typed: name = 'ELCMS' and count = 5 need "
            "no type declarations. Common types are int, float, str, bool, "
            "list, tuple, dict and set.\n\n"
            "2. Lists, tuples and dictionaries\n"
            "Lists are ordered and mutable: [1, 2, 3]. Tuples are ordered "
            "and immutable: (1, 2, 3). Dictionaries store key-value pairs: "
            "{'name': 'Asha'}.\n\n"
            "3. Control flow\n"
            "Use if / elif / else for decisions. Loop with 'for i in "
            "range(5):' (0 to 4) or 'while condition:'. Indentation defines "
            "code blocks.\n\n"
            "4. Functions\n"
            "Define a function with the def keyword: 'def add(a, b): return "
            "a + b'. Functions make code reusable and easier to test.\n\n"
            "5. Useful built-ins\n"
            "len() returns the number of items, type() reports an object's "
            "type, and print() writes to the console."
        ),
        "assessment_title": "Python Fundamentals Assessment",
        "passing_score": 70,
        "questions": [
            ("Which keyword is used to define a function in Python?",
             "def", "function", "fun", "define", "A"),
            ("What does print(type([])) display?",
             "<class 'tuple'>", "<class 'dict'>",
             "<class 'list'>", "<class 'set'>", "C"),
            ("Which of these data types is immutable?",
             "list", "dict", "set", "tuple", "D"),
            ("What does len('ELCMS') return?",
             "4", "5", "6", "It raises an error", "B"),
            ("Which loop runs the body with i = 0, 1, 2, 3, 4?",
             "for i in range(0, 4):",
             "for i in 5:",
             "for (i = 0; i < 5; i++):",
             "for i in range(5):", "D"),
        ],
    },
    {
        "title": "SQL Fundamentals",
        "description": "Query and understand relational databases with SQL.",
        "category": "skill",
        "certificate_enabled": 1,
        "validity_days": 730,
        "content": (
            "1. Relational basics\n"
            "A relational database stores data in tables made of rows and "
            "columns. Each table has a primary key that uniquely identifies "
            "every row. Foreign keys link rows between tables.\n\n"
            "2. Reading data\n"
            "SELECT retrieves rows: SELECT name, email FROM users WHERE "
            "role = 'admin' ORDER BY name. The WHERE clause filters rows; "
            "ORDER BY sorts them.\n\n"
            "3. Changing data\n"
            "INSERT adds rows, UPDATE changes existing rows, and DELETE "
            "removes rows. Always include a WHERE clause on UPDATE and "
            "DELETE unless you truly mean every row.\n\n"
            "4. Joins\n"
            "An INNER JOIN returns rows that have matching values in both "
            "tables. A LEFT JOIN also keeps unmatched rows from the left "
            "table.\n\n"
            "5. Safe queries\n"
            "Use parameterized queries (placeholders such as ?) so user "
            "input is treated as data and never as SQL code. This prevents "
            "SQL injection."
        ),
        "assessment_title": "SQL Fundamentals Assessment",
        "passing_score": 70,
        "questions": [
            ("Which SQL clause filters rows?",
             "ORDER BY", "GROUP BY", "WHERE", "LIMIT", "C"),
            ("Which statement retrieves data from a table?",
             "SELECT", "INSERT", "UPDATE", "DELETE", "A"),
            ("What does a PRIMARY KEY guarantee?",
             "The column can hold duplicate values",
             "Each row is uniquely identified and the key is never NULL",
             "The table is automatically sorted",
             "The data is encrypted", "B"),
            ("Which join returns only rows with matching values in both "
             "tables?",
             "LEFT JOIN", "CROSS JOIN", "FULL OUTER JOIN", "INNER JOIN", "D"),
            ("Why should applications use parameterized queries?",
             "They format output more nicely",
             "They are required for every SELECT",
             "They stop user input from being run as SQL code (SQL injection)",
             "They rename columns automatically", "C"),
        ],
    },
]

# Assignments: (employee email, course title, days from today until due).
# None means "no deadline" (due_date is nullable).
ASSIGNMENTS = [
    ("alice@example.com", "Cybersecurity Awareness", 30),
    ("bob@example.com",   "Cybersecurity Awareness", 30),
    ("carol@example.com", "Cybersecurity Awareness", 30),
    ("alice@example.com", "Data Privacy", 45),
    ("bob@example.com",   "Data Privacy", 45),
    ("carol@example.com", "Data Privacy", 45),
    ("alice@example.com", "Python Fundamentals", 60),
    ("bob@example.com",   "Python Fundamentals", 60),
    ("alice@example.com", "SQL Fundamentals", 75),
    ("carol@example.com", "SQL Fundamentals", None),
    ("david@example.com", "Data Privacy", 20),
]


def get_or_create_user(db, name, email, password, role, department):
    """Insert a user unless the email already exists. Returns (id, created)."""
    row = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if row:
        return row["id"], False
    cur = db.execute(
        "INSERT INTO users (name, email, password_hash, role, department) "
        "VALUES (?, ?, ?, ?, ?)",
        (name, email, generate_password_hash(password), role, department),
    )
    return cur.lastrowid, True


def get_or_create_course(db, course, admin_id):
    """Insert a course unless a course with the same title exists."""
    row = db.execute(
        "SELECT id FROM courses WHERE title = ?", (course["title"],)
    ).fetchone()
    if row:
        return row["id"], False
    cur = db.execute(
        "INSERT INTO courses (title, description, content, category, "
        "certificate_enabled, validity_days, created_by) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (course["title"], course["description"], course["content"],
         course["category"], course["certificate_enabled"],
         course["validity_days"], admin_id),
    )
    return cur.lastrowid, True


def get_or_create_assessment(db, course_id, course):
    """Insert the course's assessment (and its questions) only if missing.

    Questions are inserted only when the assessment is brand new, so editing
    or adding questions later through the app is never overwritten.
    """
    row = db.execute(
        "SELECT id FROM assessments WHERE course_id = ?", (course_id,)
    ).fetchone()
    if row:
        return row["id"], False, 0

    cur = db.execute(
        "INSERT INTO assessments (course_id, title, passing_score) "
        "VALUES (?, ?, ?)",
        (course_id, course["assessment_title"], course["passing_score"]),
    )
    assessment_id = cur.lastrowid
    for q in course["questions"]:
        db.execute(
            "INSERT INTO questions (assessment_id, question_text, option_a, "
            "option_b, option_c, option_d, correct_option) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (assessment_id, *q),
        )
    return assessment_id, True, len(course["questions"])


def seed():
    app = create_app()
    if app.config["PRODUCTION"]:
        raise RuntimeError(
            "Demo seeding is disabled in production."
        )
    with app.app_context():
        database.init_db()          # make sure tables exist (non-destructive)
        db = database.get_db()
        counts = {"users": 0, "courses": 0, "assessments": 0,
                  "questions": 0, "enrollments": 0}
        try:
            # --- users ---
            admin_id, created = get_or_create_user(db, *ADMIN)
            counts["users"] += created
            user_ids = {}
            for emp in EMPLOYEES:
                uid, created = get_or_create_user(db, *emp)
                user_ids[emp[1]] = uid
                counts["users"] += created

            # --- courses, assessments, questions ---
            course_ids = {}
            for course in COURSES:
                cid, created = get_or_create_course(db, course, admin_id)
                course_ids[course["title"]] = cid
                counts["courses"] += created
                _, a_created, q_count = get_or_create_assessment(
                    db, cid, course)
                counts["assessments"] += a_created
                counts["questions"] += q_count

            # --- enrollments (UNIQUE(user_id, course_id) prevents repeats;
            # ON CONFLICT DO NOTHING leaves existing progress untouched) ---
            for email, title, days in ASSIGNMENTS:
                due = None
                if days is not None:
                    due = (date.today() + timedelta(days=days)).isoformat()
                cur = db.execute(
                    "INSERT INTO enrollments (user_id, course_id, due_date) "
                    "VALUES (?, ?, ?) "
                    "ON CONFLICT (user_id, course_id) DO NOTHING",
                    (user_ids[email], course_ids[title], due),
                )
                counts["enrollments"] += cur.rowcount

            db.commit()
        except Exception:
            db.rollback()
            raise

    print("Seed complete. Newly created this run:")
    for name, n in counts.items():
        print(f"  {name}: {n}")
    print("\nDemo logins (LOCAL USE ONLY):")
    print(f"  admin    : {ADMIN[1]} / {ADMIN_PASSWORD}")
    print(f"  employee : {', '.join(e[1] for e in EMPLOYEES)} / {EMPLOYEE_PASSWORD}")


if __name__ == "__main__":
    seed()