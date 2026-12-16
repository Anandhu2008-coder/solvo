# SOLVO

A safe space for students to ask doubts, and for teachers to understand and answer them.
Stack: Flask + PostgreSQL (Supabase) / SQLite (local) + Jinja templates + vanilla JavaScript (Recharts on the analytics page).

## Run locally
`python -m pip install -r requirements.txt`, copy `.env.example` to `.env` (optional: add `ANTHROPIC_API_KEY`), then `python app.py`.
Without `DATABASE_URL`, the app uses local SQLite (`silent_struggle.db`) and `uploads/`.

## Deploy permanently on Render + Supabase
Render's free filesystem is ephemeral (wipes local SQLite files on restart/sleep). To make accounts, doubts, and uploads permanent:

1. **Create a Supabase project** (free tier).
2. In Supabase, open **Connect → Connection String** and copy the **Session Pooler** (or Transaction Pooler) URI (`postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres`).
3. On **Render**, set these Environment Variables on your Web Service:
   - `DATABASE_URL` = your Supabase Postgres URI
   - `SECRET_KEY` = a long random string (so login sessions stay valid across restarts)
   - `FLASK_DEBUG` = `0`
   - `ANTHROPIC_API_KEY` = (optional) your Anthropic key
   - *(Optional for large video uploads up to 100 MB)* `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` (images & voice notes up to 15 MB automatically persist in PostgreSQL if these are omitted).
4. Set Render **Build Command** to `pip install -r requirements.txt` and **Start Command** to `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120` (also included in `render.yaml` and `Procfile`).

## Tests
`python -m unittest tests.test_app`
