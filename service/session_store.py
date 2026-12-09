"""Revocable management sessions and login throttling shared by workers."""
import hashlib
import math
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from service.runtime_paths import security_db_path

_TENANT_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


def _using_postgres():
    backend = os.getenv("V7_STORAGE_BACKEND", "sqlite").strip().lower()
    if backend not in {"sqlite", "postgres"}:
        raise RuntimeError("Unsupported V7_STORAGE_BACKEND value")
    return backend == "postgres"


def _prepare_postgres_scope(db, authorized_tenant, repeatable_read):
    """Fresh read-only security checks before a caller can use the transaction."""
    import psycopg
    if repeatable_read:
        db.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    # One metadata-only exchange also sets transaction-local scope. Setting a
    # GUC is not authorization: no business SQL/caller can run until EVERY
    # returned role/RLS invariant passes below. A rejected scope rolls back.
    # Qualify the catalog functions/views before changing search_path.
    scope = authorized_tenant or ''
    row = db.execute(
        "SELECT current_user=session_user, "
        "rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, "
        "pg_catalog.pg_has_role(current_user, 'v7_backend', 'USAGE'), "
        "pg_catalog.has_schema_privilege(current_user, 'v7_private', 'CREATE'), "
        "pg_catalog.has_database_privilege(current_user, pg_catalog.current_database(), 'CREATE'), "
        "(SELECT pg_catalog.array_agg(r.rolname::text) FROM pg_catalog.pg_auth_members m "
        "JOIN pg_catalog.pg_roles r ON r.oid=m.roleid WHERE m.member=actor.oid), "
        "(SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(c.relname, "
        "c.relrowsecurity, c.relforcerowsecurity, c.relowner=actor.oid)) "
        "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='v7_private' "
        "AND c.relname IN ('management_sessions', 'login_attempts')), "
        "pg_catalog.set_config('search_path', 'pg_catalog,v7_private', true), "
        "pg_catalog.set_config('v7.tenant', %s, true) "
        "FROM pg_catalog.pg_roles actor WHERE rolname=current_user", (scope,)
    ).fetchone()
    if (row is None or len(row) != 12 or not row[0] or any(row[1:5])
            or not row[5] or row[6] or row[7]
            or set(row[8] or []) != {"v7_backend"}
            or len(row[9] or []) != 2
            or any(not table[1] or not table[2] or table[3] for table in row[9])
            or row[10] != 'pg_catalog,v7_private' or row[11] != scope):
        raise RuntimeError("PostgreSQL security role or tables are not restricted")


@contextmanager
def postgres_connection(authorized_tenant=None, *, repeatable_read=False):
    """Restricted server transaction; caller must authorize a tenant first.

    Results use psycopg's default tuple rows. A normal exit commits, and an
    exceptional exit rolls back. Tenant scope is transaction-local.
    """
    if authorized_tenant is not None and (
            not isinstance(authorized_tenant, str)
            or not _TENANT_KEY.fullmatch(authorized_tenant)
            or authorized_tenant.lower() == "versions"):
        raise ValueError("invalid_tenant")
    try:
        import psycopg
    except ImportError:
        raise RuntimeError("PostgreSQL driver unavailable") from None

    dsn = os.getenv("V7_POSTGRES_DSN", "")
    if not dsn:
        raise RuntimeError("V7_POSTGRES_DSN is required for PostgreSQL storage")
    try:
        # Never accept a weaker TLS mode from the DSN. The login must inherit
        # only the restricted backend role and must not own the private tables.
        from service.postgres_pool import connection as pooled_connection
        with pooled_connection(dsn, os.getenv("V7_SUPABASE_CA_FILE") or "system",
                initialize=lambda db: _prepare_postgres_scope(db, authorized_tenant, repeatable_read)) as db:
            yield db
    except psycopg.Error:
        # Driver errors can contain connection details or sensitive row values.
        raise RuntimeError("Security database operation failed") from None


_INITIALIZED_SQLITE: set[tuple[str, int]] = set()
_SQLITE_INIT_LOCK = threading.Lock()


@contextmanager
def connection():
    if _using_postgres():
        # Other callers still issue SQLite-specific SQL. A generic translation
        # here could bypass tenant context or silently split writable state.
        raise RuntimeError("Security database caller requires PostgreSQL port")
    path = security_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("PRAGMA synchronous=NORMAL")
        try:
            st = path.stat()
            key = (str(path), st.st_ino) if st.st_size > 0 else None
        except OSError:
            key = None
        if key is None or key not in _INITIALIZED_SQLITE:
            with _SQLITE_INIT_LOCK:
                try:
                    st = path.stat()
                    key = (str(path), st.st_ino) if st.st_size > 0 else None
                except OSError:
                    key = None
                if key is None or key not in _INITIALIZED_SQLITE:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("CREATE TABLE IF NOT EXISTS management_sessions (token_hash TEXT PRIMARY KEY, identity TEXT NOT NULL, revision TEXT NOT NULL, expires REAL NOT NULL)")
                    db.execute("CREATE TABLE IF NOT EXISTS login_attempts (ip_hash TEXT NOT NULL, attempted REAL NOT NULL)")
                    db.execute("CREATE INDEX IF NOT EXISTS login_attempts_ip ON login_attempts(ip_hash, attempted)")
                    db.execute("CREATE TABLE IF NOT EXISTS auth_login_failures (attempt TEXT PRIMARY KEY, subject_hash TEXT NOT NULL, attempted REAL NOT NULL)")
                    db.execute("CREATE INDEX IF NOT EXISTS auth_login_failures_subject_time ON auth_login_failures(subject_hash, attempted)")
                    db.commit()
            try:
                st = path.stat()
                if st.st_size > 0:
                    _INITIALIZED_SQLITE.add((str(path), st.st_ino))
            except OSError:
                pass
        yield db
        db.commit()
    finally:
        db.close()


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create(identity, revision, *, transaction=None):
    token = secrets.token_urlsafe(32)
    if transaction is not None:
        now = time.time()
        _auth_execute(transaction, "DELETE FROM management_sessions WHERE expires < ?", (now,))
        _auth_execute(transaction, "INSERT INTO management_sessions (token_hash,identity,revision,expires) VALUES (?,?,?,?)",
                      (_digest(token), json.dumps(identity), revision, now + 8 * 3600))
        return token
    if _using_postgres():
        now = time.time()
        with postgres_connection() as db:
            db.execute("DELETE FROM v7_private.management_sessions WHERE expires < %s", (now,))
            db.execute(
                "INSERT INTO v7_private.management_sessions "
                "(token_hash, identity, revision, expires) VALUES (%s, %s, %s, %s)",
                (_digest(token), json.dumps(identity), revision, now + 8 * 3600),
            )
        return token
    with connection() as db:
        db.execute("DELETE FROM management_sessions WHERE expires < ?", (time.time(),))
        db.execute("INSERT INTO management_sessions VALUES (?, ?, ?, ?)",
                   (_digest(token), json.dumps(identity), revision, time.time() + 8 * 3600))
    return token


def read(token):
    if not isinstance(token, str) or len(token) > 128:
        return None
    if _using_postgres():
        with postgres_connection() as db:
            row = db.execute(
                "SELECT identity, revision FROM v7_private.management_sessions "
                "WHERE token_hash=%s AND expires>%s",
                (_digest(token), time.time()),
            ).fetchone()
        return (json.loads(row[0]), row[1]) if row else None
    with connection() as db:
        row = db.execute("SELECT identity, revision FROM management_sessions WHERE token_hash=? AND expires>?",
                         (_digest(token), time.time())).fetchone()
    return (json.loads(row[0]), row[1]) if row else None


def revoke(token, *, transaction=None):
    if isinstance(token, str):
        if transaction is not None:
            _auth_execute(transaction, "DELETE FROM management_sessions WHERE token_hash=?", (_digest(token),))
            return
        if _using_postgres():
            with postgres_connection() as db:
                db.execute(
                    "DELETE FROM v7_private.management_sessions WHERE token_hash=%s",
                    (_digest(token),),
                )
            return
        with connection() as db:
            db.execute("DELETE FROM management_sessions WHERE token_hash=?", (_digest(token),))


def allow_login(ip):
    if _using_postgres():
        ip_hash = _digest(ip)
        # Serialize attempts for one address across all workers. A transaction
        # advisory lock is released on commit or rollback.
        lock_key = int.from_bytes(bytes.fromhex(ip_hash)[:8], "big", signed=True)
        with postgres_connection() as db:
            db.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
            now = time.time()
            db.execute("DELETE FROM v7_private.login_attempts WHERE attempted < %s", (now - 300,))
            count = db.execute(
                "SELECT COUNT(*) FROM v7_private.login_attempts "
                "WHERE ip_hash=%s AND attempted>%s",
                (ip_hash, now - 60),
            ).fetchone()[0]
            if count >= 5:
                return False
            db.execute(
                "INSERT INTO v7_private.login_attempts (ip_hash, attempted) VALUES (%s, %s)",
                (ip_hash, now),
            )
        return True
    now = time.time()
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM login_attempts WHERE attempted < ?", (now - 300,))
        count = db.execute("SELECT COUNT(*) FROM login_attempts WHERE ip_hash=? AND attempted>?",
                           (_digest(ip), now - 60)).fetchone()[0]
        if count >= 5:
            return False
        db.execute("INSERT INTO login_attempts VALUES (?, ?)", (_digest(ip), now))
    return True


def _auth_execute(db, sql, params=()):
    return db.execute(sql.replace('?', '%s') if _using_postgres() else sql, params)


def _account_retry_after(db, subject_hash, max_attempts, window_seconds, now):
    count, oldest = _auth_execute(db,
        'SELECT COUNT(*),MIN(attempted) FROM auth_login_failures WHERE subject_hash=? AND attempted>?',
        (subject_hash, now-window_seconds)).fetchone()
    return max(1, math.ceil(window_seconds-(now-oldest))) if count >= max_attempts else 0


def login_retry_after(subject_hash, *, max_attempts, window_seconds):
    with (postgres_connection() if _using_postgres() else connection()) as db:
        return _account_retry_after(db, subject_hash, max_attempts, window_seconds, time.time())


def reserve_login_attempt(subject_hash, *, max_attempts, window_seconds):
    """Count failures and in-flight checks atomically across addresses/workers."""
    if not re.fullmatch(r'[a-f0-9]{64}', subject_hash):
        raise ValueError('invalid_login_subject')
    with (postgres_connection() if _using_postgres() else connection()) as db:
        if _using_postgres():
            lock_key = int.from_bytes(bytes.fromhex(subject_hash)[:8], 'big', signed=True)
            db.execute('SELECT pg_advisory_xact_lock(%s)', (lock_key,))
        else:
            db.execute('BEGIN IMMEDIATE')
        now = time.time()
        _auth_execute(db, 'DELETE FROM auth_login_failures WHERE attempted<=?', (now-max(window_seconds,86400),))
        _auth_execute(db, 'DELETE FROM auth_login_failures WHERE subject_hash=? AND attempted<=?',
                      (subject_hash, now-window_seconds))
        retry_after = _account_retry_after(db, subject_hash, max_attempts, window_seconds, now)
        if retry_after:
            return None, retry_after
        attempt = secrets.token_urlsafe(32)
        _auth_execute(db, 'INSERT INTO auth_login_failures (attempt,subject_hash,attempted) VALUES (?,?,?)',
                      (attempt, subject_hash, now))
    return attempt, 0


def release_login_attempt(subject_hash, attempt, *, transaction=None):
    if transaction is not None:
        _auth_execute(transaction, 'DELETE FROM auth_login_failures WHERE subject_hash=? AND attempt=?',
                      (subject_hash, attempt))
        return
    with (postgres_connection() if _using_postgres() else connection()) as db:
        release_login_attempt(subject_hash, attempt, transaction=db)


def finish_login_failure(subject_hash, attempt, *, transaction=None):
    # A different successful login may reset rows while this reserved check is
    # still running. Its later failure must remain visible after that reset.
    if transaction is not None:
        _auth_execute(transaction,
            'INSERT INTO auth_login_failures (attempt,subject_hash,attempted) VALUES (?,?,?) '
            'ON CONFLICT(attempt) DO NOTHING', (attempt, subject_hash, time.time()))
        return
    with (postgres_connection() if _using_postgres() else connection()) as db:
        finish_login_failure(subject_hash, attempt, transaction=db)


def reset_login_failures(subject_hash, *, transaction=None):
    if transaction is not None:
        _auth_execute(transaction, 'DELETE FROM auth_login_failures WHERE subject_hash=?', (subject_hash,))
        return
    with (postgres_connection() if _using_postgres() else connection()) as db:
        reset_login_failures(subject_hash, transaction=db)


def consume_totp(identity, secret, timestep, *, database=None):
    """Consume one account's accepted time step atomically across all workers."""
    key = _digest(identity + ":" + secret)

    def consume(db):
        if _using_postgres():
            row = db.execute(
                "INSERT INTO v7_private.totp_steps (account_hash, step) VALUES (%s, %s) "
                "ON CONFLICT(account_hash) DO UPDATE SET step=excluded.step "
                "WHERE v7_private.totp_steps.step < excluded.step RETURNING step",
                (key, timestep),
            ).fetchone()
            return row is not None
        db.execute("CREATE TABLE IF NOT EXISTS totp_steps (account_hash TEXT PRIMARY KEY, step INTEGER NOT NULL)")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "INSERT INTO totp_steps (account_hash, step) VALUES (?, ?) "
            "ON CONFLICT(account_hash) DO UPDATE SET step=excluded.step "
            "WHERE totp_steps.step < excluded.step RETURNING step", (key, timestep),
        ).fetchone()
        return row is not None

    if database is not None:
        return consume(database)
    source = postgres_connection() if _using_postgres() else connection()
    with source as db:
        return consume(db)
