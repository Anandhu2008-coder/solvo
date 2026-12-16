"""Database abstraction for SOLVO: PostgreSQL (Supabase) when DATABASE_URL is set, SQLite locally.

This keeps local development and unit tests running zero-config on SQLite while
persisting all accounts, doubts, assessments and uploads permanently in Supabase
PostgreSQL when deployed on Render.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
import re
import sqlite3

try:
    import psycopg
    IntegrityError = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:  # local dev/test without psycopg installed
    psycopg = None
    IntegrityError = (sqlite3.IntegrityError,)


_PG_INSERT_RETURNING_TABLES = {
    "users", "subjects", "topics", "doubts", "supports", "chat_messages",
    "responses", "attachments", "assessments", "assessment_options",
    "attempts", "understanding_feedback", "clarification_requests",
    "notifications", "credit_transactions", "weekly_plan",
}


def utc_now_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_day_start_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d 00:00:00")


def _normalize_pg_url(url):
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if "sslmode=" not in url and "localhost" not in url and "127.0.0.1" not in url:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}sslmode=require"
    return url


def _replace_qmarks(sql):
    """Replace SQLite '?' placeholders with '%s' outside single-quoted string literals."""
    out = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate_pg_sql(sql, for_executemany=False):
    s = sql.strip()
    has_ignore = False
    m_ign = re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", s, flags=re.IGNORECASE)
    if m_ign:
        has_ignore = True
        s = "INSERT INTO " + s[m_ign.end():]
    s = _replace_qmarks(s)
    if has_ignore and "ON CONFLICT" not in s.upper():
        s = s.rstrip(";") + " ON CONFLICT DO NOTHING"
    needs_returning = False
    if not for_executemany and not has_ignore and "RETURNING" not in s.upper():
        m_ins = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", s, flags=re.IGNORECASE)
        if m_ins and m_ins.group(1).lower() in _PG_INSERT_RETURNING_TABLES:
            s = s.rstrip(";") + " RETURNING id"
            needs_returning = True
    return s, needs_returning


class DbRow:
    """Row compatible with sqlite3.Row: supports row['col'], row[0], dict(row), and iteration."""
    __slots__ = ("_cols", "_vals", "_map")

    def __init__(self, cols, vals):
        self._cols = tuple(cols)
        self._vals = tuple(
            v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v
            for v in vals
        )
        self._map = dict(zip(self._cols, self._vals))

    def keys(self):
        return self._cols

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._vals[key]
        return self._map[key]

    def get(self, key, default=None):
        return self._map.get(key, default)

    def __contains__(self, key):
        return key in self._map

    def __len__(self):
        return len(self._vals)

    def __iter__(self):
        return iter(self._vals)


class PgCursor:
    def __init__(self, cur, has_returning=False):
        self._cur = cur
        self.rowcount = cur.rowcount
        self.lastrowid = None
        if has_returning:
            row = cur.fetchone()
            if row is not None:
                self.lastrowid = row[0]

    def fetchone(self):
        if not self._cur.description:
            return None
        row = self._cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in self._cur.description]
        return DbRow(cols, row)

    def fetchall(self):
        if not self._cur.description:
            return []
        cols = [d[0] for d in self._cur.description]
        return [DbRow(cols, r) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class SqliteConnection:
    def __init__(self, path):
        self._con = sqlite3.connect(path, timeout=10)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON")

    def execute(self, sql, params=()):
        return self._con.execute(sql, params)

    def executemany(self, sql, seq):
        return self._con.executemany(sql, seq)

    def executescript(self, sql):
        return self._con.executescript(sql)

    @contextmanager
    def savepoint(self):
        yield

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._con.commit()
            else:
                self._con.rollback()
        finally:
            self._con.close()


class PgConnection:
    def __init__(self, dsn):
        if psycopg is None:
            raise RuntimeError("DATABASE_URL is set, but psycopg is not installed. Add psycopg[binary] to requirements.txt.")
        # prepare_threshold=None ensures compatibility with Supabase's PgBouncer transaction pooler (port 6543).
        self._con = psycopg.connect(dsn, prepare_threshold=None)
        self._con.execute("SET TIME ZONE 'UTC'")
        self._sp_seq = 0

    def execute(self, sql, params=()):
        pg_sql, needs_returning = _translate_pg_sql(sql)
        cur = self._con.execute(pg_sql, tuple(params) if not isinstance(params, (list, tuple)) else params)
        return PgCursor(cur, has_returning=needs_returning)

    def executemany(self, sql, seq):
        pg_sql, _ = _translate_pg_sql(sql, for_executemany=True)
        cur = self._con.cursor()
        cur.executemany(pg_sql, seq)
        return PgCursor(cur, has_returning=False)

    @contextmanager
    def savepoint(self):
        self._sp_seq += 1
        name = f"sp_{self._sp_seq}"
        self._con.execute(f"SAVEPOINT {name}")
        try:
            yield
        except Exception:
            self._con.execute(f"ROLLBACK TO SAVEPOINT {name}")
            raise
        else:
            self._con.execute(f"RELEASE SAVEPOINT {name}")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._con.commit()
            else:
                self._con.rollback()
        finally:
            self._con.close()


def is_postgres():
    return bool(os.environ.get("DATABASE_URL", "").strip())


def connect(sqlite_path):
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if dsn:
        return PgConnection(_normalize_pg_url(dsn))
    return SqliteConnection(sqlite_path)


def ensure_column(con, table, column, ddl):
    if isinstance(con, PgConnection):
        cols = [
            r["column_name"]
            for r in con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=?",
                (table,),
            )
        ]
        if column not in cols:
            pg_ddl = ddl.replace("BLOB", "BYTEA")
            con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {pg_ddl}")
    else:
        cols = [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]
        if column not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  email TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('student','teacher')), credits INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS subjects(
  id INTEGER PRIMARY KEY AUTOINCREMENT, department TEXT NOT NULL,
  semester INTEGER NOT NULL, name TEXT NOT NULL, teacher_id INTEGER NOT NULL,
  FOREIGN KEY(teacher_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS topics(
  id INTEGER PRIMARY KEY AUTOINCREMENT, subject_id INTEGER NOT NULL,
  title TEXT NOT NULL, status TEXT DEFAULT '',
  FOREIGN KEY(subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS doubts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
  subject_id INTEGER NOT NULL, question TEXT NOT NULL, identity_mode TEXT NOT NULL,
  classification TEXT NOT NULL, matched_topic TEXT, status TEXT DEFAULT 'Pending',
  teacher_reply TEXT, credits_awarded INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(student_id) REFERENCES users(id),
  FOREIGN KEY(subject_id) REFERENCES subjects(id)
);
CREATE TABLE IF NOT EXISTS supports(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doubt_id INTEGER NOT NULL,
  student_id INTEGER NOT NULL, UNIQUE(doubt_id, student_id),
  FOREIGN KEY(doubt_id) REFERENCES doubts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS chat_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
  subject_id INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','assistant')),
  content TEXT NOT NULL, analysis TEXT, doubt_id INTEGER,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(student_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY(subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS responses(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doubt_id INTEGER NOT NULL, teacher_id INTEGER NOT NULL,
  text TEXT DEFAULT '', status TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(doubt_id) REFERENCES doubts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doubt_id INTEGER, response_id INTEGER,
  uploader_id INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('image','audio','video')),
  stored_name TEXT NOT NULL UNIQUE, original_name TEXT, mime TEXT, size INTEGER,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(doubt_id) REFERENCES doubts(id) ON DELETE CASCADE,
  FOREIGN KEY(response_id) REFERENCES responses(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assessments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL, subject_id INTEGER NOT NULL,
  unit TEXT DEFAULT '', topic_title TEXT DEFAULT '', question TEXT NOT NULL, explanation TEXT DEFAULT '',
  deadline TEXT, audience TEXT NOT NULL DEFAULT 'askers' CHECK(audience IN ('askers','all')),
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published','closed')),
  source TEXT NOT NULL DEFAULT 'manual', created_at TEXT DEFAULT CURRENT_TIMESTAMP, published_at TEXT,
  FOREIGN KEY(subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assessment_options(
  id INTEGER PRIMARY KEY AUTOINCREMENT, assessment_id INTEGER NOT NULL, position INTEGER NOT NULL,
  text TEXT NOT NULL, is_correct INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY(assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assessment_doubts(
  assessment_id INTEGER NOT NULL, doubt_id INTEGER NOT NULL, PRIMARY KEY(assessment_id, doubt_id),
  FOREIGN KEY(assessment_id) REFERENCES assessments(id) ON DELETE CASCADE,
  FOREIGN KEY(doubt_id) REFERENCES doubts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS assessment_targets(
  assessment_id INTEGER NOT NULL, student_id INTEGER NOT NULL, PRIMARY KEY(assessment_id, student_id),
  FOREIGN KEY(assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS attempts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, assessment_id INTEGER NOT NULL, student_id INTEGER NOT NULL,
  option_id INTEGER NOT NULL, is_correct INTEGER NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(assessment_id, student_id),
  FOREIGN KEY(assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS understanding_feedback(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doubt_id INTEGER NOT NULL, student_id INTEGER NOT NULL,
  choice TEXT NOT NULL CHECK(choice IN ('understood','partial','examples','clarification')),
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(doubt_id) REFERENCES doubts(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS clarification_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doubt_id INTEGER, assessment_id INTEGER, student_id INTEGER NOT NULL,
  source TEXT NOT NULL, message TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(doubt_id) REFERENCES doubts(id) ON DELETE CASCADE,
  FOREIGN KEY(assessment_id) REFERENCES assessments(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, type TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT DEFAULT '', link TEXT DEFAULT '', is_read INTEGER NOT NULL DEFAULT 0,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS credit_transactions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, amount INTEGER NOT NULL,
  reason TEXT NOT NULL, ref_type TEXT NOT NULL, ref_id INTEGER NOT NULL,
  category TEXT NOT NULL DEFAULT 'participation', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(user_id, reason, ref_type, ref_id),
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS weekly_plan(
  id INTEGER PRIMARY KEY AUTOINCREMENT, subject_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
  plan_date TEXT NOT NULL, note TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(subject_id) REFERENCES subjects(id) ON DELETE CASCADE,
  FOREIGN KEY(topic_id) REFERENCES topics(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read, id);
CREATE INDEX IF NOT EXISTS idx_doubts_student ON doubts(student_id, subject_id);
CREATE INDEX IF NOT EXISTS idx_attach_doubt ON attachments(doubt_id);
CREATE INDEX IF NOT EXISTS idx_attach_resp ON attachments(response_id);
"""


_PG_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS users(
      id SERIAL PRIMARY KEY, name TEXT NOT NULL,
      email TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
      role TEXT NOT NULL CHECK(role IN ('student','teacher')), credits INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS subjects(
      id SERIAL PRIMARY KEY, department TEXT NOT NULL,
      semester INTEGER NOT NULL, name TEXT NOT NULL, teacher_id INTEGER NOT NULL REFERENCES users(id),
      description TEXT DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS topics(
      id SERIAL PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
      title TEXT NOT NULL, status TEXT DEFAULT '', prerequisites TEXT DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS doubts(
      id SERIAL PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id),
      subject_id INTEGER NOT NULL REFERENCES subjects(id), question TEXT NOT NULL, identity_mode TEXT NOT NULL,
      classification TEXT NOT NULL, matched_topic TEXT, status TEXT DEFAULT 'Pending',
      teacher_reply TEXT, credits_awarded INTEGER DEFAULT 0, ai_analysis TEXT, source TEXT DEFAULT 'form',
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS supports(
      id SERIAL PRIMARY KEY, doubt_id INTEGER NOT NULL REFERENCES doubts(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL, UNIQUE(doubt_id, student_id)
    )""",
    """CREATE TABLE IF NOT EXISTS chat_messages(
      id SERIAL PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
      role TEXT NOT NULL CHECK(role IN ('user','assistant')),
      content TEXT NOT NULL, analysis TEXT, doubt_id INTEGER,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS responses(
      id SERIAL PRIMARY KEY, doubt_id INTEGER NOT NULL REFERENCES doubts(id) ON DELETE CASCADE,
      teacher_id INTEGER NOT NULL, text TEXT DEFAULT '', status TEXT,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS attachments(
      id SERIAL PRIMARY KEY, doubt_id INTEGER REFERENCES doubts(id) ON DELETE CASCADE,
      response_id INTEGER REFERENCES responses(id) ON DELETE CASCADE,
      uploader_id INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('image','audio','video')),
      stored_name TEXT NOT NULL UNIQUE, original_name TEXT, mime TEXT, size INTEGER,
      storage TEXT DEFAULT 'local', file_data BYTEA,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS assessments(
      id SERIAL PRIMARY KEY, teacher_id INTEGER NOT NULL,
      subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
      unit TEXT DEFAULT '', topic_title TEXT DEFAULT '', question TEXT NOT NULL, explanation TEXT DEFAULT '',
      deadline TEXT, audience TEXT NOT NULL DEFAULT 'askers' CHECK(audience IN ('askers','all')),
      status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published','closed')),
      source TEXT NOT NULL DEFAULT 'manual', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, published_at TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS assessment_options(
      id SERIAL PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
      position INTEGER NOT NULL, text TEXT NOT NULL, is_correct INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS assessment_doubts(
      assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
      doubt_id INTEGER NOT NULL REFERENCES doubts(id) ON DELETE CASCADE,
      PRIMARY KEY(assessment_id, doubt_id)
    )""",
    """CREATE TABLE IF NOT EXISTS assessment_targets(
      assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL, PRIMARY KEY(assessment_id, student_id)
    )""",
    """CREATE TABLE IF NOT EXISTS attempts(
      id SERIAL PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL, option_id INTEGER NOT NULL, is_correct INTEGER NOT NULL,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(assessment_id, student_id)
    )""",
    """CREATE TABLE IF NOT EXISTS understanding_feedback(
      id SERIAL PRIMARY KEY, doubt_id INTEGER NOT NULL REFERENCES doubts(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL,
      choice TEXT NOT NULL CHECK(choice IN ('understood','partial','examples','clarification')),
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS clarification_requests(
      id SERIAL PRIMARY KEY, doubt_id INTEGER REFERENCES doubts(id) ON DELETE CASCADE,
      assessment_id INTEGER REFERENCES assessments(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL, source TEXT NOT NULL, message TEXT DEFAULT '',
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS notifications(
      id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      type TEXT NOT NULL, title TEXT NOT NULL, body TEXT DEFAULT '', link TEXT DEFAULT '',
      is_read INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS credit_transactions(
      id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      amount INTEGER NOT NULL, reason TEXT NOT NULL, ref_type TEXT NOT NULL, ref_id INTEGER NOT NULL,
      category TEXT NOT NULL DEFAULT 'participation', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      UNIQUE(user_id, reason, ref_type, ref_id)
    )""",
    """CREATE TABLE IF NOT EXISTS weekly_plan(
      id SERIAL PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
      topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
      plan_date TEXT NOT NULL, note TEXT DEFAULT '', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""",
    "CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read, id)",
    "CREATE INDEX IF NOT EXISTS idx_doubts_student ON doubts(student_id, subject_id)",
    "CREATE INDEX IF NOT EXISTS idx_attach_doubt ON attachments(doubt_id)",
    "CREATE INDEX IF NOT EXISTS idx_attach_resp ON attachments(response_id)",
]


def init_db(sqlite_path):
    with connect(sqlite_path) as con:
        if isinstance(con, PgConnection):
            # Advisory lock prevents concurrent gunicorn workers from racing on initial DDL.
            con.execute("SELECT pg_advisory_xact_lock(765861)")
            for stmt in _PG_STATEMENTS:
                con.execute(stmt)
            ensure_column(con, "attachments", "storage", "TEXT DEFAULT 'local'")
            ensure_column(con, "attachments", "file_data", "BYTEA")
            con.execute("UPDATE topics SET status='planned_later' WHERE status='planned'")
        else:
            con.executescript(_SQLITE_SCHEMA)
            ensure_column(con, "subjects", "description", "TEXT DEFAULT ''")
            ensure_column(con, "topics", "prerequisites", "TEXT DEFAULT ''")
            ensure_column(con, "doubts", "ai_analysis", "TEXT")
            ensure_column(con, "doubts", "source", "TEXT DEFAULT 'form'")
            ensure_column(con, "attachments", "storage", "TEXT DEFAULT 'local'")
            ensure_column(con, "attachments", "file_data", "BLOB")
            con.execute("UPDATE topics SET status='planned_later' WHERE status='planned'")
