from flask import (Flask, render_template, request, redirect, url_for, session, jsonify, flash,
                   send_from_directory, abort)
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3, os, json
from datetime import datetime, timezone, date
from functools import wraps

import ai
import analytics
import media
import services
from services import notify, FEEDBACK_CHOICES


def load_dotenv(path):
    """Tiny .env loader (KEY=value per line) so no extra dependency is needed."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-development-secret")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  MAX_CONTENT_LENGTH=150 * 1024 * 1024)
DB = os.environ.get("SILENT_STRUGGLE_DB", os.path.join(BASE_DIR, "silent_struggle.db"))
UPLOAD_DIR = os.environ.get("SOLVO_UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)

CHAT_LIMIT_PER_HOUR = 40     # AI calls per student per hour (chat + form)
TOPIC_STATUSES = ("", "not_started", "current", "completed", "planned_week", "planned_later")
DOUBT_STATUS = {"answered": "Answered", "resolved": "Resolved", "needs_details": "Needs Details"}
EMPTY_PROGRESS_MESSAGE = ("No teaching progress has been added yet. Update your teaching progress to help SOLVO "
                          "provide more relevant doubt analysis.")


def db():
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def ensure_column(con, table, column, ddl):
    cols = [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db():
    with db() as con:
        con.executescript("""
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
        -- ---- v2: multimedia, responses, assessments, feedback, notifications, credit ledger, planner ----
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
        """)
        # Upgrade databases created by earlier versions.
        ensure_column(con, "subjects", "description", "TEXT DEFAULT ''")
        ensure_column(con, "topics", "prerequisites", "TEXT DEFAULT ''")
        ensure_column(con, "doubts", "ai_analysis", "TEXT")
        ensure_column(con, "doubts", "source", "TEXT DEFAULT 'form'")
        con.execute("UPDATE topics SET status='planned_later' WHERE status='planned'")


# ----------------------------------------------------------------------------- small helpers
def err(msg, code=400):
    return jsonify(error=msg), code


def xhr_ok():
    return request.headers.get("X-Requested-With") == "solvo"


@app.before_request
def csrf_guard():
    """State-changing API calls must be JSON or carry our custom header; a cross-site HTML form can do neither."""
    if request.method in ("POST", "PUT", "DELETE") and request.path.startswith("/api/"):
        if not (request.is_json or xhr_ok()):
            return err("Invalid request.", 400)


@app.errorhandler(413)
def too_large(_):
    return err("The upload is too large. Please reduce the file sizes and try again.", 413)


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify(error="Please log in again."), 401
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def role_required(role):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                if request.path.startswith("/api/"):
                    return jsonify(error="Please log in again."), 401
                return redirect(url_for("login"))
            if session.get("role") != role:
                if request.path.startswith("/api/"):
                    return jsonify(error="Not allowed."), 403
                return redirect(url_for("home"))
            return fn(*args, **kwargs)
        return wrapper
    return deco


def parse_topic_lines(text):
    """'Linked Lists | Arrays, Pointers' -> ('Linked Lists', 'Arrays, Pointers')"""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        title, _, pre = line.partition("|")
        title = title.strip()
        if title:
            out.append((title[:200], pre.strip()[:300]))
    return out


def public_analysis(a):
    """Analysis without the (large) chat reply, as stored and shown to teachers."""
    return {k: v for k, v in a.items() if k != "reply"}


def allow_ai(con, student_id):
    n = con.execute("""SELECT
        (SELECT COUNT(*) FROM chat_messages WHERE student_id=? AND role='user' AND created_at>datetime('now','-1 hour'))
      + (SELECT COUNT(*) FROM doubts WHERE student_id=? AND source='form' AND created_at>datetime('now','-1 hour'))
      """, (student_id, student_id)).fetchone()[0]
    return n < CHAT_LIMIT_PER_HOUR


def parse_iso(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def deadline_passed(a):
    d = parse_iso(a["deadline"]) if a["deadline"] else None
    return bool(d and d < datetime.now(timezone.utc))


def create_doubt(con, student_id, subject_id, question, identity, analysis, source):
    """Insert a doubt (with duplicate protection), award credits and notify the teacher.
    Returns (state, credits, doubt_id). Credits are identical for anonymous and identified doubts."""
    normalized = " ".join(question.lower().split())
    old = con.execute("SELECT id FROM doubts WHERE student_id=? AND subject_id=? AND lower(trim(question))=?",
                      (student_id, subject_id, normalized)).fetchone()
    if old:
        return "duplicate", 0, old["id"]
    cur = con.execute("""INSERT INTO doubts(student_id,subject_id,question,identity_mode,classification,matched_topic,ai_analysis,source)
                         VALUES(?,?,?,?,?,?,?,?)""",
                      (student_id, subject_id, question, identity, analysis["classification"],
                       analysis["matched_topic"], json.dumps(public_analysis(analysis)), source))
    did = cur.lastrowid
    earned = 0
    if analysis["credit_eligible"]:
        n = con.execute("""SELECT COUNT(*) FROM credit_transactions WHERE user_id=? AND category='participation'
                           AND reason IN ('doubt_first','doubt_extra') AND date(created_at)=date('now')""",
                        (student_id,)).fetchone()[0]
        reason, amount = ("doubt_first", services.FIRST_DOUBT_CREDITS) if n == 0 else ("doubt_extra", services.EXTRA_DOUBT_CREDITS)
        earned = services.award(con, student_id, amount, reason, "doubt", did)
        con.execute("UPDATE doubts SET credits_awarded=? WHERE id=?", (earned, did))
    subj = con.execute("SELECT name,teacher_id FROM subjects WHERE id=?", (subject_id,)).fetchone()
    summary = analysis.get("teacher_summary") or question
    notify(con, subj["teacher_id"], "new_doubt", "New student doubt received", f"{subj['name']}: {summary}"[:300], "#inbox")
    return "ok", earned, did


def doubt_view(row):
    d = dict(row)
    try:
        d["analysis"] = json.loads(d.get("ai_analysis") or "null")
    except ValueError:
        d["analysis"] = None
    return d


def attachment_list(con, doubt_id=None, response_id=None, anonymous=False):
    if response_id is not None:
        rows = con.execute("SELECT id,kind,original_name,size FROM attachments WHERE response_id=? ORDER BY id", (response_id,)).fetchall()
    else:
        rows = con.execute("SELECT id,kind,original_name,size FROM attachments WHERE doubt_id=? ORDER BY id", (doubt_id,)).fetchall()
    out = []
    for i, r in enumerate(rows, 1):
        # file names can reveal a student's identity, so teachers see neutral labels for anonymous doubts
        name = f"{r['kind'].capitalize()} {i}" if anonymous else (r["original_name"] or f"{r['kind'].capitalize()} {i}")
        out.append({"id": r["id"], "kind": r["kind"], "name": name, "size": r["size"], "url": f"/files/{r['id']}"})
    return out


def response_list(con, doubt_id):
    out = []
    for r in con.execute("SELECT id,text,status,created_at FROM responses WHERE doubt_id=? ORDER BY id", (doubt_id,)):
        out.append({"id": r["id"], "text": r["text"], "status": r["status"], "created_at": r["created_at"],
                    "attachments": attachment_list(con, response_id=r["id"])})
    return out


def latest_feedback(con, doubt_id, student_id):
    r = con.execute("SELECT choice,created_at FROM understanding_feedback WHERE doubt_id=? AND student_id=? ORDER BY id DESC LIMIT 1",
                    (doubt_id, student_id)).fetchone()
    return {"choice": r["choice"], "text": FEEDBACK_CHOICES[r["choice"]], "at": r["created_at"]} if r else None


def visible_assessment(con, aid, uid):
    return con.execute("""SELECT a.*, s.name subject_name FROM assessments a JOIN subjects s ON s.id=a.subject_id
        WHERE a.id=? AND a.status IN ('published','closed')
          AND (a.audience='all' OR EXISTS(SELECT 1 FROM assessment_targets t WHERE t.assessment_id=a.id AND t.student_id=?))""",
                       (aid, uid)).fetchone()


def assessment_state(a, attempt):
    if attempt:
        return "completed"
    if a["status"] == "closed" or deadline_passed(a):
        return "expired"
    return "pending"


def assessment_card(con, a, uid):
    at = con.execute("SELECT is_correct FROM attempts WHERE assessment_id=? AND student_id=?", (a["id"], uid)).fetchone()
    return {"id": a["id"], "question": a["question"], "subject": a["subject_name"], "topic": a["topic_title"],
            "unit": a["unit"], "deadline": a["deadline"], "state": assessment_state(a, at),
            "is_correct": None if not at else bool(at["is_correct"]),
            "label": None if not at else ("Concept Understood" if at["is_correct"] else "Further Clarification Required")}


def student_doubt_json(con, r, uid):
    d = doubt_view(r)
    a = con.execute("""SELECT a.*, s.name subject_name FROM assessments a JOIN assessment_doubts ad ON ad.assessment_id=a.id
        JOIN subjects s ON s.id=a.subject_id WHERE ad.doubt_id=? AND a.status IN ('published','closed')
          AND (a.audience='all' OR EXISTS(SELECT 1 FROM assessment_targets t WHERE t.assessment_id=a.id AND t.student_id=?))
        ORDER BY a.id DESC LIMIT 1""", (d["id"], uid)).fetchone()
    assessment = assessment_card(con, a, uid) if a else None
    clar = con.execute("SELECT message,created_at FROM clarification_requests WHERE doubt_id=? AND source='followup' ORDER BY id",
                       (d["id"],)).fetchall()
    an = d["analysis"] or {}
    return {"id": d["id"], "subject": d["subject_name"], "question": d["question"], "status": d["status"],
            "classification": d["classification"], "matched_topic": d["matched_topic"],
            "identity_mode": d["identity_mode"], "credits": d["credits_awarded"], "created_at": d["created_at"],
            "prerequisites": an.get("prerequisites") or [],
            "attachments": attachment_list(con, doubt_id=d["id"]),
            "responses": response_list(con, d["id"]),
            "followups": [{"message": c["message"], "at": c["created_at"]} for c in clar],
            "assessment": assessment,
            "show_feedback": d["status"] == "Resolved" and assessment is None,
            "feedback": latest_feedback(con, d["id"], uid),
            "can_follow_up": d["status"] in ("Answered", "Resolved", "Needs Details")}


def teacher_doubt_json(con, r):
    """Teacher-facing doubt. Whitelisted fields only: an anonymous student's id and name never leave the server."""
    d = doubt_view(r)
    anon = d["identity_mode"] == "anonymous"
    a = d["analysis"]
    fb = latest_feedback(con, d["id"], d["student_id"])
    clar = con.execute("SELECT source,message,created_at FROM clarification_requests WHERE doubt_id=? ORDER BY id", (d["id"],)).fetchall()
    ass = con.execute("""SELECT a.id,a.status,a.question,
              (SELECT is_correct FROM attempts t WHERE t.assessment_id=a.id AND t.student_id=?) AS res
              FROM assessments a JOIN assessment_doubts ad ON ad.assessment_id=a.id WHERE ad.doubt_id=? ORDER BY a.id DESC LIMIT 1""",
                      (d["student_id"], d["id"])).fetchone()
    return {"id": d["id"], "subject": d["subject_name"], "subject_id": d["subject_id"], "question": d["question"],
            "status": d["status"], "classification": d["classification"], "matched_topic": d["matched_topic"],
            "student": "Anonymous student" if anon else d["student_name"], "anonymous": anon,
            "source": d["source"], "created_at": d["created_at"],
            "analysis": None if not a else {k: a.get(k) for k in
                ("mode", "teacher_summary", "reasoning", "prereq_gaps", "prerequisites", "topic_status")},
            "attachments": attachment_list(con, doubt_id=d["id"], anonymous=anon),
            "responses": response_list(con, d["id"]),
            "feedback": fb, "followups": [{"source": c["source"], "message": c["message"], "at": c["created_at"]} for c in clar],
            "assessment": None if not ass else {"id": ass["id"], "status": ass["status"],
                "result": None if ass["res"] is None else ("Concept Understood" if ass["res"] else "Further Clarification Required")}}


@app.template_filter("pretty_status")
def pretty_status(s):
    return {"completed": "completed", "current": "currently teaching", "planned": "planned for later",
            "planned_week": "planned for this week", "planned_later": "planned for later",
            "not_started": "not started", "assumed": "assumed prior knowledge",
            "untracked": "progress not entered", "": "progress not entered"}.get(s, s)


# ----------------------------------------------------------------------------- auth + pages
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("home"))
    return render_template("landing.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "student")
        if not name or not email or len(password) < 8 or role not in ("student", "teacher"):
            flash("Enter all details. Password must be at least 8 characters.")
            return redirect(url_for("register"))
        try:
            with db() as con:
                # A new teacher starts with NO subjects, topics, progress or weekly plan.
                con.execute("INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)",
                            (name, email, generate_password_hash(password), role))
            flash("Account created. Please sign in.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("That email is already registered.")
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE email=?",
                               (request.form.get("email", "").strip().lower(),)).fetchone()
        if user and check_password_hash(user["password"], request.form.get("password", "")):
            session.clear()
            session.update(user_id=user["id"], name=user["name"], role=user["role"])
            return redirect(url_for("home"))
        flash("Incorrect email or password.")
    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/home")
@login_required
def home():
    with db() as con:
        if session["role"] == "student":
            subjects = con.execute("SELECT * FROM subjects ORDER BY department,semester,name").fetchall()
            credits = services.credits_of(con, session["user_id"])
            total = con.execute("SELECT COUNT(*) FROM doubts WHERE student_id=?", (session["user_id"],)).fetchone()[0]
            return render_template("student.html", subjects=subjects, credits=credits, doubt_total=total,
                                   ai_enabled=ai.ai_enabled(), ai_model=ai.model_name())
        subjects = con.execute("SELECT * FROM subjects WHERE teacher_id=?", (session["user_id"],)).fetchall()
        return render_template("teacher.html", subjects=subjects, empty_message=EMPTY_PROGRESS_MESSAGE)


@app.route("/analytics")
@role_required("student")
def analytics_page():
    return render_template("analytics.html")


# ----------------------------------------------------------------------------- subjects, syllabus, progress
@app.route("/subject/create", methods=["POST"])
@role_required("teacher")
def create_subject():
    dept = request.form.get("department", "CSE").strip()
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()[:1000]
    topics = parse_topic_lines(request.form.get("topics", ""))
    try:
        semester = int(request.form.get("semester", "1"))
    except ValueError:
        semester = 1
    if not name or not topics:
        flash("Add a subject name and at least one syllabus topic.")
        return redirect(url_for("home"))
    with db() as con:
        cur = con.execute("INSERT INTO subjects(department,semester,name,teacher_id,description) VALUES(?,?,?,?,?)",
                          (dept, semester, name, session["user_id"], description))
        # status '' = teaching progress not entered yet; the teacher must set it manually.
        con.executemany("INSERT INTO topics(subject_id,title,status,prerequisites) VALUES(?,?,'',?)",
                        [(cur.lastrowid, t, p) for t, p in topics])
    flash("Subject and syllabus topics added. Teaching progress is empty until you update it.")
    return redirect(url_for("home"))


@app.route("/subject/<int:sid>/progress", methods=["POST"])
@role_required("teacher")
def update_progress(sid):
    with db() as con:
        owner = con.execute("SELECT id FROM subjects WHERE id=? AND teacher_id=?", (sid, session["user_id"])).fetchone()
        if not owner:
            return "Not found", 404
        for key, value in request.form.items():
            try:
                if key.startswith("topic_") and value in TOPIC_STATUSES:
                    con.execute("UPDATE topics SET status=? WHERE id=? AND subject_id=?", (value, int(key[6:]), sid))
                elif key.startswith("prereq_"):
                    con.execute("UPDATE topics SET prerequisites=? WHERE id=? AND subject_id=?",
                                (value.strip()[:300], int(key[7:]), sid))
            except ValueError:
                continue
    flash("Teaching progress updated.")
    return redirect(url_for("home"))


@app.route("/api/subject/<int:sid>/topics")
@login_required
def get_topics(sid):
    with db() as con:
        subject = con.execute("SELECT * FROM subjects WHERE id=?", (sid,)).fetchone()
        if not subject:
            return jsonify(error="Subject not found"), 404
        topics = con.execute("SELECT id,title,status,prerequisites FROM topics WHERE subject_id=? ORDER BY id",
                             (sid,)).fetchall()
    subj = dict(subject)
    if session.get("role") != "teacher":
        subj.pop("teacher_id", None)
    return jsonify(subject=subj, topics=[dict(t) for t in topics],
                   progress_entered=any(t["status"] for t in topics))


# ----- weekly planner (starts empty) -----
@app.route("/api/teacher/plan")
@role_required("teacher")
def plan_list():
    with db() as con:
        rows = con.execute("""SELECT p.id,p.plan_date,p.note,t.title topic,s.name subject,s.id subject_id
            FROM weekly_plan p JOIN topics t ON t.id=p.topic_id JOIN subjects s ON s.id=p.subject_id
            WHERE s.teacher_id=? ORDER BY p.plan_date,p.id""", (session["user_id"],)).fetchall()
    return jsonify(entries=[dict(r) for r in rows])


@app.route("/api/teacher/plan", methods=["POST"])
@role_required("teacher")
def plan_add():
    b = request.get_json(silent=True) or {}
    try:
        sid, tid = int(b.get("subject_id")), int(b.get("topic_id"))
        day = date.fromisoformat(str(b.get("plan_date")))
    except (TypeError, ValueError):
        return err("Choose a subject, a topic and a valid date.")
    with db() as con:
        ok = con.execute("""SELECT 1 FROM topics t JOIN subjects s ON s.id=t.subject_id
                            WHERE t.id=? AND s.id=? AND s.teacher_id=?""", (tid, sid, session["user_id"])).fetchone()
        if not ok:
            return err("Topic not found.", 404)
        cur = con.execute("INSERT INTO weekly_plan(subject_id,topic_id,plan_date,note) VALUES(?,?,?,?)",
                          (sid, tid, day.isoformat(), str(b.get("note", "")).strip()[:200]))
    return jsonify(ok=True, id=cur.lastrowid)


@app.route("/api/teacher/plan/<int:pid>/delete", methods=["POST"])
@role_required("teacher")
def plan_delete(pid):
    with db() as con:
        con.execute("""DELETE FROM weekly_plan WHERE id=? AND subject_id IN (SELECT id FROM subjects WHERE teacher_id=?)""",
                    (pid, session["user_id"]))
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- doubts (form, legacy)
@app.route("/doubt/submit", methods=["POST"])
@role_required("student")
def submit_doubt():
    question = request.form.get("question", "").strip()
    sid = request.form.get("subject_id", "")
    identity = request.form.get("identity_mode", "anonymous")
    if len(question) < 8 or identity not in ("anonymous", "identified"):
        flash("Please enter a meaningful question and choose how your identity is shown.")
        return redirect(url_for("home"))
    with db() as con:
        subject = con.execute("SELECT * FROM subjects WHERE id=?", (sid,)).fetchone()
        if not subject:
            flash("Please select a valid subject.")
            return redirect(url_for("home"))
        normalized = " ".join(question.lower().split())
        if con.execute("SELECT id FROM doubts WHERE student_id=? AND subject_id=? AND lower(trim(question))=?",
                       (session["user_id"], sid, normalized)).fetchone():
            flash("You already submitted this doubt. You can follow its status in My Doubts.")
            return redirect(url_for("home"))
        topics = con.execute("SELECT * FROM topics WHERE subject_id=? ORDER BY id", (sid,)).fetchall()
        analysis = ai.analyze(subject, topics, question, use_ai=allow_ai(con, session["user_id"]))
        _, earned, _ = create_doubt(con, session["user_id"], int(sid), question, identity, analysis, "form")
    flash(f"Doubt submitted. You earned {earned} credits." if earned
          else "Doubt submitted for teacher review. No credits were awarded for this one.")
    return redirect(url_for("home"))


@app.route("/doubt/<int:did>/reply", methods=["POST"])
@role_required("teacher")
def reply(did):
    answer = request.form.get("reply", "").strip()
    with db() as con:
        doubt = con.execute("""SELECT d.* FROM doubts d JOIN subjects s ON s.id=d.subject_id
                               WHERE d.id=? AND s.teacher_id=?""", (did, session["user_id"])).fetchone()
        if not doubt:
            return "Not found", 404
        if answer:
            add_response(con, doubt, session["user_id"], answer, "answered", [])
    flash("Reply sent.")
    return redirect(url_for("home"))


def add_response(con, doubt, teacher_id, text, status_key, saved):
    """Store a teacher response (+ attachments), update the doubt and notify the student."""
    cur = con.execute("INSERT INTO responses(doubt_id,teacher_id,text,status) VALUES(?,?,?,?)",
                      (doubt["id"], teacher_id, text, DOUBT_STATUS[status_key]))
    rid = cur.lastrowid
    for m in saved:
        con.execute("""INSERT INTO attachments(response_id,uploader_id,kind,stored_name,original_name,mime,size)
                       VALUES(?,?,?,?,?,?,?)""", (rid, teacher_id, m["kind"], m["stored_name"], m["original_name"], m["mime"], m["size"]))
    con.execute("UPDATE doubts SET status=?, teacher_reply=COALESCE(NULLIF(?,''),teacher_reply) WHERE id=?",
                (DOUBT_STATUS[status_key], text, doubt["id"]))
    sid = doubt["student_id"]
    snippet = (text or "The teacher shared an attachment.")[:140]
    if status_key == "needs_details":
        notify(con, sid, "clarification_requested", "Further clarification is requested",
               snippet, "#doubts")
    else:
        notify(con, sid, "teacher_response", "Your teacher has responded to your doubt", snippet, "#doubts")
        if status_key == "resolved":
            notify(con, sid, "doubt_resolved", "Your doubt has been resolved",
                   "Check the understanding activity linked to this doubt.", "#doubts")
    return rid


@app.route("/doubt/<int:did>/support", methods=["POST"])
@role_required("student")
def support(did):
    with db() as con:
        state, _ = do_support(con, did, session["user_id"])
    if state == "missing":
        return "Not found", 404
    flash({"ok": "You marked that you have the same doubt.", "own": "That is your own doubt.",
           "dup": "You have already supported this doubt."}[state])
    return redirect(url_for("home"))


def do_support(con, did, uid):
    doubt = con.execute("SELECT id,student_id FROM doubts WHERE id=?", (did,)).fetchone()
    if not doubt:
        return "missing", 0
    if doubt["student_id"] == uid:
        return "own", 0
    try:
        con.execute("INSERT INTO supports(doubt_id,student_id) VALUES(?,?)", (did, uid))
    except sqlite3.IntegrityError:
        return "dup", 0
    today = con.execute("""SELECT COUNT(*) FROM credit_transactions WHERE user_id=? AND reason='helpful'
                           AND date(created_at)=date('now')""", (uid,)).fetchone()[0]
    earned = 0
    if today < services.HELPFUL_PER_DAY:
        earned = services.award(con, uid, services.HELPFUL_CREDITS, "helpful", "doubt", did)
    return "ok", earned


@app.route("/api/doubt/<int:did>/support", methods=["POST"])
@role_required("student")
def api_support(did):
    with db() as con:
        state, earned = do_support(con, did, session["user_id"])
        credits = services.credits_of(con, session["user_id"])
    if state == "missing":
        return err("Doubt not found.", 404)
    msg = {"ok": "Thanks. Your teacher will see that others share this doubt.", "own": "That is your own doubt.",
           "dup": "You have already marked this doubt."}[state]
    return jsonify(ok=state == "ok", message=msg, earned=earned, credits=credits)


@app.route("/api/class-doubts")
@role_required("student")
def class_doubts():
    sid = request.args.get("subject_id", type=int)
    with db() as con:
        rows = con.execute("""SELECT d.id,d.question,d.matched_topic,
                   (SELECT COUNT(*) FROM supports x WHERE x.doubt_id=d.id) AS supports
            FROM doubts d WHERE d.subject_id=? AND d.student_id<>? AND d.classification LIKE 'Syllabus-related%'
              AND NOT EXISTS(SELECT 1 FROM supports y WHERE y.doubt_id=d.id AND y.student_id=?)
            ORDER BY supports DESC, d.id DESC LIMIT 6""", (sid, session["user_id"], session["user_id"])).fetchall()
    return jsonify(doubts=[{"id": r["id"], "question": r["question"][:220], "topic": r["matched_topic"],
                            "supports": r["supports"]} for r in rows])


# ----------------------------------------------------------------------------- multimedia doubt submission
@app.route("/api/doubt/submit", methods=["POST"])
@role_required("student")
def api_submit_doubt():
    uid = session["user_id"]
    question = request.form.get("question", "").strip()
    sid = request.form.get("subject_id", type=int)
    identity = request.form.get("identity_mode", "anonymous")
    images = [f for f in request.files.getlist("images") if f and f.filename]
    voice = request.files.get("voice")
    voice = voice if voice is not None and voice.filename else None
    if identity not in ("anonymous", "identified"):
        return err("Please choose how your identity is shown.")
    if len(question) < 8:
        return err("Please describe your doubt in at least a few words. Images and voice messages are optional extras.")
    if len(question) > ai.MAX_QUESTION_CHARS:
        return err(f"Please keep your question under {ai.MAX_QUESTION_CHARS} characters.")
    if len(images) > media.MAX_DOUBT_IMAGES:
        return err(f"You can attach up to {media.MAX_DOUBT_IMAGES} images to one doubt.")
    saved = []
    try:
        for f in images:
            saved.append(media.save_upload(f, UPLOAD_DIR, {"image"}))
        if voice:
            saved.append(media.save_upload(voice, UPLOAD_DIR, {"audio"}))
        with db() as con:
            subject = con.execute("SELECT * FROM subjects WHERE id=?", (sid,)).fetchone()
            if not subject:
                media.cleanup(UPLOAD_DIR, saved)
                return err("Please select a valid subject.")
            normalized = " ".join(question.lower().split())
            if con.execute("SELECT id FROM doubts WHERE student_id=? AND subject_id=? AND lower(trim(question))=?",
                           (uid, sid, normalized)).fetchone():
                media.cleanup(UPLOAD_DIR, saved)
                return err("You already submitted this doubt. You can follow its status in My Doubts.", 409)
            topics = con.execute("SELECT * FROM topics WHERE subject_id=? ORDER BY id", (sid,)).fetchall()
            analysis = ai.analyze(subject, topics, question, use_ai=allow_ai(con, uid))
            _, earned, did = create_doubt(con, uid, sid, question, identity, analysis, "form")
            for m in saved:
                con.execute("""INSERT INTO attachments(doubt_id,uploader_id,kind,stored_name,original_name,mime,size)
                               VALUES(?,?,?,?,?,?,?)""", (did, uid, m["kind"], m["stored_name"], m["original_name"], m["mime"], m["size"]))
            credits = services.credits_of(con, uid)
    except media.MediaError as e:
        media.cleanup(UPLOAD_DIR, saved)
        return err(str(e))
    except Exception:
        media.cleanup(UPLOAD_DIR, saved)
        raise
    msg = f"Doubt submitted. You earned {earned} credits." if earned else "Doubt submitted for teacher review."
    return jsonify(ok=True, earned=earned, credits=credits, doubt_id=did, message=msg)


@app.route("/files/<int:fid>")
@login_required
def serve_file(fid):
    with db() as con:
        row = con.execute("""SELECT a.*, COALESCE(a.doubt_id, r.doubt_id) AS did FROM attachments a
                             LEFT JOIN responses r ON r.id=a.response_id WHERE a.id=?""", (fid,)).fetchone()
        owner = None
        if row:
            owner = con.execute("""SELECT d.student_id, s.teacher_id FROM doubts d JOIN subjects s ON s.id=d.subject_id
                                   WHERE d.id=?""", (row["did"],)).fetchone()
    if not row or not owner or session["user_id"] not in (owner["student_id"], owner["teacher_id"]):
        abort(404)
    resp = send_from_directory(UPLOAD_DIR, row["stored_name"], mimetype=row["mime"], conditional=True)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


# ----------------------------------------------------------------------------- student: doubts, follow-ups, feedback
@app.route("/api/my-doubts")
@role_required("student")
def my_doubts():
    uid = session["user_id"]
    with db() as con:
        rows = con.execute("""SELECT d.*,s.name subject_name FROM doubts d JOIN subjects s ON s.id=d.subject_id
                              WHERE d.student_id=? ORDER BY d.id DESC LIMIT 50""", (uid,)).fetchall()
        return jsonify(doubts=[student_doubt_json(con, r, uid) for r in rows], credits=services.credits_of(con, uid))


def own_doubt(con, did, uid):
    return con.execute("SELECT * FROM doubts WHERE id=? AND student_id=?", (did, uid)).fetchone()


@app.route("/api/doubt/<int:did>/feedback", methods=["POST"])
@role_required("student")
def api_feedback(did):
    uid = session["user_id"]
    choice = str((request.get_json(silent=True) or {}).get("choice", ""))
    if choice not in FEEDBACK_CHOICES:
        return err("Please choose one of the feedback statements.")
    with db() as con:
        d = own_doubt(con, did, uid)
        if not d:
            return err("Doubt not found.", 404)
        if d["status"] != "Resolved":
            return err("You can share understanding feedback once your teacher has resolved the doubt.", 409)
        has_mcq = con.execute("""SELECT 1 FROM assessments a JOIN assessment_doubts ad ON ad.assessment_id=a.id
            WHERE ad.doubt_id=? AND a.status IN ('published','closed')
              AND (a.audience='all' OR EXISTS(SELECT 1 FROM assessment_targets t WHERE t.assessment_id=a.id AND t.student_id=?))""",
                              (did, uid)).fetchone()
        if has_mcq:
            return err("Please complete the assessment linked to this doubt instead.", 409)
        cur = latest_feedback(con, did, uid)
        if cur and cur["choice"] == choice:
            return jsonify(ok=True, unchanged=True, feedback=cur)
        con.execute("INSERT INTO understanding_feedback(doubt_id,student_id,choice) VALUES(?,?,?)", (did, uid, choice))
        who = services.student_label(con, uid, doubt_row=d)
        subj = con.execute("SELECT name,teacher_id FROM subjects WHERE id=?", (d["subject_id"],)).fetchone()
        title, ntype = {
            "understood": ("Student has indicated that the concept is understood", "feedback_understood"),
            "partial": ("Student has partially understood the explanation", "feedback_partial"),
            "examples": ("Student has requested additional examples", "feedback_examples"),
            "clarification": ("Student requires further clarification", "feedback_clarification"),
        }[choice]
        notify(con, subj["teacher_id"], ntype, title, f"{who} · {subj['name']} · {(d['matched_topic'] or 'General')}", "#inbox")
        if choice in ("examples", "clarification"):
            con.execute("INSERT INTO clarification_requests(doubt_id,student_id,source) VALUES(?,?,'feedback')", (did, uid))
            con.execute("UPDATE doubts SET status='Follow-up' WHERE id=?", (did,))
        fb = latest_feedback(con, did, uid)
    return jsonify(ok=True, feedback=fb)


@app.route("/api/doubt/<int:did>/clarify", methods=["POST"])
@role_required("student")
def api_followup(did):
    """A student's written follow-up on a doubt the teacher has already answered. Earns +2 once per doubt."""
    uid = session["user_id"]
    msg = str((request.get_json(silent=True) or {}).get("message", "")).strip()
    if len(msg) < 15:
        return err("Please explain what is still unclear in a sentence or two.")
    if len(msg) > 1000:
        return err("Please keep your follow-up under 1000 characters.")
    with db() as con:
        d = own_doubt(con, did, uid)
        if not d:
            return err("Doubt not found.", 404)
        if not con.execute("SELECT 1 FROM responses WHERE doubt_id=?", (did,)).fetchone():
            return err("You can send a follow-up after your teacher has responded.", 409)
        con.execute("INSERT INTO clarification_requests(doubt_id,student_id,source,message) VALUES(?,?,'followup',?)", (did, uid, msg))
        con.execute("UPDATE doubts SET status='Follow-up' WHERE id=?", (did,))
        who = services.student_label(con, uid, doubt_row=d)
        subj = con.execute("SELECT name,teacher_id FROM subjects WHERE id=?", (d["subject_id"],)).fetchone()
        notify(con, subj["teacher_id"], "follow_up", "Student requires further clarification",
               f"{who} · {subj['name']}: {msg}"[:300], "#inbox")
        earned = services.award(con, uid, services.FOLLOWUP_CREDITS, "followup", "doubt", did)
        credits = services.credits_of(con, uid)
    return jsonify(ok=True, earned=earned, credits=credits)


# ----------------------------------------------------------------------------- teacher: multimedia responses
@app.route("/api/teacher/doubts")
@role_required("teacher")
def api_teacher_doubts():
    with db() as con:
        rows = con.execute("""SELECT d.*,s.name subject_name,u.name student_name
               FROM doubts d JOIN subjects s ON s.id=d.subject_id JOIN users u ON u.id=d.student_id
               WHERE s.teacher_id=? ORDER BY d.id DESC LIMIT 100""", (session["user_id"],)).fetchall()
        return jsonify(doubts=[teacher_doubt_json(con, r) for r in rows])


@app.route("/api/doubt/<int:did>/respond", methods=["POST"])
@role_required("teacher")
def api_respond(did):
    text = request.form.get("text", "").strip()[:5000]
    status_key = request.form.get("status", "answered")
    files = [f for f in request.files.getlist("files") if f and f.filename]
    if status_key not in DOUBT_STATUS:
        return err("Invalid status.")
    if not text and not files:
        return err("Add a written explanation or at least one attachment.")
    if len(files) > media.MAX_RESPONSE_FILES:
        return err(f"You can attach up to {media.MAX_RESPONSE_FILES} files to one response.")
    saved = []
    try:
        with db() as con:
            doubt = con.execute("""SELECT d.* FROM doubts d JOIN subjects s ON s.id=d.subject_id
                                   WHERE d.id=? AND s.teacher_id=?""", (did, session["user_id"])).fetchone()
            if not doubt:
                return err("Doubt not found.", 404)
            for f in files:
                saved.append(media.save_upload(f, UPLOAD_DIR, {"image", "audio", "video"}))
            add_response(con, doubt, session["user_id"], text, status_key, saved)
    except media.MediaError as e:
        media.cleanup(UPLOAD_DIR, saved)
        return err(str(e))
    except Exception:
        media.cleanup(UPLOAD_DIR, saved)
        raise
    return jsonify(ok=True, status=DOUBT_STATUS[status_key], resolved=status_key == "resolved")


@app.route("/api/doubt/<int:did>/generate-mcq", methods=["POST"])
@role_required("teacher")
def api_generate_mcq(did):
    """Draft an MCQ for a resolved doubt. The draft stays unpublished until the teacher reviews and approves it."""
    with db() as con:
        d = con.execute("""SELECT d.*, s.name sname, s.id sid FROM doubts d JOIN subjects s ON s.id=d.subject_id
                           WHERE d.id=? AND s.teacher_id=?""", (did, session["user_id"])).fetchone()
        if not d:
            return err("Doubt not found.", 404)
        if d["status"] != "Resolved":
            return err("Mark the doubt as Resolved before generating an assessment.", 409)
        existing = con.execute("SELECT assessment_id FROM assessment_doubts WHERE doubt_id=? ORDER BY assessment_id DESC LIMIT 1", (did,)).fetchone()
        if existing:
            return jsonify(ok=True, assessment_id=existing["assessment_id"], existing=True)
        last = con.execute("SELECT text FROM responses WHERE doubt_id=? AND text<>'' ORDER BY id DESC LIMIT 1", (did,)).fetchone()
        subject = {"name": d["sname"]}
        question, topic, explanation = d["question"], d["matched_topic"], (last["text"] if last else "")
    mcq = ai.generate_mcq(subject, topic, question, explanation)       # network call outside any DB transaction
    if not mcq:
        why = ("The AI could not draft a question this time." if ai.ai_enabled()
               else "AI drafting is unavailable because no API key is configured.")
        return jsonify(ok=False, error=why + " You can create the question yourself under Concept Understanding Assessments."), 200
    with db() as con:
        aid = save_assessment(con, session["user_id"], None, {
            "subject_id": d["sid"], "unit": "", "topic_title": topic or "", "question": mcq["question"],
            "options": mcq["options"], "correct_index": mcq["correct_index"], "explanation": mcq["explanation"],
            "deadline": None, "audience": "askers", "doubt_ids": [did]}, source="ai")
    return jsonify(ok=True, assessment_id=aid)


# ----------------------------------------------------------------------------- teacher: assessments
def parse_assessment(con, teacher_id, b):
    """Validate an assessment payload. Returns (clean_dict, None) or (None, error_message)."""
    try:
        sid = int(b.get("subject_id"))
    except (TypeError, ValueError):
        return None, "Choose a subject."
    if not con.execute("SELECT 1 FROM subjects WHERE id=? AND teacher_id=?", (sid, teacher_id)).fetchone():
        return None, "Subject not found."
    question = str(b.get("question", "")).strip()
    opts = [str(o).strip() for o in (b.get("options") or [])]
    if len(question) < 8 or len(question) > 1000:
        return None, "Enter the question (8 to 1000 characters)."
    if not 2 <= len(opts) <= 6 or any(not o or len(o) > 300 for o in opts):
        return None, "Provide between 2 and 6 answer options, each up to 300 characters."
    if len({o.lower() for o in opts}) != len(opts):
        return None, "Each answer option must be different."
    try:
        ci = int(b.get("correct_index"))
    except (TypeError, ValueError):
        return None, "Select the correct answer."
    if not 0 <= ci < len(opts):
        return None, "Select the correct answer."
    audience = b.get("audience", "askers")
    if audience not in ("askers", "all"):
        return None, "Invalid audience."
    deadline = None
    if b.get("deadline"):
        dt = parse_iso(b["deadline"])
        if not dt:
            return None, "The deadline is not a valid date and time."
        deadline = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    ids = []
    for x in b.get("doubt_ids") or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            return None, "Invalid linked doubt."
    ids = sorted(set(ids))
    if ids:
        n = con.execute(f"SELECT COUNT(*) FROM doubts WHERE subject_id=? AND id IN ({','.join('?' * len(ids))})",
                        [sid] + ids).fetchone()[0]
        if n != len(ids):
            return None, "Linked doubts must belong to the selected subject."
    return {"subject_id": sid, "unit": str(b.get("unit", "")).strip()[:100],
            "topic_title": str(b.get("topic_title", "")).strip()[:200], "question": question, "options": opts,
            "correct_index": ci, "explanation": str(b.get("explanation", "")).strip()[:1000],
            "deadline": deadline, "audience": audience, "doubt_ids": ids}, None


def save_assessment(con, teacher_id, aid, c, source="manual"):
    if aid is None:
        cur = con.execute("""INSERT INTO assessments(teacher_id,subject_id,unit,topic_title,question,explanation,deadline,audience,source)
                             VALUES(?,?,?,?,?,?,?,?,?)""", (teacher_id, c["subject_id"], c["unit"], c["topic_title"], c["question"],
                                                            c["explanation"], c["deadline"], c["audience"], source))
        aid = cur.lastrowid
    else:
        con.execute("""UPDATE assessments SET subject_id=?,unit=?,topic_title=?,question=?,explanation=?,deadline=?,audience=?
                       WHERE id=?""", (c["subject_id"], c["unit"], c["topic_title"], c["question"], c["explanation"],
                                       c["deadline"], c["audience"], aid))
        con.execute("DELETE FROM assessment_options WHERE assessment_id=?", (aid,))
        con.execute("DELETE FROM assessment_doubts WHERE assessment_id=?", (aid,))
    for i, text in enumerate(c["options"]):
        con.execute("INSERT INTO assessment_options(assessment_id,position,text,is_correct) VALUES(?,?,?,?)",
                    (aid, i, text, 1 if i == c["correct_index"] else 0))
    for did in c["doubt_ids"]:
        con.execute("INSERT INTO assessment_doubts(assessment_id,doubt_id) VALUES(?,?)", (aid, did))
    return aid


def own_assessment(con, aid, tid):
    return con.execute("SELECT * FROM assessments WHERE id=? AND teacher_id=?", (aid, tid)).fetchone()


def publish_assessment(con, a):
    c_ok = con.execute("SELECT COUNT(*) FROM assessment_options WHERE assessment_id=? AND is_correct=1", (a["id"],)).fetchone()[0]
    if c_ok != 1:
        return "The assessment needs exactly one correct answer."
    if not (a["explanation"] or "").strip():
        return "Add a short explanation before publishing."
    linked = [r["student_id"] for r in con.execute(
        "SELECT DISTINCT d.student_id FROM assessment_doubts ad JOIN doubts d ON d.id=ad.doubt_id WHERE ad.assessment_id=?", (a["id"],))]
    if a["audience"] == "askers":
        if not linked:
            return "Link at least one student doubt, or publish to all students."
        targets = linked
    else:
        targets = [r["id"] for r in con.execute("SELECT id FROM users WHERE role='student'")]
    con.execute("DELETE FROM assessment_targets WHERE assessment_id=?", (a["id"],))
    for sid in targets:
        con.execute("INSERT OR IGNORE INTO assessment_targets(assessment_id,student_id) VALUES(?,?)", (a["id"], sid))
        notify(con, sid, "assessment_available", "A new MCQ assessment is available",
               (a["topic_title"] or "Concept check") + " · open your dashboard to answer.", "#assessments")
    con.execute("UPDATE assessments SET status='published', published_at=CURRENT_TIMESTAMP WHERE id=?", (a["id"],))
    return None


@app.route("/api/teacher/assessments", methods=["GET"])
@role_required("teacher")
def assessments_list():
    with db() as con:
        rows = con.execute("""SELECT a.*, s.name subject_name FROM assessments a JOIN subjects s ON s.id=a.subject_id
                              WHERE a.teacher_id=? ORDER BY a.id DESC""", (session["user_id"],)).fetchall()
        out = []
        for a in rows:
            st = con.execute("""SELECT COUNT(*) n, COALESCE(SUM(is_correct),0) c FROM attempts WHERE assessment_id=?""", (a["id"],)).fetchone()
            targets = (con.execute("SELECT COUNT(*) FROM assessment_targets WHERE assessment_id=?", (a["id"],)).fetchone()[0]
                       if a["status"] != "draft" else 0)
            out.append({"id": a["id"], "subject": a["subject_name"], "unit": a["unit"], "topic": a["topic_title"],
                        "question": a["question"], "status": a["status"], "source": a["source"], "deadline": a["deadline"],
                        "audience": a["audience"], "created_at": a["created_at"], "targets": targets,
                        "attempts": st["n"], "correct": st["c"], "incorrect": st["n"] - st["c"]})
    return jsonify(assessments=out)


@app.route("/api/teacher/assessments/<int:aid>")
@role_required("teacher")
def assessment_detail(aid):
    with db() as con:
        a = own_assessment(con, aid, session["user_id"])
        if not a:
            return err("Assessment not found.", 404)
        opts = con.execute("SELECT id,position,text,is_correct FROM assessment_options WHERE assessment_id=? ORDER BY position", (aid,)).fetchall()
        dids = [r["doubt_id"] for r in con.execute("SELECT doubt_id FROM assessment_doubts WHERE assessment_id=?", (aid,))]
        results = []
        for r in con.execute("""SELECT at.student_id, at.is_correct, at.created_at, o.text FROM attempts at
                                JOIN assessment_options o ON o.id=at.option_id WHERE at.assessment_id=? ORDER BY at.id DESC""", (aid,)):
            results.append({"student": services.student_label(con, r["student_id"], assessment_id=aid), "answer": r["text"],
                            "outcome": "Concept Understood" if r["is_correct"] else "Further Clarification Required",
                            "correct": bool(r["is_correct"]), "at": r["created_at"]})
        targets = con.execute("SELECT COUNT(*) FROM assessment_targets WHERE assessment_id=?", (aid,)).fetchone()[0]
    return jsonify(id=a["id"], subject_id=a["subject_id"], unit=a["unit"], topic_title=a["topic_title"], question=a["question"],
                   explanation=a["explanation"], deadline=a["deadline"], audience=a["audience"], status=a["status"],
                   source=a["source"], doubt_ids=dids, targets=targets,
                   options=[{"text": o["text"], "correct": bool(o["is_correct"])} for o in opts], results=results)


@app.route("/api/teacher/assessments/save", methods=["POST"])
@role_required("teacher")
def assessment_save():
    b = request.get_json(silent=True) or {}
    publish = bool(b.get("publish"))
    with db() as con:
        c, e = parse_assessment(con, session["user_id"], b)
        if e:
            return err(e)
        aid = b.get("id")
        if aid:
            a = own_assessment(con, int(aid), session["user_id"])
            if not a:
                return err("Assessment not found.", 404)
            if a["status"] != "draft":
                return err("Published assessments can no longer be edited. Close it and create a new one.", 409)
        aid = save_assessment(con, session["user_id"], int(aid) if aid else None, c)
        if publish:
            e = publish_assessment(con, own_assessment(con, aid, session["user_id"]))
            if e:
                return jsonify(error=e, id=aid, saved_as_draft=True), 400
    return jsonify(ok=True, id=aid, published=publish)


@app.route("/api/teacher/assessments/<int:aid>/publish", methods=["POST"])
@role_required("teacher")
def assessment_publish(aid):
    with db() as con:
        a = own_assessment(con, aid, session["user_id"])
        if not a:
            return err("Assessment not found.", 404)
        if a["status"] != "draft":
            return err("This assessment is already published.", 409)
        e = publish_assessment(con, a)
        if e:
            return err(e)
    return jsonify(ok=True)


@app.route("/api/teacher/assessments/<int:aid>/close", methods=["POST"])
@role_required("teacher")
def assessment_close(aid):
    with db() as con:
        if not own_assessment(con, aid, session["user_id"]):
            return err("Assessment not found.", 404)
        con.execute("UPDATE assessments SET status='closed' WHERE id=? AND status='published'", (aid,))
    return jsonify(ok=True)


@app.route("/api/teacher/assessments/<int:aid>/delete", methods=["POST"])
@role_required("teacher")
def assessment_delete(aid):
    with db() as con:
        a = own_assessment(con, aid, session["user_id"])
        if not a:
            return err("Assessment not found.", 404)
        if a["status"] != "draft":
            return err("Only drafts can be deleted.", 409)
        con.execute("DELETE FROM assessments WHERE id=?", (aid,))
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- student: assessments
@app.route("/api/assessments")
@role_required("student")
def student_assessments():
    uid = session["user_id"]
    with db() as con:
        rows = con.execute("""SELECT a.*, s.name subject_name FROM assessments a JOIN subjects s ON s.id=a.subject_id
            WHERE a.status IN ('published','closed')
              AND (a.audience='all' OR EXISTS(SELECT 1 FROM assessment_targets t WHERE t.assessment_id=a.id AND t.student_id=?))
            ORDER BY a.id DESC LIMIT 40""", (uid,)).fetchall()
        cards = [assessment_card(con, a, uid) for a in rows]
    return jsonify(assessments=cards)


@app.route("/api/assessments/<int:aid>")
@role_required("student")
def student_assessment(aid):
    uid = session["user_id"]
    with db() as con:
        a = visible_assessment(con, aid, uid)
        if not a:
            return err("Assessment not found.", 404)
        at = con.execute("SELECT option_id,is_correct FROM attempts WHERE assessment_id=? AND student_id=?", (aid, uid)).fetchone()
        # is_correct is only selected AFTER the student has answered.
        opts = con.execute("SELECT id,text,is_correct FROM assessment_options WHERE assessment_id=? ORDER BY position", (aid,)).fetchall()
        out = {"id": a["id"], "question": a["question"], "subject": a["subject_name"], "topic": a["topic_title"],
               "unit": a["unit"], "deadline": a["deadline"], "state": assessment_state(a, at),
               "options": [{"id": o["id"], "text": o["text"]} for o in opts], "result": None}
        if at:
            correct = next(o["id"] for o in opts if o["is_correct"])
            out["result"] = {"is_correct": bool(at["is_correct"]), "selected_option_id": at["option_id"],
                             "correct_option_id": correct, "explanation": a["explanation"],
                             "label": "Concept Understood" if at["is_correct"] else "Further Clarification Required"}
    return jsonify(out)


@app.route("/api/assessments/<int:aid>/submit", methods=["POST"])
@role_required("student")
def assessment_submit(aid):
    uid = session["user_id"]
    try:
        oid = int((request.get_json(silent=True) or {}).get("option_id"))
    except (TypeError, ValueError):
        return err("Please select an answer.")
    with db() as con:
        a = visible_assessment(con, aid, uid)
        if not a:
            return err("Assessment not found.", 404)
        if con.execute("SELECT 1 FROM attempts WHERE assessment_id=? AND student_id=?", (aid, uid)).fetchone():
            return err("You have already submitted this assessment.", 409)
        if a["status"] == "closed" or deadline_passed(a):
            return err("This assessment is closed.", 409)
        opt = con.execute("SELECT * FROM assessment_options WHERE id=? AND assessment_id=?", (oid, aid)).fetchone()
        if not opt:
            return err("Please select one of the listed answers.")
        try:
            con.execute("INSERT INTO attempts(assessment_id,student_id,option_id,is_correct) VALUES(?,?,?,?)",
                        (aid, uid, oid, opt["is_correct"]))
        except sqlite3.IntegrityError:
            return err("You have already submitted this assessment.", 409)
        ok = bool(opt["is_correct"])
        earned = services.award(con, uid, services.MCQ_CORRECT_CREDITS, "mcq_correct", "assessment", aid, "mcq") if ok else 0
        correct = con.execute("SELECT id FROM assessment_options WHERE assessment_id=? AND is_correct=1", (aid,)).fetchone()["id"]
        label = "Concept Understood" if ok else "Further Clarification Required"
        who = services.student_label(con, uid, assessment_id=aid)
        notify(con, a["teacher_id"], "mcq_completed", "A student has completed an MCQ",
               f"{who} · {a['subject_name']} · {a['topic_title'] or 'Concept check'}: {label}", "#assessments")
        notify(con, uid, "assessment_result", "Your assessment result is available", label, "#assessments")
        credits = services.credits_of(con, uid)
    return jsonify(ok=True, is_correct=ok, label=label, correct_option_id=correct, explanation=a["explanation"],
                   earned=earned, credits=credits)


@app.route("/api/assessments/<int:aid>/clarify", methods=["POST"])
@role_required("student")
def assessment_clarify(aid):
    uid = session["user_id"]
    with db() as con:
        a = visible_assessment(con, aid, uid)
        at = con.execute("SELECT is_correct FROM attempts WHERE assessment_id=? AND student_id=?", (aid, uid)).fetchone() if a else None
        if not a or not at:
            return err("Submit the assessment first.", 409)
        if con.execute("SELECT 1 FROM clarification_requests WHERE assessment_id=? AND student_id=? AND source='mcq'", (aid, uid)).fetchone():
            return jsonify(ok=True, duplicate=True)
        doubt = con.execute("""SELECT d.* FROM doubts d JOIN assessment_doubts ad ON ad.doubt_id=d.id
                               WHERE ad.assessment_id=? AND d.student_id=? ORDER BY d.id LIMIT 1""", (aid, uid)).fetchone()
        con.execute("INSERT INTO clarification_requests(doubt_id,assessment_id,student_id,source) VALUES(?,?,?,'mcq')",
                    (doubt["id"] if doubt else None, aid, uid))
        if doubt:
            con.execute("UPDATE doubts SET status='Follow-up' WHERE id=?", (doubt["id"],))
        who = services.student_label(con, uid, assessment_id=aid)
        notify(con, a["teacher_id"], "follow_up", "Student requires further clarification",
               f"{who} · {a['subject_name']} · {a['topic_title'] or 'Concept check'}", "#assessments")
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- notifications + analytics
@app.route("/api/notifications")
@login_required
def notifications():
    with db() as con:
        rows = con.execute("SELECT id,type,title,body,link,is_read,created_at FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 30",
                           (session["user_id"],)).fetchall()
        unread = con.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (session["user_id"],)).fetchone()[0]
    return jsonify(items=[dict(r) for r in rows], unread=unread)


@app.route("/api/notifications/read", methods=["POST"])
@login_required
def notifications_read():
    ids = (request.get_json(silent=True) or {}).get("ids")
    with db() as con:
        if ids:
            ids = [int(i) for i in ids if str(i).isdigit()][:100]
            if ids:
                con.execute(f"UPDATE notifications SET is_read=1 WHERE user_id=? AND id IN ({','.join('?' * len(ids))})",
                            [session["user_id"]] + ids)
        else:
            con.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (session["user_id"],))
    return jsonify(ok=True)


@app.route("/api/analytics")
@role_required("student")
def api_analytics():
    period = request.args.get("period", "all")
    if period not in ("all", "week", "month"):
        period = "all"
    with db() as con:
        data = analytics.learning_analytics(con, session["user_id"], period,
                                            request.args.get("semester", type=int), request.args.get("subject_id", type=int))
    return jsonify(data)


# ----------------------------------------------------------------------------- AI chatbot API (unchanged behaviour)
def json_body():
    # Requiring a JSON body means a cross-site HTML form cannot forge these requests.
    return request.get_json(silent=True) if request.is_json else None


def chat_row(r):
    a = None
    if r["analysis"]:
        try:
            a = json.loads(r["analysis"])
        except ValueError:
            a = None
    return {"id": r["id"], "role": r["role"], "content": r["content"], "analysis": a,
            "submitted": r["doubt_id"] is not None}


@app.route("/api/chat/status")
@login_required
def chat_status():
    return jsonify(ai_enabled=ai.ai_enabled(), model=ai.model_name() if ai.ai_enabled() else None)


@app.route("/api/chat/history")
@role_required("student")
def chat_history():
    sid = request.args.get("subject_id", type=int)
    with db() as con:
        rows = con.execute("""SELECT * FROM (SELECT * FROM chat_messages WHERE student_id=? AND subject_id=?
                              ORDER BY id DESC LIMIT 40) ORDER BY id""", (session["user_id"], sid)).fetchall()
    return jsonify(messages=[chat_row(r) for r in rows])


@app.route("/api/chat", methods=["POST"])
@role_required("student")
def chat():
    body = json_body()
    if not body:
        return jsonify(error="Invalid request."), 400
    message = str(body.get("message", "")).strip()
    try:
        sid = int(body.get("subject_id"))
    except (TypeError, ValueError):
        return jsonify(error="Please choose a subject first."), 400
    if not message:
        return jsonify(error="Type a message first."), 400
    if len(message) > ai.MAX_QUESTION_CHARS:
        return jsonify(error=f"Please keep your message under {ai.MAX_QUESTION_CHARS} characters."), 400
    with db() as con:
        subject = con.execute("SELECT * FROM subjects WHERE id=?", (sid,)).fetchone()
        if not subject:
            return jsonify(error="Subject not found."), 404
        if not allow_ai(con, session["user_id"]):
            return jsonify(error="You've reached the hourly chat limit. Please try again a little later, "
                                 "or submit your doubt directly to the teacher."), 429
        topics = con.execute("SELECT * FROM topics WHERE subject_id=? ORDER BY id", (sid,)).fetchall()
        history = [dict(r) for r in con.execute(
            """SELECT role,content FROM (SELECT id,role,content FROM chat_messages
               WHERE student_id=? AND subject_id=? ORDER BY id DESC LIMIT ?) ORDER BY id""",
            (session["user_id"], sid, ai.MAX_HISTORY))]
        con.execute("INSERT INTO chat_messages(student_id,subject_id,role,content) VALUES(?,?,?,?)",
                    (session["user_id"], sid, "user", message))
    # The (slow) network call happens outside any open DB transaction.
    analysis = ai.analyze(subject, topics, message, history=history)
    with db() as con:
        cur = con.execute("INSERT INTO chat_messages(student_id,subject_id,role,content,analysis) VALUES(?,?,?,?,?)",
                          (session["user_id"], sid, "assistant", analysis["reply"],
                           json.dumps(public_analysis(analysis))))
    return jsonify(id=cur.lastrowid, reply=analysis["reply"], analysis=public_analysis(analysis))


@app.route("/api/chat/<int:mid>/submit", methods=["POST"])
@role_required("student")
def chat_submit(mid):
    """Send a validated chat question to the teacher as a doubt."""
    body = json_body() or {}
    identity = body.get("identity_mode", "anonymous")
    if identity not in ("anonymous", "identified"):
        return jsonify(error="Invalid identity choice."), 400
    with db() as con:
        row = con.execute("SELECT * FROM chat_messages WHERE id=? AND student_id=? AND role='assistant'",
                          (mid, session["user_id"])).fetchone()
        if not row or not row["analysis"]:
            return jsonify(error="Message not found."), 404
        if row["doubt_id"]:
            return jsonify(error="Already sent to your teacher."), 409
        analysis = json.loads(row["analysis"])
        question = (analysis.get("question") or "").strip()
        if len(question) < 8:
            return jsonify(error="That message is too short to send to a teacher."), 400
        state, earned, did = create_doubt(con, session["user_id"], row["subject_id"], question,
                                          identity, analysis, "chat")
        con.execute("UPDATE chat_messages SET doubt_id=? WHERE id=?", (did, mid))
        credits = services.credits_of(con, session["user_id"])
    return jsonify(ok=True, duplicate=(state == "duplicate"), earned=earned, credits=credits)


@app.route("/api/chat/clear", methods=["POST"])
@role_required("student")
def chat_clear():
    body = json_body() or {}
    try:
        sid = int(body.get("subject_id"))
    except (TypeError, ValueError):
        return jsonify(error="Invalid subject."), 400
    with db() as con:
        con.execute("DELETE FROM chat_messages WHERE student_id=? AND subject_id=?", (session["user_id"], sid))
    return jsonify(ok=True)


init_db()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "1") == "1")
