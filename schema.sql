-- ELCMS schema. Safe to run repeatedly: nothing is dropped or altered.
-- Note: CREATE TABLE IF NOT EXISTS never modifies an existing table.
-- Foreign keys are enforced per connection (see database.get_db()).

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL CHECK (length(trim(name)) > 0),
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE
                       CHECK (length(trim(email)) > 0),
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'employee'
                       CHECK (role IN ('admin', 'employee')),
    department    TEXT,
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS courses (
    id                  INTEGER PRIMARY KEY,
    title               TEXT NOT NULL CHECK (length(trim(title)) > 0),
    description         TEXT NOT NULL CHECK (length(trim(description)) > 0),
    content             TEXT NOT NULL CHECK (length(trim(content)) > 0),
    category            TEXT NOT NULL
                             CHECK (category IN ('skill', 'compliance')),
    certificate_enabled INTEGER NOT NULL DEFAULT 0
                             CHECK (certificate_enabled IN (0, 1)),
    -- NULL = non-expiring certificate. Range: 1 day to 10 years.
    validity_days       INTEGER
                             CHECK (validity_days IS NULL
                                    OR validity_days BETWEEN 1 AND 3650),
    created_by          INTEGER NOT NULL REFERENCES users (id),
    created_at          DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- A validity period only makes sense if certificates are issued.
    CHECK (certificate_enabled = 1 OR validity_days IS NULL)
);

CREATE TABLE IF NOT EXISTS enrollments (
    id                 INTEGER PRIMARY KEY,
    user_id            INTEGER NOT NULL REFERENCES users (id),
    course_id          INTEGER NOT NULL REFERENCES courses (id),
    assigned_at        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    due_date           DATE,
    status             TEXT NOT NULL DEFAULT 'not_started'
                            CHECK (status IN ('not_started', 'in_progress',
                                              'learning_completed', 'completed')),
    completed_at       DATETIME,
    renewal_started_at DATETIME DEFAULT NULL,
    UNIQUE (user_id, course_id)
);

CREATE TABLE IF NOT EXISTS assessments (
    id            INTEGER PRIMARY KEY,
    course_id     INTEGER NOT NULL UNIQUE REFERENCES courses (id),
    title         TEXT NOT NULL CHECK (length(trim(title)) > 0),
    passing_score INTEGER NOT NULL DEFAULT 70
                       CHECK (passing_score BETWEEN 1 AND 100),
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS questions (
    id             INTEGER PRIMARY KEY,
    assessment_id  INTEGER NOT NULL REFERENCES assessments (id),
    question_text  TEXT NOT NULL CHECK (length(trim(question_text)) > 0),
    option_a       TEXT NOT NULL CHECK (length(trim(option_a)) > 0),
    option_b       TEXT NOT NULL CHECK (length(trim(option_b)) > 0),
    option_c       TEXT NOT NULL CHECK (length(trim(option_c)) > 0),
    option_d       TEXT NOT NULL CHECK (length(trim(option_d)) > 0),
    correct_option TEXT NOT NULL CHECK (correct_option IN ('A', 'B', 'C', 'D'))
);

CREATE TABLE IF NOT EXISTS results (
    id              INTEGER PRIMARY KEY,
    enrollment_id   INTEGER NOT NULL REFERENCES enrollments (id),
    assessment_id   INTEGER NOT NULL REFERENCES assessments (id),
    correct_answers INTEGER NOT NULL CHECK (correct_answers >= 0),
    total_questions INTEGER NOT NULL CHECK (total_questions > 0),
    score           REAL NOT NULL CHECK (score >= 0 AND score <= 100),
    passed          INTEGER NOT NULL CHECK (passed IN (0, 1)),
    attempted_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (correct_answers <= total_questions)
);

CREATE TABLE IF NOT EXISTS certifications (
    id               INTEGER PRIMARY KEY,
    certificate_code TEXT NOT NULL UNIQUE
                          CHECK (length(trim(certificate_code)) > 0),
    result_id        INTEGER NOT NULL UNIQUE REFERENCES results (id),
    issued_date      DATE NOT NULL DEFAULT CURRENT_DATE,
    expiry_date      DATE,   -- NULL = non-expiring
    CHECK (expiry_date IS NULL OR expiry_date >= issued_date)
);

-- Indexes. UNIQUE constraints (users.email, enrollments(user_id, course_id),
-- assessments.course_id, certifications.result_id / certificate_code)
-- already create their own indexes, so they are not repeated here.
CREATE INDEX IF NOT EXISTS idx_users_role            ON users (role);
CREATE INDEX IF NOT EXISTS idx_courses_category      ON courses (category);
CREATE INDEX IF NOT EXISTS idx_enrollments_course    ON enrollments (course_id);
CREATE INDEX IF NOT EXISTS idx_enrollments_status    ON enrollments (status);
CREATE INDEX IF NOT EXISTS idx_enrollments_due_date  ON enrollments (due_date);
CREATE INDEX IF NOT EXISTS idx_questions_assessment  ON questions (assessment_id);
CREATE INDEX IF NOT EXISTS idx_results_enrollment    ON results (enrollment_id, attempted_at);
CREATE INDEX IF NOT EXISTS idx_results_assessment    ON results (assessment_id);
CREATE INDEX IF NOT EXISTS idx_certifications_expiry ON certifications (expiry_date);