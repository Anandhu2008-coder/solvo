"""My Learning Analytics: everything is computed from the student's real records, nothing is sample data.

Understanding signals per subject/topic (doubt FREQUENCY is deliberately NOT a negative signal):
  * each MCQ attempt          -> correct = 1, incorrect = 0
  * latest manual feedback per doubt -> understood 1, partial 0.5, additional examples 0.25, clarification 0
Understanding % = sum(weights) / number of signals.
"""
from datetime import datetime, timedelta, timezone

from services import FEEDBACK_WEIGHT

MIN_SIGNALS = 2   # fewer signals than this never trigger a "needs attention" recommendation


def _since(period):
    days = {"week": 7, "month": 30}.get(period)
    if not days:
        return None
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def learning_analytics(con, sid, period="all", semester=None, subject_id=None):
    since = _since(period)

    def scope(alias_subject, alias_time, params):
        sql = ""
        if semester is not None:
            sql += f" AND {alias_subject}.semester=?"
            params.append(semester)
        if subject_id is not None:
            sql += f" AND {alias_subject}.id=?"
            params.append(subject_id)
        if since:
            sql += f" AND {alias_time}>=?"
            params.append(since)
        return sql

    p = [sid]
    doubts = con.execute("""SELECT d.id, d.matched_topic, d.created_at, s.id sub_id, s.name sub_name, s.semester
                            FROM doubts d JOIN subjects s ON s.id=d.subject_id WHERE d.student_id=?"""
                         + scope("s", "d.created_at", p) + " ORDER BY d.created_at, d.id", p).fetchall()

    p = [sid]
    attempts = con.execute("""SELECT at.is_correct, at.created_at, a.unit, s.id sub_id, s.name sub_name, s.semester,
                 COALESCE(NULLIF(a.topic_title,''),
                          (SELECT d.matched_topic FROM assessment_doubts ad JOIN doubts d ON d.id=ad.doubt_id
                           WHERE ad.assessment_id=a.id AND d.student_id=at.student_id LIMIT 1)) AS topic
                 FROM attempts at JOIN assessments a ON a.id=at.assessment_id JOIN subjects s ON s.id=a.subject_id
                 WHERE at.student_id=?""" + scope("s", "at.created_at", p) + " ORDER BY at.created_at, at.id", p).fetchall()

    p = [sid]
    fb_all = con.execute("""SELECT f.id, f.doubt_id, f.choice, f.created_at, d.matched_topic, s.id sub_id,
                            s.name sub_name, s.semester
                            FROM understanding_feedback f JOIN doubts d ON d.id=f.doubt_id
                            JOIN subjects s ON s.id=d.subject_id WHERE f.student_id=?"""
                         + scope("s", "f.created_at", p) + " ORDER BY f.id", p).fetchall()
    latest = {}
    for f in fb_all:
        latest[f["doubt_id"]] = f

    p = [sid]
    clar = con.execute("""SELECT c.created_at, s.id sub_id, s.name sub_name, s.semester,
                 COALESCE(d.matched_topic, NULLIF(a.topic_title,'')) AS topic, a.unit
                 FROM clarification_requests c
                 LEFT JOIN doubts d ON d.id=c.doubt_id LEFT JOIN assessments a ON a.id=c.assessment_id
                 JOIN subjects s ON s.id=COALESCE(d.subject_id, a.subject_id) WHERE c.student_id=?"""
                       + scope("s", "c.created_at", p), p).fetchall()

    # filter options come from ALL of the student's activity, not just the filtered slice
    known = {}
    for q in ("SELECT s.id,s.name,s.semester FROM doubts d JOIN subjects s ON s.id=d.subject_id WHERE d.student_id=?",
              """SELECT s.id,s.name,s.semester FROM attempts at JOIN assessments a ON a.id=at.assessment_id
                 JOIN subjects s ON s.id=a.subject_id WHERE at.student_id=?"""):
        for r in con.execute(q, (sid,)):
            known[r["id"]] = {"id": r["id"], "name": r["name"], "semester": r["semester"]}
    filters = {"subjects": sorted(known.values(), key=lambda x: (x["semester"], x["name"])),
               "semesters": sorted({v["semester"] for v in known.values()})}

    subs = {}

    def sub(r):
        return subs.setdefault(r["sub_id"], {"id": r["sub_id"], "name": r["sub_name"], "semester": r["semester"],
                                             "doubts": 0, "correct": 0, "incorrect": 0, "completed": 0,
                                             "feedback_signals": 0, "score": 0.0})

    topics = {}

    def top(r, topic, unit=None):
        if not topic:
            return None
        t = topics.setdefault((r["sub_id"], topic), {
            "subject": r["sub_name"], "topic": topic, "doubts": 0, "clarifications": 0, "incorrect": 0,
            "correct": 0, "unit": None, "events": []})
        if unit:
            t["unit"] = unit
        return t

    for d in doubts:
        sub(d)["doubts"] += 1
        t = top(d, d["matched_topic"])
        if t:
            t["doubts"] += 1
    for a in attempts:
        s = sub(a)
        s["completed"] += 1
        s["score"] += 1 if a["is_correct"] else 0
        s["correct" if a["is_correct"] else "incorrect"] += 1
        t = top(a, a["topic"], a["unit"])
        if t:
            t["correct" if a["is_correct"] else "incorrect"] += 1
            t["events"].append((a["created_at"], bool(a["is_correct"])))
    for f in latest.values():
        s = sub(f)
        s["feedback_signals"] += 1
        s["score"] += FEEDBACK_WEIGHT[f["choice"]]
    for f in fb_all:   # every feedback event, in order, for the improvement trend
        t = top(f, f["matched_topic"])
        if t:
            t["events"].append((f["created_at"], f["choice"] in ("understood",)) if f["choice"] != "partial"
                               else (f["created_at"], None))
    for c in clar:
        t = top(c, c["topic"], c["unit"])
        if t:
            t["clarifications"] += 1
            t["events"].append((c["created_at"], False))

    subject_rows = []
    total_doubts = sum(s["doubts"] for s in subs.values())
    for s in sorted(subs.values(), key=lambda x: (-x["doubts"], x["name"])):
        signals = s["completed"] + s["feedback_signals"]
        s["signals"] = signals
        s["understanding_pct"] = round(100 * s["score"] / signals) if signals else None
        s["percent"] = round(100 * s["doubts"] / total_doubts) if total_doubts else 0
        del s["score"]
        subject_rows.append(s)

    topic_rows = []
    for t in topics.values():
        ev = [e for e in sorted(t["events"], key=lambda x: x[0]) if e[1] is not None]
        t["improving"] = bool(ev) and ev[-1][1] is True and any(e[1] is False for e in ev[:-1])
        del t["events"]
        topic_rows.append(t)

    frequent = sorted([t for t in topic_rows if t["doubts"] >= 2], key=lambda t: -t["doubts"])[:6]
    repeated = sorted([t for t in topic_rows if t["clarifications"] >= 2], key=lambda t: -t["clarifications"])[:6]
    incorrect = sorted([t for t in topic_rows if t["incorrect"] >= 1], key=lambda t: -t["incorrect"])[:6]
    improving = [t for t in topic_rows if t["improving"]][:6]

    return {
        "has_data": bool(doubts or attempts or fb_all),
        "filters": filters,
        "totals": {"doubts": total_doubts, "assessments": sum(s["completed"] for s in subject_rows),
                   "correct": sum(s["correct"] for s in subject_rows),
                   "incorrect": sum(s["incorrect"] for s in subject_rows)},
        "subjects": subject_rows,
        "frequent_topics": frequent, "repeated_clarification": repeated,
        "incorrect_topics": incorrect, "improving_topics": improving,
        "recommendations": recommendations(subject_rows, topic_rows),
    }


def recommendations(subjects, topics):
    out = []
    for s in subjects:
        pct, n = s["understanding_pct"], s["signals"]
        if pct is not None and n >= MIN_SIGNALS:
            if pct < 50:
                out.append({"kind": "attention", "text": f"Consider revising the fundamental concepts in {s['name']}."})
            elif pct < 75:
                out.append({"kind": "practice", "text": f"Additional practice in {s['name']} may be beneficial."})
            elif s["doubts"] >= 3:
                out.append({"kind": "positive", "text": f"You ask many questions in {s['name']} and your understanding "
                                                        f"results are strong. Keep up the curiosity."})
        elif s["doubts"] >= 3 and n == 0:
            out.append({"kind": "info", "text": f"You have asked several questions in {s['name']}. Complete the practice "
                                                f"questions or share understanding feedback to see how well the concepts are settling."})
    seen_units = set()
    for t in sorted(topics, key=lambda t: -t["clarifications"]):
        if t["clarifications"] < 1:
            continue
        if t["unit"]:
            key = (t["subject"], t["unit"])
            if key in seen_units:
                continue
            seen_units.add(key)
            out.append({"kind": "review", "text": f"Review the topics in {t['unit']} ({t['subject']}) where further "
                                                  f"clarification has been requested."})
        else:
            out.append({"kind": "review", "text": f"Review \u201c{t['topic']}\u201d in {t['subject']}, where further "
                                                  f"clarification has been requested."})
    for t in topics:
        if t["improving"]:
            out.append({"kind": "positive", "text": f"Your understanding of \u201c{t['topic']}\u201d in {t['subject']} is improving."})
    return out[:10]
