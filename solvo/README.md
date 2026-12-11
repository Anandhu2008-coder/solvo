# SOLVO

A safe space for students to ask doubts, and for teachers to understand and answer them.
Stack: Flask + SQLite + Jinja templates + vanilla JavaScript (Recharts on the analytics page).

## Run
`python -m pip install -r requirements.txt`, copy `.env.example` to `.env` (optional: add `ANTHROPIC_API_KEY`), then `python app.py`.
Or open `run_silent_struggle.py` in IDLE and press F5 (it refreshes the code and keeps your database, `.env` and uploads).

## What is new in this version
* Teaching progress and the weekly planner start **empty**; nothing is pre-filled. The AI validates against the syllabus only when progress is empty and never rejects a genuine doubt for that reason.
* Students attach images and record voice messages (record / pause / resume / stop / replay / delete) to a doubt. Teachers reply with text, voice, images, handwritten photos and video.
* Resolving a doubt drafts an MCQ for teacher review (AI key needed); teachers can also build MCQs under *Concept Understanding Assessments*. Grading and credits are server-side; the correct answer is never sent before the student submits.
* Without an MCQ, students give manual understanding feedback (four fixed statements).
* *My Learning Analytics* (`/analytics`): real data, Recharts pie and bar charts, filters, recommendations.
* Notification bell for both roles; credit ledger with duplicate protection.

## Credit policy (enforced only in `services.py`)
First valid doubt of the day +5 · each additional distinct valid doubt +3 · meaningful follow-up +2 (once per doubt) · helpful participation +1 ("same doubt", once per doubt, 3 per day) · correct MCQ +5 (once per assessment).
Doubts, follow-ups and helpful participation share the 20-credit daily limit. MCQ rewards are a separate bucket with their own 20-credit daily limit. Incorrect answers carry no penalty. Anonymous and identified doubts earn identically. Days are UTC.

## Storage and privacy
Uploads live in `uploads/` under random names and are served only through `/files/<id>`, which checks that the requester is the student who owns the doubt or the teacher of its subject. Types are checked by declared type and real file content; limits: images 8 MB, voice 15 MB, video 100 MB.
Teacher-facing API responses never contain an anonymous student's id or name, and attachment file names are replaced by neutral labels for anonymous doubts. A voice recording can still reveal who is speaking.

## Tests
`python -m unittest tests.test_app`
