"""Credits, notifications and identity helpers shared by the routes. All credit maths lives here."""
import db

# ---- credit policy (one place, enforced only on the server) -------------------------------------------
FIRST_DOUBT_CREDITS = 5        # first valid doubt of the day
EXTRA_DOUBT_CREDITS = 3        # each additional distinct valid doubt
FOLLOWUP_CREDITS = 2           # meaningful follow-up (once per doubt)
HELPFUL_CREDITS = 1            # "I have the same doubt" on a classmate's doubt (once per doubt)
HELPFUL_PER_DAY = 3
MCQ_CORRECT_CREDITS = 5        # correct post-resolution / teacher MCQ (once per assessment)
DAILY_PARTICIPATION_CAP = 20   # doubts + follow-ups + helpful participation share this cap
DAILY_MCQ_CAP = 20             # MCQ rewards are a separate bucket, so a full day of doubts never blocks them

CAPS = {"participation": DAILY_PARTICIPATION_CAP, "mcq": DAILY_MCQ_CAP}

FEEDBACK_CHOICES = {
    "understood": "I have understood the concept clearly.",
    "partial": "I have partially understood the explanation.",
    "examples": "I would benefit from additional examples.",
    "clarification": "I require further clarification.",
}
# Weight of each manual feedback in the understanding percentage.
FEEDBACK_WEIGHT = {"understood": 1.0, "partial": 0.5, "examples": 0.25, "clarification": 0.0}


def notify(con, user_id, ntype, title, body="", link=""):
    con.execute("INSERT INTO notifications(user_id,type,title,body,link) VALUES(?,?,?,?,?)",
                (user_id, ntype, title[:160], (body or "")[:400], link))


def award(con, user_id, amount, reason, ref_type, ref_id, category="participation"):
    """Grant credits once per (user, reason, ref). Returns the credits actually granted (0 if duplicate or capped).

    The write lock is taken first so two simultaneous requests cannot both read the same daily total.
    The UNIQUE ledger index is the final guard against duplicate rewards.
    """
    if amount <= 0:
        return 0
    con.execute("UPDATE users SET credits=credits WHERE id=?", (user_id,))   # acquire the write lock
    if con.execute("SELECT 1 FROM credit_transactions WHERE user_id=? AND reason=? AND ref_type=? AND ref_id=?",
                   (user_id, reason, ref_type, ref_id)).fetchone():
        return 0
    used = con.execute("""SELECT COALESCE(SUM(amount),0) FROM credit_transactions
                          WHERE user_id=? AND category=? AND created_at>=?""",
                       (user_id, category, db.utc_day_start_str())).fetchone()[0]
    grant = min(amount, max(0, CAPS[category] - used))
    if grant <= 0:
        return 0
    try:
        with con.savepoint():
            con.execute("""INSERT INTO credit_transactions(user_id,amount,reason,ref_type,ref_id,category)
                           VALUES(?,?,?,?,?,?)""", (user_id, grant, reason, ref_type, ref_id, category))
    except db.IntegrityError:
        return 0
    con.execute("UPDATE users SET credits=credits+? WHERE id=?", (grant, user_id))
    notify(con, user_id, "credits_awarded", f"You earned {grant} credit{'s' if grant != 1 else ''}",
           REASON_TEXT.get(reason, "Thank you for participating."), "")
    return grant


REASON_TEXT = {
    "doubt_first": "First valid doubt of the day.",
    "doubt_extra": "Additional valid doubt.",
    "followup": "Meaningful follow-up question.",
    "helpful": "Helpful participation.",
    "mcq_correct": "Correct answer in a concept understanding assessment.",
}


def credits_of(con, user_id):
    return con.execute("SELECT credits FROM users WHERE id=?", (user_id,)).fetchone()[0]


def student_label(con, student_id, assessment_id=None, doubt_row=None):
    """The name a TEACHER may see for a student. Anonymous students are never named."""
    if doubt_row is not None:
        if doubt_row["identity_mode"] == "anonymous":
            return "Anonymous student"
    elif assessment_id is not None:
        anon = con.execute("""SELECT 1 FROM assessment_doubts ad JOIN doubts d ON d.id=ad.doubt_id
                              WHERE ad.assessment_id=? AND d.student_id=? AND d.identity_mode='anonymous'""",
                           (assessment_id, student_id)).fetchone()
        if anon:
            return "Anonymous student"
    row = con.execute("SELECT name FROM users WHERE id=?", (student_id,)).fetchone()
    return row["name"] if row else "A student"
