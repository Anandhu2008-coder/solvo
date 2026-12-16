import io, os, sys, tempfile, unittest, json
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ["SILENT_STRUGGLE_DB"] = os.path.join(TMP, "t.db")
os.environ["SOLVO_UPLOAD_DIR"] = os.path.join(TMP, "up")
os.environ["ANTHROPIC_API_KEY"] = ""
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A, ai, services   # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
WEBM = b"\x1aE\xdf\xa3" + b"0" * 64
H = {"X-Requested-With": "solvo"}


def client(email, role, name=None):
    c = A.app.test_client()
    c.post("/register", data={"name": name or email, "email": email, "password": "password1", "role": role})
    c.post("/login", data={"email": email, "password": "password1"})
    return c


def jpost(c, url, body):
    return c.post(url, json=body)


class Base(unittest.TestCase):
    n = 0

    def setUp(self):
        Base.n += 1
        k = Base.n
        self.t = client(f"t{k}@x.com", "teacher", "Teacher One")
        self.s = client(f"s{k}@x.com", "student", "Real Name")
        self.s2 = client(f"u{k}@x.com", "student", "Other Student")
        self.t.post("/subject/create", data={"department": "CSE", "semester": "3", "name": f"Data Structures {k}",
                                             "topics": "Arrays\nLinked Lists | Arrays\nTrees | Linked Lists"})
        with A.db() as con:
            self.sid = con.execute("SELECT id FROM subjects WHERE name=?", (f"Data Structures {k}",)).fetchone()[0]

    def doubt(self, c=None, q="How does a linked list insertion work at the head?", identity="anonymous", files=None):
        data = {"question": q, "subject_id": str(self.sid), "identity_mode": identity}
        data.update(files or {})
        return (c or self.s).post("/api/doubt/submit", data=data, headers=H, content_type="multipart/form-data")

    def respond(self, did, status="resolved", text="Insert by re-pointing head."):
        return self.t.post(f"/api/doubt/{did}/respond", data={"text": text, "status": status}, headers=H,
                           content_type="multipart/form-data")

    def credits(self, c):
        return c.get("/api/my-doubts").get_json()["credits"]


class EmptyProgress(Base):
    def test_new_teacher_has_nothing(self):
        c = client("fresh@x.com", "teacher")
        with A.db() as con:
            uid = con.execute("SELECT id FROM users WHERE email='fresh@x.com'").fetchone()[0]
            self.assertEqual(con.execute("SELECT COUNT(*) FROM subjects WHERE teacher_id=?", (uid,)).fetchone()[0], 0)
        self.assertEqual(c.get("/api/teacher/plan").get_json()["entries"], [])
        self.assertIn(b"No teaching progress has been added yet", c.get("/home").data)

    def test_new_syllabus_topics_are_untracked_and_planner_empty(self):
        d = self.t.get(f"/api/subject/{self.sid}/topics").get_json()
        self.assertFalse(d["progress_entered"])
        self.assertTrue(all(t["status"] == "" for t in d["topics"]))
        self.assertEqual(self.t.get("/api/teacher/plan").get_json()["entries"], [])

    def test_ai_never_rejects_when_progress_empty(self):
        topics = self.t.get(f"/api/subject/{self.sid}/topics").get_json()["topics"]
        subj = {"name": "DS", "department": "CSE", "semester": 3, "description": ""}
        a = ai.analyze(subj, topics, "Explain linked lists please", use_ai=False)
        self.assertTrue(a["credit_eligible"])
        self.assertTrue(a["classification"].startswith("Syllabus-related"))
        self.assertEqual(a["prereq_gaps"], 0)            # unknown progress is not a gap
        self.assertIn("NOT entered", ai.build_system_prompt(subj, [dict(t) for t in topics]))

    def test_progress_update_and_planner(self):
        d = self.t.get(f"/api/subject/{self.sid}/topics").get_json()
        tid = d["topics"][0]["id"]
        self.t.post(f"/subject/{self.sid}/progress", data={f"topic_{tid}": "planned_week"})
        d = self.t.get(f"/api/subject/{self.sid}/topics").get_json()
        self.assertTrue(d["progress_entered"])
        r = jpost(self.t, "/api/teacher/plan", {"subject_id": self.sid, "topic_id": tid, "plan_date": "2026-12-14"})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(len(self.t.get("/api/teacher/plan").get_json()["entries"]), 1)


class Uploads(Base):
    def test_submit_with_image_and_voice_and_credits(self):
        r = self.doubt(files={"images": [(io.BytesIO(PNG), "a.png", "image/png")],
                              "voice": (io.BytesIO(WEBM), "v.webm", "audio/webm")})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["earned"], 5)
        d = self.s.get("/api/my-doubts").get_json()["doubts"][0]
        self.assertEqual([a["kind"] for a in d["attachments"]], ["image", "audio"])
        self.assertEqual(self.s.get(d["attachments"][0]["url"]).status_code, 200)
        self.assertEqual(self.s2.get(d["attachments"][0]["url"]).status_code, 404)
        self.assertEqual(self.t.get(d["attachments"][0]["url"]).status_code, 200)

    def test_rejects_bad_files(self):
        r = self.doubt(files={"images": [(io.BytesIO(b"not an image at all"), "a.png", "image/png")]})
        self.assertEqual(r.status_code, 400)
        r = self.doubt(files={"images": [(io.BytesIO(b"<svg/>"), "a.svg", "image/svg+xml")]})
        self.assertEqual(r.status_code, 400)
        with A.db() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM doubts WHERE subject_id=?", (self.sid,)).fetchone()[0], 0)

    def test_too_many_images(self):
        files = [(io.BytesIO(PNG), f"{i}.png", "image/png") for i in range(7)]
        self.assertEqual(self.doubt(files={"images": files}).status_code, 400)

    def test_csrf_header_required(self):
        r = self.s.post("/api/doubt/submit", data={"question": "x" * 20, "subject_id": str(self.sid)})
        self.assertEqual(r.status_code, 400)


class Credits(Base):
    def test_first_extra_and_cap(self):
        self.assertEqual(self.doubt().get_json()["earned"], 5)
        self.assertEqual(self.doubt(q="What is the difference between arrays and linked lists?").get_json()["earned"], 3)
        self.assertEqual(self.credits(self.s), 8)
        for i in range(6):
            self.doubt(q=f"Another distinct arrays question number {i} about memory?")
        self.assertLessEqual(self.credits(self.s), 20)

    def test_anonymous_and_identified_equal(self):
        a = self.doubt(identity="anonymous").get_json()["earned"]
        b = self.doubt(c=self.s2, identity="identified").get_json()["earned"]
        self.assertEqual(a, b)

    def test_duplicate_doubt_rejected(self):
        self.doubt()
        self.assertEqual(self.doubt().status_code, 409)
        self.assertEqual(self.credits(self.s), 5)

    def test_award_idempotent(self):
        with A.db() as con:
            uid = con.execute("SELECT id FROM users WHERE email=?", (f"s{Base.n}@x.com",)).fetchone()[0]
            self.assertEqual(services.award(con, uid, 5, "mcq_correct", "assessment", 999, "mcq"), 5)
            self.assertEqual(services.award(con, uid, 5, "mcq_correct", "assessment", 999, "mcq"), 0)


class Flow(Base):
    def test_anonymity_in_teacher_api(self):
        self.doubt(identity="anonymous", files={"images": [(io.BytesIO(PNG), "Real_Name_work.png", "image/png")]})
        raw = self.t.get("/api/teacher/doubts").data.decode()
        self.assertNotIn("Real Name", raw)
        self.assertNotIn("student_id", raw)
        self.assertNotIn("Real_Name", raw)
        self.assertIn("Anonymous student", raw)

    def test_identified_shows_name(self):
        self.doubt(identity="identified")
        self.assertIn("Real Name", self.t.get("/api/teacher/doubts").data.decode())

    def test_teacher_multimedia_response_and_notifications(self):
        did = self.doubt().get_json()["doubt_id"]
        r = self.t.post(f"/api/doubt/{did}/respond", headers=H, content_type="multipart/form-data",
                        data={"text": "See diagram", "status": "answered",
                              "files": [(io.BytesIO(PNG), "d.png", "image/png"), (io.BytesIO(WEBM), "v.webm", "audio/webm")]})
        self.assertEqual(r.status_code, 200, r.get_json())
        d = self.s.get("/api/my-doubts").get_json()["doubts"][0]
        self.assertEqual(d["status"], "Answered")
        self.assertEqual(len(d["responses"][0]["attachments"]), 2)
        types = [n["type"] for n in self.s.get("/api/notifications").get_json()["items"]]
        self.assertIn("teacher_response", types)
        tt = [n["type"] for n in self.t.get("/api/notifications").get_json()["items"]]
        self.assertIn("new_doubt", tt)
        self.assertEqual(self.respond(did, text="").status_code, 400)

    def test_manual_feedback_flow(self):
        did = self.doubt().get_json()["doubt_id"]
        self.assertEqual(jpost(self.s, f"/api/doubt/{did}/feedback", {"choice": "understood"}).status_code, 409)
        self.respond(did)
        d = self.s.get("/api/my-doubts").get_json()["doubts"][0]
        self.assertTrue(d["show_feedback"])
        r = jpost(self.s, f"/api/doubt/{did}/feedback", {"choice": "clarification"})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(self.s.get("/api/my-doubts").get_json()["doubts"][0]["status"], "Follow-up")
        self.respond(did, text="More detail here")
        r = jpost(self.s, f"/api/doubt/{did}/feedback", {"choice": "understood"})
        self.assertEqual(r.get_json()["feedback"]["text"], "I have understood the concept clearly.")
        types = [n["type"] for n in self.t.get("/api/notifications").get_json()["items"]]
        self.assertIn("feedback_clarification", types)
        self.assertIn("feedback_understood", types)

    def test_followup_credit_once(self):
        did = self.doubt().get_json()["doubt_id"]
        self.assertEqual(jpost(self.s, f"/api/doubt/{did}/clarify", {"message": "I am still unsure about the head pointer"}).status_code, 409)
        self.respond(did, "answered")
        a = jpost(self.s, f"/api/doubt/{did}/clarify", {"message": "I am still unsure about the head pointer"}).get_json()
        self.respond(did, "answered")
        b = jpost(self.s, f"/api/doubt/{did}/clarify", {"message": "Could you also explain the tail pointer?"}).get_json()
        self.assertEqual((a["earned"], b["earned"]), (2, 0))

    def test_support_helpful_credit(self):
        did = self.doubt().get_json()["doubt_id"]
        r = self.s2.post(f"/api/doubt/{did}/support", headers=H).get_json()
        self.assertEqual(r["earned"], 1)
        self.assertFalse(self.s2.post(f"/api/doubt/{did}/support", headers=H).get_json()["ok"])
        self.assertFalse(self.s.post(f"/api/doubt/{did}/support", headers=H).get_json()["ok"])


class MCQ(Base):
    def mcq_body(self, dids, **kw):
        b = {"subject_id": self.sid, "unit": "Unit 3", "topic_title": "Linked Lists", "question": "What is the cost of head insertion?",
             "options": ["O(1)", "O(n)", "O(log n)", "O(n^2)"], "correct_index": 0, "explanation": "No traversal needed.",
             "audience": "askers", "doubt_ids": dids, "publish": True}
        b.update(kw)
        return b

    def test_ai_draft_then_publish_and_grade(self):
        did = self.doubt().get_json()["doubt_id"]
        self.assertEqual(self.t.post(f"/api/doubt/{did}/generate-mcq", headers=H).status_code, 409)   # not resolved yet
        self.respond(did)
        r = self.t.post(f"/api/doubt/{did}/generate-mcq", headers=H).get_json()
        self.assertFalse(r["ok"])                                  # offline: no draft, clear message
        fake = {"question": "Which cost applies to head insertion?", "options": ["O(1)", "O(n)", "O(log n)", "O(n^2)"],
                "correct_index": 0, "explanation": "No traversal."}
        with mock.patch.object(ai, "ai_enabled", return_value=True), mock.patch.object(ai, "call_claude", return_value=fake):
            r = self.t.post(f"/api/doubt/{did}/generate-mcq", headers=H).get_json()
        self.assertTrue(r["ok"])
        aid = r["assessment_id"]
        self.assertEqual([a for a in self.s.get("/api/assessments").get_json()["assessments"] if a["id"] == aid], [])  # drafts are invisible
        det = self.t.get(f"/api/teacher/assessments/{aid}").get_json()
        self.assertEqual(det["status"], "draft")
        self.assertEqual(sum(o["correct"] for o in det["options"]), 1)
        self.assertTrue(self.t.post(f"/api/teacher/assessments/{aid}/publish", headers=H).get_json()["ok"])
        lst = [a for a in self.s.get("/api/assessments").get_json()["assessments"] if a["id"] == aid]
        self.assertEqual(lst[0]["state"], "pending")
        view = self.s.get(f"/api/assessments/{aid}").get_json()
        self.assertNotIn("is_correct", json.dumps(view["options"]))
        self.assertIsNone(view["result"])
        self.assertNotIn("No traversal", json.dumps(view))                              # explanation hidden pre-answer
        self.assertFalse(self.s.get("/api/my-doubts").get_json()["doubts"][0]["show_feedback"])
        with A.db() as con:
            correct = con.execute("SELECT id FROM assessment_options WHERE assessment_id=? AND is_correct=1", (aid,)).fetchone()[0]
        before = self.credits(self.s)
        r = jpost(self.s, f"/api/assessments/{aid}/submit", {"option_id": correct}).get_json()
        self.assertEqual((r["label"], r["earned"]), ("Concept Understood", 5))
        self.assertEqual(self.credits(self.s), before + 5)
        self.assertEqual(jpost(self.s, f"/api/assessments/{aid}/submit", {"option_id": correct}).status_code, 409)
        self.assertEqual(self.credits(self.s), before + 5)                                # no repeat reward
        res = self.t.get(f"/api/teacher/assessments/{aid}").get_json()["results"]
        self.assertEqual(res[0]["student"], "Anonymous student")
        self.assertEqual(res[0]["outcome"], "Concept Understood")
        self.assertIn("mcq_completed", [n["type"] for n in self.t.get("/api/notifications").get_json()["items"]])

    def test_incorrect_no_penalty_and_clarify(self):
        did = self.doubt(identity="identified").get_json()["doubt_id"]
        self.respond(did)
        aid = jpost(self.t, "/api/teacher/assessments/save", self.mcq_body([did])).get_json()["id"]
        with A.db() as con:
            wrong = con.execute("SELECT id FROM assessment_options WHERE assessment_id=? AND is_correct=0", (aid,)).fetchone()[0]
        before = self.credits(self.s)
        r = jpost(self.s, f"/api/assessments/{aid}/submit", {"option_id": wrong}).get_json()
        self.assertEqual((r["label"], r["earned"]), ("Further Clarification Required", 0))
        self.assertEqual(self.credits(self.s), before)
        self.assertTrue(jpost(self.s, f"/api/assessments/{aid}/clarify", {}).get_json()["ok"])
        self.assertEqual(self.s.get("/api/my-doubts").get_json()["doubts"][0]["status"], "Follow-up")
        done = self.s.get(f"/api/assessments/{aid}").get_json()
        self.assertTrue(done["result"]["correct_option_id"])

    def test_other_students_cannot_see_targeted_assessment(self):
        did = self.doubt().get_json()["doubt_id"]
        aid = jpost(self.t, "/api/teacher/assessments/save", self.mcq_body([did])).get_json()["id"]
        self.assertEqual(self.s2.get(f"/api/assessments/{aid}").status_code, 404)
        self.assertNotIn(self.sid, [a.get("sid") for a in self.s2.get("/api/assessments").get_json()["assessments"]])
        self.assertEqual([a for a in self.s2.get("/api/assessments").get_json()["assessments"] if a["id"] == aid], [])

    def test_all_audience_deadline_and_validation(self):
        r = jpost(self.t, "/api/teacher/assessments/save", self.mcq_body([], audience="all", deadline="2020-01-01T00:00:00Z"))
        aid = r.get_json()["id"]
        self.assertEqual([a for a in self.s2.get("/api/assessments").get_json()["assessments"] if a["id"] == aid][0]["state"], "expired")
        with A.db() as con:
            o = con.execute("SELECT id FROM assessment_options WHERE assessment_id=? LIMIT 1", (aid,)).fetchone()[0]
        self.assertEqual(jpost(self.s2, f"/api/assessments/{aid}/submit", {"option_id": o}).status_code, 409)
        bad = jpost(self.t, "/api/teacher/assessments/save", self.mcq_body([], options=["A", "A", "B", "C"]))
        self.assertEqual(bad.status_code, 400)
        noexp = jpost(self.t, "/api/teacher/assessments/save", self.mcq_body([], audience="all", explanation=""))
        self.assertEqual(noexp.status_code, 400)
        self.assertTrue(noexp.get_json()["saved_as_draft"])
        self.assertEqual(jpost(self.t, "/api/teacher/assessments/save", self.mcq_body([], audience="askers")).status_code, 400)

    def test_validate_mcq(self):
        self.assertIsNone(ai.validate_mcq({"question": "short", "options": ["a"] * 4, "correct_index": 0, "explanation": ""}))
        ok = ai.validate_mcq({"question": "A reasonable question?", "options": ["w", "x", "y", "z"], "correct_index": 2, "explanation": "e"})
        self.assertEqual(ok["options"][ok["correct_index"]], "y")


class Analytics(Base):
    def test_empty_state(self):
        d = self.s.get("/api/analytics").get_json()
        self.assertFalse(d["has_data"])
        self.assertEqual(d["recommendations"], [])

    def test_real_data_and_not_penalising_many_doubts(self):
        ids = [self.doubt(q=f"Distinct linked list question number {i} please?").get_json()["doubt_id"] for i in range(4)]
        d = self.s.get("/api/analytics").get_json()
        self.assertEqual(d["totals"]["doubts"], 4)
        self.assertIsNone(d["subjects"][0]["understanding_pct"])
        self.assertTrue(any("complete the practice" in r["text"].lower() for r in d["recommendations"]))
        self.assertFalse(any("revising" in r["text"] for r in d["recommendations"]))
        for did in ids[:2]:
            self.respond(did)
            jpost(self.s, f"/api/doubt/{did}/feedback", {"choice": "clarification"})
        d = self.s.get("/api/analytics").get_json()
        self.assertEqual(d["subjects"][0]["understanding_pct"], 0)
        self.assertTrue(any("fundamental" in r["text"] for r in d["recommendations"]))
        self.assertEqual(self.s.get("/api/analytics?period=week").get_json()["totals"]["doubts"], 4)
        self.assertEqual(self.s.get("/api/analytics?semester=9").get_json()["totals"]["doubts"], 0)

    def test_other_students_data_isolated(self):
        self.doubt()
        self.assertEqual(self.s2.get("/api/analytics").get_json()["totals"]["doubts"], 0)


if __name__ == "__main__":
    unittest.main()
