"""Optional Cloudflare Aura-2 speech with short-lived Twilio media clips."""
from __future__ import annotations

import logging
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import requests

_ACCOUNT = re.compile(r"[0-9a-fA-F]{32}\Z")
_CLIP = re.compile(r"[A-Za-z0-9_-]{32}\Z")
_MAX_BYTES = 384 * 1024
_TTL_SECONDS = 90
_MAX_CLIPS = 64
_DAILY_CHAR_LIMIT = 3000
_SLOTS = threading.BoundedSemaphore(2)
_LOG = logging.getLogger(__name__)
_CONNECT_SECONDS = 0.45
_READ_SECONDS = 1.8
_TOTAL_SECONDS = 2.5


def _db() -> sqlite3.Connection:
    path = Path(tempfile.gettempdir()) / "v7-draco-phone-clips-v1.sqlite3"
    db = sqlite3.connect(path, timeout=0.05)
    db.execute("PRAGMA secure_delete=ON")
    return db


def _init(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS clips (id TEXT PRIMARY KEY, expires REAL, audio BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS daily (day INTEGER PRIMARY KEY, chars INTEGER)")


def _reserve(count: int) -> bool:
    day = int(time.time() // 86400)
    with closing(_db()) as db, db:
        _init(db)
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM daily WHERE day < ?", (day,))
        row = db.execute("SELECT chars FROM daily WHERE day = ?", (day,)).fetchone()
        used = int(row[0]) if row else 0
        if used + count > _DAILY_CHAR_LIMIT:
            return False
        db.execute("INSERT OR REPLACE INTO daily(day, chars) VALUES (?, ?)", (day, used + count))
        return True


def _store(audio: bytes) -> str | None:
    now = time.time()
    with closing(_db()) as db, db:
        _init(db)
        db.execute("DELETE FROM clips WHERE expires <= ?", (now,))
        if db.execute("SELECT COUNT(*) FROM clips").fetchone()[0] >= _MAX_CLIPS:
            return None
        clip = secrets.token_urlsafe(24)
        db.execute("INSERT INTO clips(id, expires, audio) VALUES (?, ?, ?)", (clip, now + _TTL_SECONDS, audio))
        return clip


def read_clip(clip: str) -> bytes | None:
    if not _CLIP.fullmatch(clip):
        return None
    try:
        with closing(_db()) as db, db:
            db.execute("DELETE FROM clips WHERE expires <= ?", (time.time(),))
            row = db.execute("SELECT audio FROM clips WHERE id = ? AND expires > ?", (clip, time.time())).fetchone()
            return bytes(row[0]) if row else None
    except sqlite3.Error:
        return None


def speak(text: str, language: str, tenant: str) -> str | None:
    """Return an opaque clip ID, or let the caller fall back to its current Twilio voice."""
    account = os.getenv("V7_DRACO_CF_ACCOUNT", "").strip()
    token = os.getenv("V7_DRACO_CF_TOKEN", "").strip()
    opted_in = os.getenv("V7_DRACO_TENANT", "").strip()
    if not opted_in or tenant != opted_in:
        return None
    if language.lower() not in {"en", "en-gb"}:
        _LOG.info("draco_fallback reason=unsupported_language")
        return None
    if not _ACCOUNT.fullmatch(account) or not token:
        _LOG.warning("draco_fallback reason=invalid_configuration")
        return None
    if not 1 <= len(text) <= 650:
        _LOG.info("draco_fallback reason=text_length")
        return None
    if not _SLOTS.acquire(blocking=False):
        _LOG.info("draco_fallback reason=concurrency_limit")
        return None
    started = time.monotonic()

    def outcome(reason: str, status: int = 0) -> None:
        _LOG.info("draco_synthesis outcome=%s upstream_status=%d elapsed_ms=%d",
                  reason, status, int((time.monotonic() - started) * 1000))

    try:
        if not _reserve(len(text)):
            outcome("daily_limit")
            return None
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/deepgram/aura-2-en"
        with requests.post(url, headers={"Authorization": f"Bearer {token}", "Accept": "audio/mpeg"},
                           json={"text": text, "speaker": "draco", "encoding": "mp3"},
                           timeout=(_CONNECT_SECONDS, _READ_SECONDS), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                outcome("provider_http_error", response.status_code)
                return None
            if response.headers.get("Content-Type", "").split(";")[0].strip().lower() != "audio/mpeg":
                outcome("unexpected_content_type", response.status_code)
                return None
            audio = bytearray()
            for chunk in response.iter_content(chunk_size=8192):
                if time.monotonic() - started > _TOTAL_SECONDS:
                    outcome("total_timeout", response.status_code)
                    return None
                if len(audio) + len(chunk) > _MAX_BYTES:
                    outcome("audio_too_large", response.status_code)
                    return None
                audio.extend(chunk)
            if len(audio) < 64 or not (audio.startswith(b"ID3") or audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0):
                outcome("invalid_mp3", response.status_code)
                return None
            clip = _store(bytes(audio))
            outcome("clip_created" if clip else "clip_store_full", response.status_code)
            return clip
    except requests.Timeout:
        outcome("provider_timeout")
        return None
    except requests.RequestException:
        outcome("provider_transport_error")
        return None
    except (sqlite3.Error, OSError):
        outcome("local_storage_error")
        return None
    finally:
        _SLOTS.release()
