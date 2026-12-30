"""Today's date where V7's businesses trade, so dated offers and notices change at local midnight."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def business_today(now: datetime | None = None) -> date:
    """UK calendar day. A server without timezone data falls back to UTC."""
    now = now or datetime.now(timezone.utc)
    try:
        return now.astimezone(ZoneInfo('Europe/London')).date()
    except ZoneInfoNotFoundError:
        return now.astimezone(timezone.utc).date()
