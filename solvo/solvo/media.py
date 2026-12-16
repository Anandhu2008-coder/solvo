"""Safe handling of uploaded images, voice recordings and videos.

Files are validated by declared type, by their real content (magic bytes) and by size,
stored under random names, and only ever served through an access-checked route.

Storage backends:
1. Supabase Storage (when SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY are set)
2. PostgreSQL BYTEA fallback (when DATABASE_URL is set without Supabase Storage, <= 15 MB)
3. Local filesystem (UPLOAD_DIR, default for local dev & unit tests)
"""
import io
import os
import uuid

import requests
from werkzeug.utils import secure_filename

import db

MB = 1024 * 1024
LIMITS = {"image": 8 * MB, "audio": 15 * MB, "video": 100 * MB}
MAX_DB_BYTES = 15 * MB
MAX_DOUBT_IMAGES = 6
MAX_RESPONSE_FILES = 10

# declared mime type -> (kind, stored extension, accepted real content types)
ALLOWED = {
    "image/jpeg": ("image", ".jpg", {"jpeg"}),
    "image/png": ("image", ".png", {"png"}),
    "image/webp": ("image", ".webp", {"webp"}),
    "image/gif": ("image", ".gif", {"gif"}),
    "audio/webm": ("audio", ".webm", {"webm"}),
    "audio/ogg": ("audio", ".ogg", {"ogg"}),
    "audio/mp4": ("audio", ".m4a", {"mp4"}),
    "audio/x-m4a": ("audio", ".m4a", {"mp4"}),
    "audio/mpeg": ("audio", ".mp3", {"mp3"}),
    "audio/wav": ("audio", ".wav", {"wav"}),
    "audio/x-wav": ("audio", ".wav", {"wav"}),
    "video/mp4": ("video", ".mp4", {"mp4"}),
    "video/webm": ("video", ".webm", {"webm"}),
    "video/quicktime": ("video", ".mov", {"mp4"}),
}


class MediaError(Exception):
    """A validation problem that is safe to show to the user."""


def _supabase_cfg():
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    bucket = os.environ.get("SUPABASE_BUCKET", "solvo-uploads").strip() or "solvo-uploads"
    return (url, key, bucket) if (url and key) else None


def _supabase_headers(key, extra=None):
    h = {"Authorization": f"Bearer {key}", "apikey": key}
    if extra:
        h.update(extra)
    return h


def _ensure_bucket(url, key, bucket):
    requests.post(
        f"{url}/storage/v1/bucket",
        headers=_supabase_headers(key, {"Content-Type": "application/json"}),
        json={"id": bucket, "name": bucket, "public": False},
        timeout=15,
    )


def _upload_supabase(stored_name, data, mime):
    cfg = _supabase_cfg()
    if not cfg:
        return False
    url, key, bucket = cfg
    endpoint = f"{url}/storage/v1/object/{bucket}/{stored_name}"
    headers = _supabase_headers(key, {"Content-Type": mime, "x-upsert": "true"})
    r = requests.post(endpoint, headers=headers, data=data, timeout=60)
    if r.status_code in (400, 404) and "bucket" in r.text.lower():
        _ensure_bucket(url, key, bucket)
        r = requests.post(endpoint, headers=headers, data=data, timeout=60)
    if not r.ok:
        raise MediaError("Could not store uploaded file in Supabase Storage.")
    return True


def fetch_supabase(stored_name):
    cfg = _supabase_cfg()
    if not cfg:
        return None
    url, key, bucket = cfg
    r = requests.get(
        f"{url}/storage/v1/object/{bucket}/{stored_name}",
        headers=_supabase_headers(key),
        timeout=30,
    )
    return r.content if r.ok else None


def sniff(head):
    """Identify a file by its first bytes."""
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"\x1aE\xdf\xa3":
        return "webm"
    if head[:4] == b"OggS":
        return "ogg"
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide"):
        return "mp4"
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mp3"
    return None


def cleanup(upload_dir, saved):
    cfg = _supabase_cfg()
    for m in saved:
        storage = m.get("storage", "local")
        if storage == "supabase" and cfg:
            url, key, bucket = cfg
            try:
                requests.delete(
                    f"{url}/storage/v1/object/{bucket}/{m['stored_name']}",
                    headers=_supabase_headers(key),
                    timeout=10,
                )
            except requests.RequestException:
                pass
        elif storage == "local":
            try:
                os.remove(os.path.join(upload_dir, m["stored_name"]))
            except OSError:
                pass


def save_upload(fs, upload_dir, allowed_kinds):
    """Validate and store one werkzeug FileStorage. Returns a metadata dict."""
    shown = secure_filename(fs.filename or "") or "file"
    mime = (fs.mimetype or "").split(";")[0].strip().lower()
    spec = ALLOWED.get(mime)
    if not spec:
        raise MediaError(f"\u201c{shown}\u201d is not a supported file type.")
    kind, ext, sniffs = spec
    if kind not in allowed_kinds:
        raise MediaError(f"\u201c{shown}\u201d: {kind} files are not accepted here.")
    limit = LIMITS[kind]
    head = fs.stream.read(32)
    if not head:
        raise MediaError(f"\u201c{shown}\u201d is empty.")
    if sniff(head) not in sniffs:
        raise MediaError(f"\u201c{shown}\u201d does not look like a valid {kind} file.")
    stored = uuid.uuid4().hex + ext

    use_supabase = _supabase_cfg() is not None
    use_pg_db = db.is_postgres() and not use_supabase

    if use_supabase or use_pg_db:
        buf = io.BytesIO()
        buf.write(head)
        size = len(head)
        while True:
            chunk = fs.stream.read(256 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise MediaError(f"\u201c{shown}\u201d is larger than the {limit // MB} MB limit for {kind} files.")
            buf.write(chunk)
        raw = buf.getvalue()
        if use_supabase:
            _upload_supabase(stored, raw, mime)
            return {
                "kind": kind, "stored_name": stored, "original_name": shown[:120],
                "mime": mime, "size": size, "storage": "supabase", "file_data": None,
            }
        if size <= MAX_DB_BYTES:
            return {
                "kind": kind, "stored_name": stored, "original_name": shown[:120],
                "mime": mime, "size": size, "storage": "db", "file_data": raw,
            }
        # Fallback to local disk for >15 MB videos when no Supabase Storage bucket is configured
        os.makedirs(upload_dir, exist_ok=True)
        with open(os.path.join(upload_dir, stored), "wb") as out:
            out.write(raw)
        return {
            "kind": kind, "stored_name": stored, "original_name": shown[:120],
            "mime": mime, "size": size, "storage": "local", "file_data": None,
        }

    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir, stored)
    size = len(head)
    try:
        with open(path, "wb") as out:
            out.write(head)
            while True:
                chunk = fs.stream.read(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise MediaError(f"\u201c{shown}\u201d is larger than the {limit // MB} MB limit for {kind} files.")
                out.write(chunk)
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return {
        "kind": kind, "stored_name": stored, "original_name": shown[:120],
        "mime": mime, "size": size, "storage": "local", "file_data": None,
    }
