"""Console and file logging with secrets redacted from formatted records."""
from __future__ import annotations

import logging
import os
import re
import traceback
from copy import copy
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock
from urllib.parse import quote, quote_plus

from flask import g, has_request_context

from app.config import Settings

_SECRET_KEY_RE = re.compile(
    r"(?:SECRET|TOKEN|PASSWORD|API_KEY|SERVICE_JSON|DSN|DATABASE_URL)",
    re.IGNORECASE,
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|api_key|hub(?:\.|%2e)verify_token|code|password|client_secret)=)[^&\s]+"
)
_ENV_CACHE_LOCK = Lock()
_ENV_CACHE: tuple[dict[object, object], re.Pattern[str] | None] | None = None


@lru_cache(maxsize=16)
def _compiled_secret_pattern(secret_values: tuple[str, ...]) -> re.Pattern[str] | None:
    spellings: set[str] = set()
    for value in secret_values:
        spellings.add(value)
        spellings.add(quote(value, safe=""))
        spellings.add(quote_plus(value))
    if not spellings:
        return None
    # Match longest spellings first so URL-encoded/compound values redact completely.
    ordered = sorted(spellings, key=len, reverse=True)
    return re.compile("|".join(re.escape(item) for item in ordered))


def _scan_secret_pattern() -> re.Pattern[str] | None:
    values: list[str] = []
    for key, value in os.environ.items():
        if value and len(value) >= 8 and _SECRET_KEY_RE.search(key):
            values.append(value)
    if not values:
        return None
    return _compiled_secret_pattern(tuple(sorted(set(values))))


def _current_secret_pattern() -> re.Pattern[str] | None:
    global _ENV_CACHE
    raw = getattr(os.environ, "_data", None)
    if not isinstance(raw, dict):
        return _scan_secret_pattern()
    cached = _ENV_CACHE
    if cached is not None:
        snapshot, pattern = cached
        try:
            if raw == snapshot:
                return pattern
        except RuntimeError:
            pass
    with _ENV_CACHE_LOCK:
        cached = _ENV_CACHE
        try:
            if cached is not None and raw == cached[0]:
                return cached[1]
            copied = raw.copy()
        except RuntimeError:
            return _scan_secret_pattern()
        compiled = _scan_secret_pattern()
        _ENV_CACHE = (copied, compiled)
        return compiled


class SafeFormatter(logging.Formatter):
    """Keep exception types/frames while excluding secret values and messages."""

    def formatException(self, exc_info) -> str:
        frames = traceback.extract_tb(exc_info[2])
        return "\n".join(f"{frame.filename}:{frame.lineno} in {frame.name}" for frame in frames) + "\n" + exc_info[0].__name__

    def format(self, record: logging.LogRecord) -> str:
        record = copy(record)
        # Other handlers may have cached an exception containing private text.
        record.exc_text = None
        if isinstance(record.args, tuple):
            record.args = tuple(type(value).__name__ if isinstance(value, BaseException) else value for value in record.args)
        elif isinstance(record.args, dict):
            # Gunicorn SafeAtoms handles mixed-case and missing header lookups.
            # Keep that mapping intact and copy only when replacing exception values.
            replacements = {key: type(value).__name__ for key, value in record.args.items()
                            if isinstance(value, BaseException)}
            if replacements:
                record.args = copy(record.args)
                record.args.update(replacements)
        output = super().format(record)
        secret_pattern = _current_secret_pattern()
        if secret_pattern is not None:
            output = secret_pattern.sub("[REDACTED]", output)
        return _QUERY_SECRET_RE.sub(r"\1[REDACTED]", output)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = getattr(g, "request_id", "-") if has_request_context() else "-"
        return True


def _mk_handler(path: Path, level: int) -> RotatingFileHandler:
    path.parent.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    h.setLevel(level)
    h.setFormatter(
        SafeFormatter("%(asctime)s [%(levelname)s] %(name)s %(request_id)s - %(message)s")
    )
    h.addFilter(RequestIdFilter())
    return h


def configure_logging(settings: Settings) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)

    # Console (Render shows stdout/stderr)
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(SafeFormatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s"))
    console.addFilter(RequestIdFilter())
    root.addHandler(console)

    console_err = logging.StreamHandler()
    console_err.setLevel(logging.ERROR)
    console_err.setFormatter(SafeFormatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s"))
    root.addHandler(console_err)

    # Optional file logs (useful locally; Render won’t show them)
    data_root = (os.getenv("V7_DATA_DIR") or "").strip()
    logs_dir = Path(os.environ.get("LOG_DIR") or (str(Path(data_root) / "logs") if data_root else "logs"))
    runtime = _mk_handler(logs_dir / "chatbot.log", logging.INFO)
    errors = _mk_handler(logs_dir / "errors.log", logging.ERROR)
    analytics = _mk_handler(logs_dir / "analytics.log", logging.INFO)

    logging.getLogger("Runtime").addHandler(runtime)
    logging.getLogger("Analytics").addHandler(analytics)
    root.addHandler(errors)

    # Make Flask/Gunicorn loggers propagate to root
    logging.getLogger("gunicorn.error").propagate = True
    logging.getLogger("gunicorn.access").propagate = True
