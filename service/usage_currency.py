"""Cached public ECB USD/GBP reference rate with TARGET-calendar freshness."""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from contextlib import closing, contextmanager
from datetime import date, datetime, time as dt_time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from service import analytics_db, session_store

URL = "https://api.frankfurter.dev/v2/providers/ecb/rate/usd/gbp"
_TARGET_TZ = ZoneInfo("Europe/Berlin")
_PUBLICATION_TIME = dt_time(16, 0)
_GRACE_BUSINESS_DAYS = 1
_lock = threading.Lock()
_next_refresh = 0.0


def _now() -> datetime:
    """Current instant in UTC. Tests freeze this clock."""
    return datetime.now(timezone.utc)


def _target_now(now: datetime | None = None) -> datetime:
    current = now if now is not None else _now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(_TARGET_TZ)


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian computus; TARGET closes on Good Friday and Easter Monday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def target_closed(day: date) -> bool:
    """True on weekends and TARGET closing days when the ECB publishes no rate."""
    if day.weekday() >= 5:
        return True
    if (day.month, day.day) in {(1, 1), (5, 1), (12, 25), (12, 26)}:
        return True
    easter = _easter_sunday(day.year)
    return day == easter - timedelta(days=2) or day == easter + timedelta(days=1)


def _previous_target_day(day: date) -> date:
    cursor = day - timedelta(days=1)
    while target_closed(cursor):
        cursor -= timedelta(days=1)
    return cursor


def expected_latest_publication_date(now: datetime | None = None) -> date:
    """Latest date the ECB would have published a euro reference rate by now."""
    current = _target_now(now)
    today = current.date()
    if not target_closed(today) and current.time() >= _PUBLICATION_TIME:
        return today
    if target_closed(today):
        cursor = today
        while target_closed(cursor):
            cursor -= timedelta(days=1)
        return cursor
    return _previous_target_day(today)


def _oldest_current_rate_date(now: datetime | None = None) -> date:
    oldest = expected_latest_publication_date(now)
    for _ in range(_GRACE_BUSINESS_DAYS):
        oldest = _previous_target_day(oldest)
    return oldest


def _parsed_rate(reference: dict) -> Decimal | None:
    try:
        value = Decimal(str(reference["rate"]))
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return None
    if not value.is_finite() or not 0 < value < 10:
        return None
    return value


def _parsed_rate_date(reference: dict) -> date | None:
    try:
        raw = reference["date"]
        if isinstance(raw, date) and not isinstance(raw, datetime):
            return raw
        return date.fromisoformat(str(raw))
    except (KeyError, TypeError, ValueError):
        return None


def rate_is_current(reference: dict | None, *, now: datetime | None = None) -> bool:
    """True when a USD/GBP reference is usable for paid work and published prices.

    A rate counts as current when it is the latest TARGET publication expected by
    now, or one TARGET business day older. Missing, invalid, future-dated and
    genuinely outdated rates fail closed.
    """
    if not isinstance(reference, dict) or reference.get("stale") is True:
        return False
    if _parsed_rate(reference) is None:
        return False
    rate_date = _parsed_rate_date(reference)
    if rate_date is None:
        return False
    today = _target_now(now).date()
    if rate_date > today:
        return False
    return rate_date >= _oldest_current_rate_date(now)


def _reference_payload(rate, rate_date, source: str) -> dict:
    payload = {"rate": float(rate) if not isinstance(rate, float) else rate,
               "date": rate_date if isinstance(rate_date, str) else rate_date.isoformat(),
               "source": source}
    payload["stale"] = not rate_is_current(payload)
    return payload


def _configured_gbp_rate():
    """Optional operator reference, with the same freshness rule as ECB rates."""
    try:
        raw = os.getenv("V7_USAGE_USD_GBP_RATE", "").strip()
        if len(raw) > 64:
            return None
        value = Decimal(raw)
        rate_date = date.fromisoformat(os.getenv("V7_USAGE_RATE_DATE", ""))
        today = _target_now().date()
        if not value.is_finite() or not 0 < value < 10 or rate_date > today:
            return None
    except (InvalidOperation, ValueError):
        return None
    return _reference_payload(value, rate_date, "Configured operator rate")


@contextmanager
def _rate_connection():
    if session_store._using_postgres():
        with session_store.postgres_connection() as con:
            yield con
    else:
        with closing(analytics_db._conn()) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS usage_exchange_rate (
                pair TEXT PRIMARY KEY, rate REAL NOT NULL, rate_date TEXT NOT NULL)""")
            yield con


def cached_gbp_rate() -> dict | None:
    """Read an existing public reference without waiting for a provider refresh."""
    if os.getenv("V7_USAGE_USD_GBP_RATE", "").strip():
        return _configured_gbp_rate()
    table = "v7_private.usage_exchange_rate" if session_store._using_postgres() else "usage_exchange_rate"
    with _rate_connection() as con:
        row = con.execute(f"SELECT rate, rate_date FROM {table} WHERE pair='USD/GBP'").fetchone()
    if row is None:
        return None
    try:
        rate = float(row[0])
        rate_date = date.fromisoformat(str(row[1]))
    except (TypeError, ValueError):
        return None
    return _reference_payload(rate, rate_date, "ECB via Frankfurter")


def gbp_rate() -> dict | None:
    if os.getenv("V7_USAGE_USD_GBP_RATE", "").strip():
        return _configured_gbp_rate()
    global _next_refresh
    # Reserve one refresh under a short lock. Other dashboard reads use the
    # saved rate instead of queueing behind an external request or its DB lease.
    with _lock:
        refresh = time.monotonic() >= _next_refresh
        if refresh:
            _next_refresh = time.monotonic() + 900
    if refresh:
        try:
            request = Request(URL, headers={"User-Agent": "V7-Usage/1.0", "Accept": "application/json"})
            with urlopen(request, timeout=3) as response:
                body = response.read(16385)
            if len(body) > 16384:
                raise ValueError("invalid_reference_rate")
            data = json.loads(body)
            if not isinstance(data, dict) or isinstance(data.get("rate"), bool):
                raise ValueError("invalid_reference_rate")
            rate = float(data["rate"])
            rate_date = date.fromisoformat(data["date"])
            today = _target_now().date()
            if (data.get("base") != "USD" or data.get("quote") != "GBP"
                    or not math.isfinite(rate) or not 0 < rate < 10 or rate_date > today):
                raise ValueError("invalid_reference_rate")
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            logging.getLogger(__name__).warning("Usage currency refresh unavailable (%s)", type(exc).__name__)
        else:
            with _rate_connection() as con:
                if session_store._using_postgres():
                    con.execute(
                        "INSERT INTO v7_private.usage_exchange_rate (pair, rate, rate_date) "
                        "VALUES ('USD/GBP', %s, %s) ON CONFLICT (pair) DO UPDATE "
                        "SET rate=excluded.rate, rate_date=excluded.rate_date",
                        (rate, rate_date.isoformat()),
                    )
                else:
                    con.execute("INSERT OR REPLACE INTO usage_exchange_rate VALUES ('USD/GBP', ?, ?)",
                                (rate, rate_date.isoformat()))
            with _lock:
                _next_refresh = time.monotonic() + 3600
    return cached_gbp_rate()
