"""Safe handling of uploaded images, voice recordings and videos.

Files are validated by declared type, by their real content (magic bytes) and by size,
stored under random names, and only ever served through an access-checked route.
"""
import os
import uuid

from werkzeug.utils import secure_filename

MB = 1024 * 1024
LIMITS = {"image": 8 * MB, "audio": 15 * MB, "video": 100 * MB}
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
    for m in saved:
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
    os.makedirs(upload_dir, exist_ok=True)
    stored = uuid.uuid4().hex + ext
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
    return {"kind": kind, "stored_name": stored, "original_name": shown[:120], "mime": mime, "size": size}
