"""Content-free channel trace logging correlating request_id and channel trace_id."""
from __future__ import annotations

import json
import logging
import re

from flask import g, has_request_context

TRACE_LOGGER_NAME = "V7.Trace"
_LOGGER = logging.getLogger(TRACE_LOGGER_NAME)
_REQUEST_ID = re.compile(r"[a-f0-9]{24}\Z")
_SAFE_VALUE = re.compile(r"[A-Za-z0-9_.:-]{1,80}\Z", re.ASCII)
_FORBIDDEN_PREFIXES = ("sk-", "sk_", "rk_", "whsec_", "EAAG", "Bearer", "AC")
_CHANNELS = frozenset({"web", "whatsapp", "phone", "email", "billing", "worker"})
_STAGES = frozenset({
    "received", "verified", "routed", "processed", "sent", "delivered",
    "skipped", "failed", "handoff", "poll",
})


def current_request_id() -> str:
    """Return the validated per-request trace identifier, or '-' outside HTTP context."""
    if not has_request_context():
        return "-"
    value = g.get("request_id", "")
    return value if isinstance(value, str) and _REQUEST_ID.fullmatch(value) else "-"


def safe_token(value: object, *, max_len: int = 80) -> str:
    """Accept only short, content-free operational tokens; reject secrets, PII and prose."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if (not text or len(text) > max_len or "@" in text
            or not _SAFE_VALUE.fullmatch(text)
            or text.startswith(_FORBIDDEN_PREFIXES)):
        return ""
    return text


def trace_event(
    channel: str,
    stage: str,
    outcome: str,
    *,
    reason: str = "",
    request_id: str = "",
    trace_id: str = "",
    source: str = "",
    status: str = "",
    elapsed_ms: float | int | None = None,
    count: int | None = None,
    level: int = logging.INFO,
    logger: logging.Logger | None = None,
) -> dict[str, object]:
    """Emit a single-line, redacted structured trace record without secrets or customer content."""
    rid = request_id if isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id) else current_request_id()
    record: dict[str, object] = {
        "v": 1,
        "channel": channel if channel in _CHANNELS else "worker",
        "stage": stage if stage in _STAGES else "processed",
        "outcome": safe_token(outcome) or "unknown",
        "request_id": rid,
    }
    for key, raw in (("trace_id", trace_id), ("source", source), ("reason", reason), ("status", status)):
        cleaned = safe_token(raw)
        if cleaned:
            record[key] = cleaned
    if isinstance(elapsed_ms, (int, float)) and not isinstance(elapsed_ms, bool) and 0 <= elapsed_ms <= 3_600_000:
        record["elapsed_ms"] = round(float(elapsed_ms), 2)
    if type(count) is int and 0 <= count <= 100_000:
        record["count"] = count
    target = logger or _LOGGER
    target.log(level, "TRACE %s", json.dumps(record, separators=(",", ":")))
    return record
