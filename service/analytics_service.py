"""In-process analytics facade used by the chat pipeline; persists through analytics_db."""
from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from service import analytics_db

SettingsLike = Any


# ---------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------
def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _utc_now_iso() -> str:
    return _utc_iso(datetime.now(timezone.utc))


def _since_iso(minutes: int) -> str:
    m = int(minutes or 1440)
    if m < 1:
        m = 1
    return _utc_iso(datetime.now(timezone.utc) - timedelta(minutes=m))


def _clamp_int(v: Any, default: int, lo: int, hi: int) -> int:
    try:
        x = int(v)
    except Exception:
        return default
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x


def _norm_tenant(t: Optional[str]) -> str:
    # CRITICAL: consistent tenant means reads match writes
    return analytics_db._norm_tenant(t)


def _norm_channel(ch: Optional[str]) -> str:
    ch = (ch or "web").strip().lower() or "web"
    return ch if ch in ("web", "whatsapp") else "web"


def _norm_session_id(sid: Optional[str]) -> str:
    return (sid or "unknown").strip() or "unknown"


def _table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        rows = con.execute(f"PRAGMA table_info({table})").fetchall()
        return {r["name"] for r in rows}
    except Exception:
        return set()


def _ensure_columns(con: sqlite3.Connection, table: str, wanted: Dict[str, str]) -> None:
    existing = _table_columns(con, table)
    for col, ddl in wanted.items():
        if col not in existing:
            try:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
            except Exception:
                pass


_WAL_INITIALIZED: set[tuple[str, int, int]] = set()


# ---------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------
@dataclass
class AnalyticsService:
    settings: SettingsLike

    def __post_init__(self) -> None:
        self.db_path = os.getenv("ANALYTICS_DB_PATH") or analytics_db.DB_PATH
        self.ensure_ready()

    # -----------------------
    # SQLite
    # -----------------------
    def _conn(self) -> sqlite3.Connection:
        if analytics_db._using_postgres():
            raise RuntimeError("Analytics database caller requires PostgreSQL port")
        try:
            st = os.stat(self.db_path)
            wal_key: Optional[tuple[str, int, int]] = (self.db_path, st.st_ino, st.st_dev) if st.st_size > 0 else None
        except OSError:
            wal_key = None
        if wal_key is None or wal_key not in _WAL_INITIALIZED:
            os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        con.row_factory = sqlite3.Row
        try:
            if wal_key is None or wal_key not in _WAL_INITIALIZED:
                con.execute("PRAGMA journal_mode=WAL;")
                try:
                    st = os.stat(self.db_path)
                    if st.st_size > 0:
                        _WAL_INITIALIZED.add((self.db_path, st.st_ino, st.st_dev))
                except OSError:
                    pass
            con.execute("PRAGMA synchronous=NORMAL;")
            con.execute("PRAGMA foreign_keys=ON;")
            con.execute("PRAGMA busy_timeout=30000;")
        except Exception:
            pass
        return con

    # -----------------------
    # Schema / migrations
    # -----------------------
    def ensure_ready(self) -> None:
        """
        Migration-safe schema that matches dashboard expectations.

        IMPORTANT:
        - tenant MUST be stored consistently (we normalize to UPPERCASE at write + read)
        - leads must be UNIQUE(tenant, lead_id)
        """
        if analytics_db._using_postgres():
            analytics_db.init_db()
            return
        with self._conn() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  ts_utc TEXT NOT NULL,
                  tenant TEXT NOT NULL,
                  channel TEXT NOT NULL,
                  session_id TEXT NOT NULL,
                  event_type TEXT NOT NULL,
                  intent TEXT,
                  text TEXT,
                  lead_id TEXT,
                  error_code TEXT,
                  error_type TEXT,
                  meta_json TEXT
                );
                """
            )

            con.execute(
                """
                CREATE TABLE IF NOT EXISTS leads (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  tenant TEXT NOT NULL,
                  lead_id TEXT NOT NULL,
                  name TEXT,
                  phone TEXT,
                  status TEXT DEFAULT 'Open',
                  tags TEXT DEFAULT '[]',
                  last_session_id TEXT,
                  updated_utc TEXT NOT NULL,
                  UNIQUE(tenant, lead_id)
                );
                """
            )

            # Ensure columns exist even if older schema created the tables
            _ensure_columns(
                con,
                "events",
                {
                    "intent": "intent TEXT",
                    "text": "text TEXT",
                    "lead_id": "lead_id TEXT",
                    "error_code": "error_code TEXT",
                    "error_type": "error_type TEXT",
                    "meta_json": "meta_json TEXT",
                },
            )
            _ensure_columns(
                con,
                "leads",
                {
                    "tenant": "tenant TEXT",
                    "lead_id": "lead_id TEXT",
                    "name": "name TEXT",
                    "phone": "phone TEXT",
                    "status": "status TEXT",
                    "tags": "tags TEXT",
                    "last_session_id": "last_session_id TEXT",
                    "updated_utc": "updated_utc TEXT",
                },
            )

            # indexes
            try:
                con.execute("CREATE INDEX IF NOT EXISTS idx_events_tenant_ts ON events(tenant, ts_utc);")
                con.execute("CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);")
                con.execute("CREATE INDEX IF NOT EXISTS idx_events_channel ON events(channel);")
                con.execute("CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);")
                con.execute("CREATE INDEX IF NOT EXISTS idx_events_lead ON events(lead_id);")
                con.execute("CREATE INDEX IF NOT EXISTS idx_leads_tenant_updated ON leads(tenant, updated_utc);")
            except Exception:
                pass

    # -----------------------
    # Lead APIs
    # -----------------------
    def upsert_lead(
        self,
        *,
        tenant: str,
        lead_id: str,
        phone: Optional[str] = None,
        name: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> None:
        if analytics_db._using_postgres():
            analytics_db.upsert_lead(tenant=tenant, lead_id=lead_id, phone=phone, name=name,
                                     session_id=session_id)
            return
        tenant_n = _norm_tenant(tenant)
        lead_id_n = (lead_id or "unknown").strip() or "unknown"
        now = _utc_now_iso()

        with self._conn() as con:
            con.execute(
                """
                INSERT INTO leads (tenant, lead_id, name, phone, status, tags, updated_utc)
                VALUES (?, ?, ?, ?, 'Open', '[]', ?)
                ON CONFLICT(tenant, lead_id) DO UPDATE SET
                  name=COALESCE(excluded.name, leads.name),
                  phone=COALESCE(excluded.phone, leads.phone),
                  updated_utc=excluded.updated_utc;
                """,
                (tenant_n, lead_id_n, name, phone, now),
            )
            if session_id is not None:
                con.execute('UPDATE leads SET last_session_id=? WHERE tenant=? AND lead_id=?',
                            (_norm_session_id(session_id), tenant_n, lead_id_n))

    def upsert_lead_session(self, *, tenant: str, lead_id: str, session_id: str,
                            phone: Optional[str] = None, name: Optional[str] = None) -> None:
        self.upsert_lead(tenant=tenant, lead_id=lead_id, session_id=session_id, phone=phone, name=name)

    def set_lead_session(
        self,
        *,
        tenant: str,
        lead_id: str,
        session_id: str,
    ) -> None:
        if analytics_db._using_postgres():
            analytics_db.set_lead_session(tenant=tenant, lead_id=lead_id, session_id=session_id)
            return
        tenant_n = _norm_tenant(tenant)
        lead_id_n = (lead_id or "unknown").strip() or "unknown"
        session_id_n = _norm_session_id(session_id)
        now = _utc_now_iso()

        with self._conn() as con:
            con.execute(
                """
                INSERT INTO leads (tenant, lead_id, updated_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(tenant, lead_id) DO UPDATE SET
                  updated_utc=excluded.updated_utc;
                """,
                (tenant_n, lead_id_n, now),
            )
            con.execute(
                """
                UPDATE leads
                SET last_session_id=?, updated_utc=?
                WHERE tenant=? AND lead_id=?;
                """,
                (session_id_n, now, tenant_n, lead_id_n),
            )

    # -----------------------
    # Event / message logging
    # -----------------------
    def log_message(
        self,
        *,
        tenant: str,
        channel: str,  # web|whatsapp
        direction: str,  # inbound|outbound
        session_id: str,
        text: str = "",
        intent: str = "unknown",
        lead_id: Optional[str] = None,
        store: Optional[str] = None,
        products: Optional[List[str]] = None,
        is_fallback: bool = False,
        is_error: bool = False,  # legacy flag
        error_code: str = "",
        error_type: str = "",
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        if analytics_db._using_postgres():
            event_type = "msg_in" if (direction or "inbound").strip().lower() == "inbound" else "msg_out"
            meta = {"store": store, "products": products or [], "fallback": bool(is_fallback),
                    "error": bool(is_error)}
            if extra and isinstance(extra, dict):
                meta["extra"] = extra
            analytics_db._insert_event(
                tenant=tenant, channel=channel, session_id=session_id,
                event_type=event_type, intent=intent or "unknown", text=text,
                lead_id=lead_id or "", error_code=error_code, error_type=error_type,
                meta_json=json.dumps(meta, ensure_ascii=False),
            )
            return
        tenant_n = _norm_tenant(tenant)
        ch = _norm_channel(channel)
        sid = _norm_session_id(session_id)
        direction_n = (direction or "inbound").strip().lower()
        event_type = "msg_in" if direction_n == "inbound" else "msg_out"

        meta: Dict[str, Any] = {
            "store": store,
            "products": products or [],
            "fallback": bool(is_fallback),
            "error": bool(is_error),
        }
        if extra and isinstance(extra, dict):
            meta["extra"] = extra

        with self._conn() as con:
            con.execute(
                """
                INSERT INTO events(ts_utc, tenant, channel, session_id, event_type, intent, text, lead_id, error_code, error_type, meta_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    _utc_now_iso(),
                    tenant_n,
                    ch,
                    sid,
                    event_type,
                    (intent or "unknown").strip().lower() or "unknown",
                    text or "",
                    (lead_id or "").strip(),
                    error_code or "",
                    error_type or "",
                    json.dumps(meta, ensure_ascii=False),
                ),
            )

    def log_error(
        self,
        *,
        tenant: str,
        channel: str,
        session_id: str,
        lead_id: Optional[str] = None,
        error_code: str = "",
        error_type: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        if analytics_db._using_postgres():
            analytics_db.log_error(tenant=tenant, channel=channel, session_id=session_id,
                                   lead_id=lead_id, error_code=error_code,
                                   error_type=error_type, meta=meta)
            return
        tenant_n = _norm_tenant(tenant)
        ch = _norm_channel(channel)
        sid = _norm_session_id(session_id)

        m = dict(meta or {})
        m["error"] = True

        with self._conn() as con:
            con.execute(
                """
                INSERT INTO events(ts_utc, tenant, channel, session_id, event_type, intent, lead_id, error_code, error_type, meta_json)
                VALUES (?, ?, ?, ?, 'error', 'system_error', ?, ?, ?, ?);
                """,
                (
                    _utc_now_iso(),
                    tenant_n,
                    ch,
                    sid,
                    (lead_id or "").strip(),
                    error_code or "",
                    error_type or "",
                    json.dumps(m, ensure_ascii=False),
                ),
            )

    # Back-compat
    def log_event(self, *args: Any, **kwargs: Any) -> None:
        # Very old code path support
        if analytics_db._using_postgres():
            analytics_db.log_event(*args, **kwargs)
            return
        try:
            tenant = _norm_tenant(kwargs.get("tenant") or (args[0] if args else "default"))
            channel = _norm_channel(kwargs.get("channel") or (args[1] if len(args) > 1 else "web"))
            session_id = _norm_session_id(kwargs.get("session_id") or (args[2] if len(args) > 2 else "unknown"))
            event_type = str(kwargs.get("event_type") or (args[3] if len(args) > 3 else "event"))
            lead_id = str(kwargs.get("lead_id") or (args[4] if len(args) > 4 else "")) if True else ""
            meta_json = kwargs.get("meta_json") or (args[5] if len(args) > 5 else None)

            with self._conn() as con:
                con.execute(
                    """
                    INSERT INTO events(ts_utc, tenant, channel, session_id, event_type, lead_id, meta_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (_utc_now_iso(), tenant, channel, session_id, event_type, lead_id, json.dumps(meta_json) if isinstance(meta_json, dict) else str(meta_json or "")),
                )
        except Exception:
            return

    # -----------------------
    # Reads (dashboard)
    # -----------------------
    def get_kpis(self, *, tenant: str, minutes: int = 1440) -> Dict[str, Any]:
        if analytics_db._using_postgres():
            result = analytics_db.get_kpis(tenant=tenant, minutes=minutes)
            result["window_minutes"] = result.pop("minutes")
            return result
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)

        with self._conn() as con:
            row = con.execute(
                """
                SELECT
                  SUM(CASE WHEN event_type='msg_in'  THEN 1 ELSE 0 END) AS inbound,
                  SUM(CASE WHEN event_type='msg_out' THEN 1 ELSE 0 END) AS outbound,
                  COUNT(DISTINCT CASE WHEN event_type IN ('msg_in','msg_out') THEN session_id END) AS sessions,
                  SUM(CASE WHEN event_type='msg_out' AND json_extract(meta_json,'$.fallback') = 1 THEN 1 ELSE 0 END) AS fallbacks,
                  SUM(CASE WHEN event_type='error' THEN 1 ELSE 0 END) AS errors
                FROM events
                WHERE tenant=? AND ts_utc>=?;
                """,
                (tenant_n, since),
            ).fetchone()

            leads_row = con.execute(
                "SELECT COUNT(*) AS n FROM leads WHERE tenant=? AND updated_utc>=?;",
                (tenant_n, since),
            ).fetchone()

        inbound = int(row["inbound"] or 0)
        outbound = int(row["outbound"] or 0)
        fallbacks = int(row["fallbacks"] or 0)
        errors = int(row["errors"] or 0)
        outbound_net = max(0, outbound - fallbacks - errors)

        return {
            "tenant": tenant_n,
            "window_minutes": int(minutes),
            "inbound": inbound,
            "outbound": outbound,
            "outbound_net": outbound_net,
            "total": inbound + outbound,
            "sessions": int(row["sessions"] or 0),
            "leads": int((leads_row["n"] if leads_row else 0) or 0),
            "fallbacks": fallbacks,
            "errors": errors,
        }

    def get_timeseries(self, *, tenant: str, minutes: int = 1440, bucket_minutes: int = 60) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_timeseries(tenant=tenant, minutes=minutes,
                                               bucket_minutes=bucket_minutes)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT substr(ts_utc,1,13) AS t,
                       SUM(CASE WHEN event_type='msg_in'  THEN 1 ELSE 0 END) AS inbound,
                       SUM(CASE WHEN event_type='msg_out' THEN 1 ELSE 0 END) AS outbound
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type IN ('msg_in','msg_out')
                GROUP BY t
                ORDER BY t;
                """,
                (tenant_n, since),
            ).fetchall()

        return [{"t": r["t"], "inbound": int(r["inbound"] or 0), "outbound": int(r["outbound"] or 0)} for r in rows]

    def get_sessions_timeseries(self, *, tenant: str, minutes: int = 1440, bucket_minutes: int = 60) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_sessions_timeseries(tenant=tenant, minutes=minutes,
                                                        bucket_minutes=bucket_minutes)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT substr(ts_utc,1,13) AS t,
                       COUNT(DISTINCT session_id) AS sessions
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type IN ('msg_in','msg_out')
                GROUP BY t
                ORDER BY t;
                """,
                (tenant_n, since),
            ).fetchall()

        return [{"t": r["t"], "sessions": int(r["sessions"] or 0)} for r in rows]

    def get_channels_split(self, *, tenant: str, minutes: int = 1440) -> Dict[str, Any]:
        if analytics_db._using_postgres():
            return analytics_db.get_channels_split(tenant=tenant, minutes=minutes)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT channel,
                       SUM(CASE WHEN event_type='msg_in'  THEN 1 ELSE 0 END) AS inbound,
                       SUM(CASE WHEN event_type='msg_out' THEN 1 ELSE 0 END) AS outbound
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type IN ('msg_in','msg_out')
                GROUP BY channel;
                """,
                (tenant_n, since),
            ).fetchall()

        out: Dict[str, Any] = {}
        for r in rows:
            ch = (r["channel"] or "unknown").strip().lower() or "unknown"
            inbound = int(r["inbound"] or 0)
            outbound = int(r["outbound"] or 0)
            out[ch] = {"inbound": inbound, "outbound": outbound, "total": inbound + outbound}
        return out

    def get_top_intents(self, *, tenant: str, minutes: int = 1440, top: int = 10) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_top_intents(tenant=tenant, minutes=minutes, top=top)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)
        top = max(1, min(_clamp_int(top, 10, 1, 50), 50))

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT COALESCE(NULLIF(intent,''),'unknown') AS intent,
                       COUNT(*) AS n
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type='msg_out'
                GROUP BY intent
                ORDER BY n DESC
                LIMIT ?;
                """,
                (tenant_n, since, top),
            ).fetchall()

        return [{"label": r["intent"], "count": int(r["n"] or 0)} for r in rows]

    def get_fallbacks(self, *, tenant: str, minutes: int = 1440, top: int = 10) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_fallbacks(tenant=tenant, minutes=minutes, top=top)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)
        top = max(1, min(_clamp_int(top, 10, 1, 50), 50))

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT COALESCE(NULLIF(intent,''),'fallback') AS intent,
                       COUNT(*) AS n
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type='msg_out'
                  AND json_extract(meta_json,'$.fallback') = 1
                GROUP BY intent
                ORDER BY n DESC
                LIMIT ?;
                """,
                (tenant_n, since, top),
            ).fetchall()

        return [{"label": r["intent"], "count": int(r["n"] or 0)} for r in rows]

    def get_errors(self, *, tenant: str, minutes: int = 1440, top: int = 10) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_errors(tenant=tenant, minutes=minutes, top=top)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)
        top = max(1, min(_clamp_int(top, 10, 1, 50), 50))

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT COALESCE(NULLIF(error_code,''),'error') AS code,
                       COUNT(*) AS n
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type='error'
                GROUP BY code
                ORDER BY n DESC
                LIMIT ?;
                """,
                (tenant_n, since, top),
            ).fetchall()

        return [{"label": r["code"], "count": int(r["n"] or 0)} for r in rows]

    def get_common_questions(self, *, tenant: str, minutes: int = 1440, top: int = 10) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_common_questions(tenant=tenant, minutes=minutes, top=top)
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)
        top = max(1, min(_clamp_int(top, 10, 1, 50), 50))

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT LOWER(TRIM(COALESCE(text,''))) AS q,
                       COUNT(*) AS n
                FROM events
                WHERE tenant=? AND ts_utc>=?
                  AND event_type='msg_in'
                  AND TRIM(COALESCE(text,'')) != ''
                GROUP BY q
                ORDER BY n DESC
                LIMIT ?;
                """,
                (tenant_n, since, top),
            ).fetchall()

        return [{"question": r["q"], "count": int(r["n"] or 0)} for r in rows]

    def get_leads(self, *, tenant: str, limit: int = 50) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_leads(tenant=tenant, limit=limit)
        tenant_n = _norm_tenant(tenant)
        limit = max(1, min(_clamp_int(limit, 50, 1, 500), 500))

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT lead_id, name, phone, status, tags, updated_utc, last_session_id
                FROM leads
                WHERE tenant=?
                ORDER BY updated_utc DESC
                LIMIT ?;
                """,
                (tenant_n, limit),
            ).fetchall()

        out: List[Dict[str, Any]] = []
        for r in rows:
            raw_tags = r["tags"] or "[]"
            try:
                tags = json.loads(raw_tags)
                if not isinstance(tags, list):
                    tags = []
            except Exception:
                tags = []

            out.append(
                {
                    "lead_id": r["lead_id"],
                    "name": r["name"],
                    "phone": r["phone"],
                    "status": r["status"] or "Open",
                    "tags": tags,
                    "updated_utc": r["updated_utc"],
                    "last_session_id": r["last_session_id"],
                }
            )
        return out

    # -----------------------
    # Daily overview series (dashboard expects minutes + limit_days)
    # -----------------------
    def get_overview_daily(self, *, tenant: str, minutes: int = 1440, limit_days: int = 45) -> List[Dict[str, Any]]:
        if analytics_db._using_postgres():
            return analytics_db.get_overview_daily(tenant=tenant, minutes=minutes,
                                                   limit_days=limit_days)
        """
        Returns per-day totals:
          inbound, outbound, fallbacks, errors, outbound_net
        """
        tenant_n = _norm_tenant(tenant)
        since = _since_iso(minutes)
        limit_days = _clamp_int(limit_days, 45, 1, 365)

        with self._conn() as con:
            rows = con.execute(
                """
                SELECT
                  substr(ts_utc,1,10) AS d,
                  SUM(CASE WHEN event_type='msg_in'  THEN 1 ELSE 0 END) AS inbound,
                  SUM(CASE WHEN event_type='msg_out' THEN 1 ELSE 0 END) AS outbound,
                  SUM(CASE WHEN event_type='msg_out' AND json_extract(meta_json,'$.fallback') = 1 THEN 1 ELSE 0 END) AS fallbacks,
                  SUM(CASE WHEN event_type='error' THEN 1 ELSE 0 END) AS errors
                FROM events
                WHERE tenant=? AND ts_utc>=?
                GROUP BY d
                ORDER BY d DESC
                LIMIT ?;
                """,
                (tenant_n, since, limit_days),
            ).fetchall()

        # reverse for ascending chart order
        out: List[Dict[str, Any]] = []
        for r in reversed(rows):
            inbound = int(r["inbound"] or 0)
            outbound = int(r["outbound"] or 0)
            fallbacks = int(r["fallbacks"] or 0)
            errors = int(r["errors"] or 0)
            outbound_net = max(0, outbound - fallbacks - errors)
            out.append(
                {
                    "d": r["d"],
                    "inbound": inbound,
                    "outbound": outbound,
                    "fallbacks": fallbacks,
                    "errors": errors,
                    "outbound_net": outbound_net,
                }
            )
        return out

    # -----------------------
    # CSV export helper
    # -----------------------
    def leads_csv(self, *, tenant: str) -> str:
        tenant_n = _norm_tenant(tenant)
        rows = self.get_leads(tenant=tenant_n, limit=500)

        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["updated_utc", "name", "phone", "status", "tags", "last_session_id", "lead_id"])
        for r in rows:
            w.writerow(
                [
                    r.get("updated_utc", ""),
                    r.get("name", ""),
                    r.get("phone", ""),
                    r.get("status", ""),
                    json.dumps(r.get("tags", []), ensure_ascii=False),
                    r.get("last_session_id", ""),
                    r.get("lead_id", ""),
                ]
            )
        return out.getvalue()
