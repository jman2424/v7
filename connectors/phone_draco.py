"""Optional Cloudflare Aura-2 speech with short-lived Twilio media clips."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from collections.abc import Collection
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import closing
from pathlib import Path

import requests

from service.runtime_paths import data_root

_ACCOUNT = re.compile(r"[0-9a-fA-F]{32}\Z")
_CLIP = re.compile(r"[A-Za-z0-9_-]{32}\Z")
_MAX_BYTES = 384 * 1024
_TTL_SECONDS = 90
_MAX_CLIPS = 64
_DAILY_CHAR_LIMIT = 3000
_SLOTS = threading.BoundedSemaphore(3)
_MAX_DYNAMIC_PARTS = 2
_PART_CHARS = 90
_PHRASE_TTL_SECONDS = 7 * 86400
# Fixed wording plus the business's own published answers. The oldest make room.
_MAX_PHRASES = 200
_COOLDOWN_SECONDS = 10
_LIMITED_COOLDOWN_SECONDS = 300
# Cloudflare sends 429 both for a brief busy moment and for a spent allowance.
_CAPACITY_CODE = 3040
_ALLOWANCE_CODE = 3036
_RETRY_PAUSE_SECONDS = 0.15
_SLOT_WAIT_SECONDS = 1.5
# Threads start on first use, so nothing is shared across worker forks.
_POOL = ThreadPoolExecutor(max_workers=9, thread_name_prefix="draco")
_PREPARE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="draco-ready")
_CLAIM_LOCK = threading.Lock()
_PREPARE_SLOTS = threading.BoundedSemaphore(2)
_THREAD_HTTP = threading.local()
_ORIGINAL_REQUESTS_POST = requests.post
_paused_until = 0.0
_failures = 0
_LOG = logging.getLogger(__name__)
_CONNECT_SECONDS = 1.0
_READ_SECONDS = 7.0
# Full MP3 generation can outlast a single webhook wait. Keep the producer
# running across signed polls while bounding every individual request.
_TOTAL_SECONDS = 9.0
_READY_TTL = _TTL_SECONDS / 2
_MAX_REPLY_CHARS = 1800


def _db() -> sqlite3.Connection:
    path = Path(tempfile.gettempdir()) / "v7-draco-phone-clips-v1.sqlite3"
    db = sqlite3.connect(path, timeout=0.5)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA secure_delete=ON")
    return db


def _phrase_db() -> sqlite3.Connection:
    """Reusable speech survives a release on the data disk. Caller clips never go here."""
    root = data_root()
    if root is None:
        db = _db()
    else:
        folder = root / "cache"
        folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(folder / "draco-phrases-v1.sqlite3", timeout=0.5)
        db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS phrases (id TEXT PRIMARY KEY, expires REAL, audio BLOB)")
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
        if used + count > _daily_limit():
            return False
        db.execute("INSERT OR REPLACE INTO daily(day, chars) VALUES (?, ?)", (day, used + count))
        return True


def _refund(count: int) -> None:
    """Return characters the provider definitely rejected."""
    try:
        with closing(_db()) as db, db:
            db.execute("UPDATE daily SET chars = MAX(0, chars - ?) WHERE day = ?", (count, int(time.time() // 86400)))
    except sqlite3.Error:
        _LOG.info("draco_refund outcome=skipped")


def _store(parts: list[bytes]) -> list[str] | None:
    """Save one reply's short-lived clips together."""
    now = time.time()
    with closing(_db()) as db, db:
        _init(db)
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM clips WHERE expires <= ?", (now,))
        if db.execute("SELECT COUNT(*) FROM clips").fetchone()[0] + len(parts) > _MAX_CLIPS:
            return None
        clips = [secrets.token_urlsafe(24) for _ in parts]
        db.executemany("INSERT INTO clips(id, expires, audio) VALUES (?, ?, ?)",
                       [(clip, now + _TTL_SECONDS, audio) for clip, audio in zip(clips, parts, strict=True)])
        return clips


def _keep_phrases(phrases: dict[str, bytes]) -> None:
    """Keep reusable speech. The current reply never depends on this succeeding."""
    if not phrases:
        return
    now = time.time()
    try:
        with closing(_phrase_db()) as db, db:
            db.execute("DELETE FROM phrases WHERE expires <= ?", (now,))
            db.executemany("INSERT OR REPLACE INTO phrases(id, expires, audio) VALUES (?, ?, ?)",
                           [(_phrase_id(text), now + _PHRASE_TTL_SECONDS, audio) for text, audio in phrases.items()])
            db.execute("DELETE FROM phrases WHERE id NOT IN (SELECT id FROM phrases ORDER BY expires DESC LIMIT ?)",
                       (_MAX_PHRASES,))
    except (sqlite3.Error, OSError):
        _LOG.info("draco_phrases outcome=not_kept")


def _phrase_id(text: str) -> str:
    return hashlib.sha256(b"draco-v1:" + text.encode()).hexdigest()


def _saved_phrases(texts: Collection[str]) -> dict[str, bytes]:
    if not texts:
        return {}
    found = {}
    try:
        with closing(_phrase_db()) as db:
            for text in texts:
                row = db.execute("SELECT audio FROM phrases WHERE id = ? AND expires > ?",
                                 (_phrase_id(text), time.time())).fetchone()
                if row:
                    found[text] = bytes(row[0])
    except (sqlite3.Error, OSError):
        _LOG.info("draco_phrases outcome=unavailable")
    return found


def read_clip(clip: str) -> bytes | None:
    if not _CLIP.fullmatch(clip):
        return None
    try:
        with closing(_db()) as db:
            row = db.execute("SELECT audio FROM clips WHERE id = ? AND expires > ?", (clip, time.time())).fetchone()
            return bytes(row[0]) if row else None
    except sqlite3.Error:
        return None


def _daily_limit() -> int:
    """Characters per day. The default stays inside Cloudflare's free allocation."""
    raw = os.getenv("V7_DRACO_DAILY_CHARS", "").strip()
    return min(int(raw), 200_000) if raw.isascii() and raw.isdigit() and len(raw) <= 9 else _DAILY_CHAR_LIMIT


def _split(text: str, standard: Collection[str]) -> list[str]:
    """Split at sentence ends: standard sentences stay whole, the rest form a few similar parts."""
    if text in standard:
        return [text]
    sentences = [part for part in re.split(r"(?<=[.!?]) +", text.strip()) if part]
    # Balance ordinary long replies at sentence boundaries without padding,
    # truncating, or raising the number of billable characters.
    if sentences and not any(sentence in standard for sentence in sentences):
        full = " ".join(sentences)
        if len(full) <= _PART_CHARS:
            return [full]
        if len(sentences) == 1:
            # A new MP3 resets intonation. Keep words, amounts and names
            # together, breaking only where a speaker could take a breath.
            if len(full) < 175:
                return [full]
            cuts = [m.end() for m in re.finditer(r"[,;:] | (?=(?:but|because|while|so that|which means) )", full)
                    if len(full) * .22 <= m.end() <= len(full) * .78]
            if not cuts:
                return [full]
            split = min(cuts, key=lambda i: abs(len(full) - 2*i))
            return [full[:split].rstrip(), full[split:]]
        split = min(range(1, len(sentences)),
                    key=lambda i: abs(len(" ".join(sentences[:i])) - len(" ".join(sentences[i:]))))
        return [" ".join(sentences[:split]), " ".join(sentences[split:])]
    target = _PART_CHARS
    parts: list[str] = []
    open_part = False
    for sentence in sentences:
        if sentence in standard:
            parts.append(sentence)
            open_part = False
        elif open_part and len(parts[-1]) + len(sentence) < target:
            parts[-1] += " " + sentence
        else:
            parts.append(sentence)
            open_part = True
    # A burst of three cold requests can lose the entire reply to one slow part.
    # Combine adjacent dynamic chunks, preferring the smallest combined chunk.
    # Keep standard phrases intact so their existing cache remains reusable.
    while sum(part not in standard for part in parts) > _MAX_DYNAMIC_PARTS:
        mergeable = [index for index in range(len(parts) - 1)
                     if parts[index] not in standard and parts[index + 1] not in standard]
        if not mergeable:
            break
        index = min(mergeable, key=lambda i: len(parts[i]) + len(parts[i + 1]))
        parts[index:index + 2] = [parts[index] + " " + parts[index + 1]]
    return parts


class _Rejected(Exception):
    def __init__(self, reason: str, status: int = 0, code: int = 0) -> None:
        super().__init__(reason)
        self.reason, self.status, self.code = reason, status, code

    @property
    def momentary(self) -> bool:
        """The provider answered that this one request failed and another may work."""
        return self.status == 408 or self.status >= 500 or self.code == _CAPACITY_CODE


def _error_code(response) -> int:
    """Cloudflare's numeric error code only. Its message text is never kept or logged."""
    try:
        code = json.loads(next(iter(response.iter_content(chunk_size=8192)), b""))["errors"][0]["code"]
        return code if type(code) is int else 0
    except Exception:
        return 0  # An unreadable body must never hide the status itself.


def _post_audio(url: str, **kwargs):
    """Reuse keep-alive TLS connections in production while honouring test monkeypatches."""
    if requests.post is not _ORIGINAL_REQUESTS_POST:
        return requests.post(url, **kwargs)
    session = getattr(_THREAD_HTTP, "session", None)
    if session is None:
        session = requests.Session()
        _THREAD_HTTP.session = session
    return session.post(url, **kwargs)


def _synthesise(text: str, account: str, token: str, deadline: float) -> bytes:
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/@cf/deepgram/aura-2-en"
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _Rejected("total_timeout")
    try:
        with _post_audio(url, headers={"Authorization": f"Bearer {token}", "Accept": "audio/mpeg"},
                         json={"text": text, "speaker": "draco", "encoding": "mp3"},
                         timeout=(min(_CONNECT_SECONDS, remaining), min(_READ_SECONDS, remaining)),
                         allow_redirects=False, stream=True) as response:
            status = response.status_code
            if status != 200:
                code = _error_code(response)
                raise _Rejected({_CAPACITY_CODE: "provider_busy", _ALLOWANCE_CODE: "provider_allowance_used"}.get(
                    code, "provider_http_error"), status, code)
            if response.headers.get("Content-Type", "").split(";")[0].strip().lower() != "audio/mpeg":
                raise _Rejected("unexpected_content_type", status)
            audio = bytearray()
            for chunk in response.iter_content(chunk_size=8192):
                if time.monotonic() > deadline:
                    raise _Rejected("total_timeout", status)
                if len(audio) + len(chunk) > _MAX_BYTES:
                    raise _Rejected("audio_too_large", status)
                audio.extend(chunk)
    except requests.Timeout:
        raise _Rejected("provider_timeout") from None
    except requests.RequestException:
        raise _Rejected("provider_transport_error") from None
    if len(audio) < 64 or not (audio.startswith(b"ID3") or audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0):
        raise _Rejected("invalid_mp3", status)
    return bytes(audio)


def _synthesise_once_more(text: str, account: str, token: str, deadline: float) -> bytes:
    """Repeat one quick failure, such as a dropped idle connection, before giving up the voice.

    A timeout is not repeated: it already used the caller's patience.
    """
    try:
        return _synthesise(text, account, token, deadline)
    except _Rejected as failure:
        dropped = failure.reason == "provider_transport_error"
        if not (dropped or failure.momentary) or deadline - time.monotonic() < 1:
            raise
        # A dropped connection may still have been billed. A refused request was not.
        if dropped and not _reserve(len(text)):
            raise
        _LOG.info("draco_retry reason=%s upstream_status=%d", failure.reason, failure.status)
        if not dropped:
            time.sleep(_RETRY_PAUSE_SECONDS)
    return _synthesise(text, account, token, deadline)


# What each business last saved in its phone settings. Callers refresh it before speaking.
_choices: dict[str, bool] = {}


def choose(tenant: str, chosen: bool | None) -> None:
    """Follow the business's saved voice. None keeps the operator's original opt-in."""
    if chosen is None:
        _choices.pop(tenant, None)
    else:
        _choices[tenant] = chosen


def selected(tenant: str, chosen: bool | None) -> bool:
    return chosen if chosen is not None else bool(tenant) and tenant == os.getenv("V7_DRACO_TENANT", "").strip()


def available() -> bool:
    """True when the platform has a speech account, so a business can pick Draco."""
    return bool(_ACCOUNT.fullmatch(os.getenv("V7_DRACO_CF_ACCOUNT", "").strip())
                and os.getenv("V7_DRACO_CF_TOKEN", "").strip())


def enabled(tenant: str, language: str) -> bool:
    return bool(tenant and selected(tenant, _choices.get(tenant))
                and language.lower() in {"en", "en-gb"})


class AudioPending(Exception):
    """The verified reply is being prepared and the webhook must yield."""

    def __init__(self, key=None):
        self.key = key

    def finished(self):
        """A slow wait cue should never delay an answer that is ready now."""
        if not self.key:
            return False
        try:
            with closing(_db()) as db:
                return bool(db.execute(
                    "SELECT 1 FROM prepared WHERE id=? AND expires>? AND result IS NOT NULL",
                    (self.key, time.time())).fetchone())
        except (sqlite3.Error, OSError):
            return False


def _submit(fn, *args):
    if not _PREPARE_SLOTS.acquire(blocking=False):
        return False
    try:
        future = _PREPARE_POOL.submit(fn, *args)
        future.add_done_callback(lambda _: _PREPARE_SLOTS.release())
        return True
    except RuntimeError:
        _PREPARE_SLOTS.release()
        return False


def _produce(key, text, language, tenant, standard, deadline=None, reusable=False):
    clips = None
    try:
        clips = speak(text, language, tenant, standard, deadline=deadline, reusable=reusable)
    except Exception:
        _LOG.warning("draco_fallback reason=preparation_failed")
    try:
        with closing(_db()) as db, db:
            db.execute("UPDATE prepared SET result=? WHERE id=?", (json.dumps(clips), key))
    except (sqlite3.Error, OSError):
        _LOG.warning("draco_fallback reason=preparation_store_failed")
    return clips


def _job_audio(operation, text, language, tenant, standard, *, prepare=False, deadline=None, reusable=False):
    """Share one verified synthesis across polls and processes on this clip store.

    A NULL result is still running. JSON null is a completed fallback. No text
    or caller identifiers are stored, and a lost producer has a bounded lease.
    """
    key = hashlib.sha256(json.dumps([tenant, operation, language, text]).encode()).hexdigest()
    until = time.monotonic() + _TOTAL_SECONDS + 0.5
    if deadline is not None:
        until = min(until, deadline)
    try:
        with _CLAIM_LOCK, closing(_db()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS prepared (id TEXT PRIMARY KEY, expires REAL, result TEXT)")
            now = time.time()
            db.execute("DELETE FROM prepared WHERE expires<=?", (now,))
            owner = db.execute("INSERT OR IGNORE INTO prepared VALUES (?,?,NULL)",
                               (key, now + _READY_TTL)).rowcount
        if owner:
            # The worker is already on a background thread. The webhook may
            # claim first for an instant answer or win a race with that worker.
            if prepare or deadline is None or not _submit(
                    _produce, key, text, language, tenant, standard, None, reusable):
                return _produce(key, text, language, tenant, standard, deadline, reusable)
        if prepare:
            return None
        with closing(_db()) as db:
            while True:
                row = db.execute("SELECT result,expires FROM prepared WHERE id=?", (key,)).fetchone()
                if not row or row[1] <= time.time():
                    return None
                if row[0] is not None:
                    return json.loads(row[0])
                if time.time() - (row[1] - _READY_TTL) > _TOTAL_SECONDS + 0.5:
                    _LOG.info("draco_fallback reason=preparation_expired")
                    return None
                if time.monotonic() >= until:
                    if deadline is not None:
                        raise AudioPending(key)
                    return None
                time.sleep(0.025)
    except (sqlite3.Error, OSError, ValueError):
        _LOG.warning("draco_fallback reason=preparation_failed")
    return None


def _prepare(operation, text, language, tenant, standard, reusable=False):
    _job_audio(operation, text, language, tenant, standard, prepare=True, reusable=reusable)


def warm(texts, language, tenant):
    """Make the fixed wording every call needs before anyone rings. Saved wording costs nothing."""
    if not enabled(tenant, language):
        return
    try:
        for text in dict.fromkeys(texts):
            if not _saved_phrases([text]):
                speak(text, language, tenant, {text})
    except Exception:
        _LOG.info("draco_warm outcome=skipped")


def prepare(operation, text, language, tenant, standard, reusable=False):
    """Begin TTS on verified completion without blocking the phone queue."""
    if enabled(tenant, language):
        _submit(_prepare, operation, text, language, tenant, standard, reusable)


def playback(operation, text, language, tenant, standard, *, deadline=None, disclosure=None, reusable=False):
    if operation and enabled(tenant, language):
        return _job_audio(operation, text, language, tenant, standard, deadline=deadline, reusable=reusable)
    return speak(text, language, tenant, standard, deadline=deadline, disclosure=disclosure)


def speak(text: str, language: str, tenant: str, standard: Collection[str] = (), *,
          deadline: float | None = None, disclosure: str | None = None,
          reusable: bool = False) -> list[str] | None:
    """Return opaque clip IDs in playing order, or None to use the caller's current Twilio voice.

    Only sentences listed in ``standard`` are kept for reuse, or every part when the caller
    marks the text ``reusable``: the business's own published answer, word for word. Replies
    written by the AI and caller details are never kept.
    """
    global _failures, _paused_until
    account = os.getenv("V7_DRACO_CF_ACCOUNT", "").strip()
    token = os.getenv("V7_DRACO_CF_TOKEN", "").strip()
    if not tenant or not selected(tenant, _choices.get(tenant)):
        return None
    if language.lower() not in {"en", "en-gb"}:
        _LOG.info("draco_fallback reason=unsupported_language")
        return None
    if not _ACCOUNT.fullmatch(account) or not token:
        _LOG.warning("draco_fallback reason=invalid_configuration")
        return None
    if not 1 <= len(text) <= _MAX_REPLY_CHARS:
        _LOG.info("draco_fallback reason=text_length")
        return None
    patience = _SLOT_WAIT_SECONDS if deadline is None else min(_SLOT_WAIT_SECONDS, deadline - time.monotonic())
    if not _SLOTS.acquire(timeout=max(0.0, patience)):
        _LOG.info("draco_fallback reason=concurrency_limit")
        return None
    started = time.monotonic()
    # An opening uses one clip outside Gather and one inside it. Both are
    # ready before playback so a failed half cannot skip the AI notice.
    # Reusable text always splits the same way, so a later call finds every part.
    parts = [disclosure, text] if disclosure else _split(text, () if reusable else standard)
    keep = set(parts) if reusable else {part for part in parts if part in standard}
    reused = 0

    def outcome(reason: str, status: int = 0) -> None:
        _LOG.info("draco_synthesis outcome=%s upstream_status=%d elapsed_ms=%d parts=%d reused=%d",
                  reason, status, int((time.monotonic() - started) * 1000), len(parts), reused)

    pending: dict[str, Future[bytes]] = {}
    try:
        audio = _saved_phrases(keep)
        reused = sum(part in audio for part in parts)
        missing = list(dict.fromkeys(part for part in parts if part not in audio))
        # A cold sign-off attached to a split answer must not make a
        # third concurrent request. Rebalance without caching dynamic copy.
        if len(missing) > _MAX_DYNAMIC_PARTS:
            parts = _split(text, ())
            keep = set()
            audio = {}
            reused = 0
            missing = list(dict.fromkeys(parts))
        if missing:
            deadline = min(deadline, started + _TOTAL_SECONDS) if deadline is not None else started + _TOTAL_SECONDS
            if deadline <= started:
                outcome("webhook_budget")
                return None
            if started < _paused_until:
                # A struggling provider must not add its timeout to every turn.
                outcome("cooling_down")
                return None
            if not _reserve(sum(map(len, missing))):
                outcome("daily_limit")
                return None
            pending = {part: _POOL.submit(_synthesise_once_more, part, account, token, deadline) for part in missing}
            wait(pending.values(), timeout=max(0.0, deadline - time.monotonic()))
            failure: _Rejected | None = None
            for part, future in pending.items():
                if not future.done():
                    failure = failure or _Rejected("total_timeout")
                    continue
                error = future.exception()
                if error is None:
                    audio[part] = future.result()
                    continue
                rejected = error if isinstance(error, _Rejected) else _Rejected("internal_error")
                if rejected.status and rejected.status != 200:
                    _refund(len(part))
                failure = failure or rejected
            if failure:
                _failures += 1
                if failure.status in {401, 403, 429} and not failure.momentary:
                    _paused_until = time.monotonic() + _LIMITED_COOLDOWN_SECONDS
                elif _failures >= 2:
                    _paused_until = time.monotonic() + _COOLDOWN_SECONDS
                outcome(failure.reason, failure.status)
                return None
            _failures = 0
        clips = _store([audio[part] for part in parts])
        _keep_phrases({part: audio[part] for part in missing if part in keep})
        outcome("clip_created" if clips else "clip_store_full", 200 if missing else 0)
        return clips
    except (sqlite3.Error, OSError):
        outcome("local_storage_error")
        return None
    finally:
        for future in pending.values():
            future.cancel()
        _SLOTS.release()
