"""Verified owner onboarding and owner-approved, least-privilege join requests."""
import json
import re
import secrets
import time
from contextlib import contextmanager

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, hmac
from flask import current_app, session
from werkzeug.security import check_password_hash, generate_password_hash

from retrieval.storage import Storage
from service import registration_mail, session_store
from service.account_service import AccountService, valid_account_email


def _schema(db):
    if session_store._using_postgres():
        return
    db.execute('''CREATE TABLE IF NOT EXISTS registration_requests (
        id TEXT PRIMARY KEY, email TEXT NOT NULL, password_hash TEXT NOT NULL,
        kind TEXT NOT NULL, tenant TEXT NOT NULL, business_name TEXT NOT NULL,
        code_hash TEXT NOT NULL, expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL, created REAL NOT NULL, decided_by TEXT)''')
    db.execute('CREATE INDEX IF NOT EXISTS registration_email_time ON registration_requests(email,created)')
    db.execute('CREATE INDEX IF NOT EXISTS registration_tenant_status ON registration_requests(tenant,status)')
    if 'application' not in {row[1] for row in db.execute('PRAGMA table_info(registration_requests)')}:
        db.execute("ALTER TABLE registration_requests ADD COLUMN application TEXT NOT NULL DEFAULT '{}'")


def _database():
    return session_store.postgres_connection() if session_store._using_postgres() else session_store.connection()


def _execute(db, sql, params=()):
    return db.execute(sql.replace('?', '%s') if session_store._using_postgres() else sql, params)


def signup_referral(tenant, user):
    account_id = user.get('id') or ''
    if not account_id.startswith('signup:'):
        return ''
    with _database() as db:
        _schema(db)
        row = _execute(db, "SELECT application FROM registration_requests WHERE id=? AND tenant=? "
                       "AND email=? AND kind='owner' AND status='approved'",
                       (account_id[7:], tenant, user['email'].lower())).fetchone()
    return json.loads(row[0]).get('referral_code', '') if row else ''


def _lock_request_key(db, key):
    if session_store._using_postgres():
        lock = int.from_bytes(bytes.fromhex(session_store._digest(key))[:8], 'big', signed=True)
        db.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
    else:
        db.execute('BEGIN IMMEDIATE')


def _code_hash(request_id, code):
    # Six-digit email codes have low entropy. Pepper them with the app key
    # and use a salted, memory-hard hash before storing them.
    return generate_password_hash(f'{request_id}:{code}:{current_app.secret_key}', method='scrypt')


def _code_matches(saved, request_id, code):
    if saved.startswith('scrypt:'):
        return check_password_hash(saved, f'{request_id}:{code}:{current_app.secret_key}')
    # Keep codes already issued before this release usable until they expire.
    verifier = hmac.HMAC(current_app.secret_key.encode(), hashes.SHA256())
    verifier.update(f'{request_id}:{code}'.encode())
    try:
        verifier.verify(bytes.fromhex(saved))
    except (InvalidSignature, ValueError):
        return False
    return True


def start(data):
    if not registration_mail.configured():
        raise RuntimeError('Email verification is not configured. Contact the platform operator.')
    if not isinstance(data, dict) or any(not isinstance(data.get(k, ''), str) for k in ('email', 'password', 'kind', 'tenant', 'business_name')):
        raise ValueError('Enter valid account details.')
    email = data.get('email', '').strip().lower()
    password = data.get('password', '')
    kind = data.get('kind')
    if len(email) > 254 or not valid_account_email(email):
        raise ValueError('Enter a valid email address.')
    if not 12 <= len(password) <= 256:
        raise ValueError('Use a password between 12 and 256 characters.')
    if kind not in {'owner', 'join'}:
        raise ValueError('Choose create a business or request to join.')
    tenant = Storage.validate_tenant_key(data.get('tenant', '').strip() or
                                       ('B_' + secrets.token_hex(12) if kind == 'owner' else ''))
    if kind == 'join':
        tenant = current_app.container.storage.canonical_tenant_key(tenant)
    name = data.get('business_name', '').strip()
    if kind == 'owner' and not 1 <= len(name) <= 120:
        raise ValueError('Enter a business name up to 120 characters.')
    if len(name) > 120:
        raise ValueError('Business name is too long.')
    application = {}
    if kind == 'owner':
        from service import business_applications as applications
        policy = applications.settings(public=True)
        if not policy['intake_enabled']:
            raise applications.ApplicationError('business_application_intake_closed', 503)
        application = applications.validate_details(data, policy=policy)
        referral = data.get('referral_code')
        if isinstance(referral, str) and re.fullmatch(r'V7-[0-9A-F]{32}', referral, re.IGNORECASE):
            application['referral_code'] = referral.upper()
        application.update(accepted_terms=True, policy_version=policy['policy_version'])
    now = time.time()
    request_id = secrets.token_urlsafe(32)
    code = f'{secrets.randbelow(1000000):06d}'
    with _database() as db:
        _schema(db)
        _lock_request_key(db, email)
        # Remove abandoned secrets, while keeping a bounded window for abuse limits.
        _execute(db, "UPDATE registration_requests SET password_hash='',code_hash='',status='expired' WHERE status='verification' AND expires<?", (now,))
        _execute(db, 'DELETE FROM registration_requests WHERE created<?', (now-30*86400,))
        recent = _execute(db, 'SELECT COUNT(*),MAX(created) FROM registration_requests WHERE email=? AND created>?', (email, now-86400)).fetchone()
        if recent[0] >= 5 or (recent[1] and recent[1] > now-60):
            raise ValueError('Please wait before requesting another verification code.')
        _execute(db, 'INSERT INTO registration_requests (id,email,password_hash,kind,tenant,business_name,code_hash,expires,status,created,application) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                   (request_id,email,generate_password_hash(password),kind,tenant,name,_code_hash(request_id,code),now+600,'verification',now,json.dumps(application)))
    try:
        registration_mail.send_code(email, code)
    except Exception as exc:
        with _database() as db:
            # Failed deliveries must not consume the email cooldown or daily quota.
            _execute(db, "DELETE FROM registration_requests WHERE id=? AND status='verification'", (request_id,))
        current_app.logger.warning('Registration verification mail could not be sent (%s)', type(exc).__name__)
        raise RuntimeError('Verification email could not be sent. Try later or contact the operator.') from None
    session['registration_request'] = request_id
    return {'status': 'verification', 'email': email, 'tenant': tenant}


def status():
    with _database() as db:
        _schema(db)
        _execute(db, "UPDATE registration_requests SET password_hash='',code_hash='',status='expired' WHERE (status='verification' AND expires<?) OR (status='pending' AND created<?)", (time.time(),time.time()-30*86400))
        row = _execute(db, 'SELECT email,tenant,status,expires,attempts,created FROM registration_requests WHERE id=?', (session.get('registration_request', ''),)).fetchone()
    if not row:
        return None
    state = row[2]
    if (state == 'verification' and (row[3] < time.time() or row[4] >= 5)) or (state == 'pending' and row[5] < time.time()-30*86400):
        state = 'expired'
    return {'email': row[0], 'tenant': row[1], 'status': state}


def _owner_mailbox(email):
    local, _, domain = email.strip().lower().rpartition('@')
    if domain in {'gmail.com', 'googlemail.com'}:
        return local.split('+', 1)[0].replace('.', '') + '@gmail.com'
    return email.strip().lower()


def _check_new_owner(db, storage, email):
    mailbox = _owner_mailbox(email)
    if session_store._using_postgres():
        _lock_request_key(db, 'signup-owner:' + mailbox)
        exists = db.execute('SELECT v7_private.signup_owner_exists(%s)', (mailbox,)).fetchone()[0]
    else:
        # SQLite provisions documents after committing the creating state.
        creating = db.execute("SELECT email FROM registration_requests WHERE kind='owner' AND status='creating'")
        accounts = AccountService(storage)
        exists = any(_owner_mailbox(row[0]) == mailbox for row in creating) or any(
            _owner_mailbox(row['email']) == mailbox
            for tenant in storage.tenant_keys() for row in accounts.list_accounts(tenant)
            if 'business_owner' in row['roles']
        )
    from service.security import _business_users
    if exists or any(_owner_mailbox(str(row.get('email') or '')) == mailbox
                     and 'business_owner' in (row.get('roles') or []) for row in _business_users()):
        raise ValueError('An account already exists for this email. Use the existing sign-in.')


def _reserved_email(email):
    import os
    from service.security import _registry_users
    mailbox = _owner_mailbox(email)
    if mailbox == _owner_mailbox(os.getenv('ADMIN_USERNAME', '')):
        return True
    return any(_owner_mailbox(str(user.get('email') or '')) == mailbox
               for user in _registry_users(current_app.container))


def confirm(code):
    if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
        raise ValueError('Enter the six-digit verification code.')
    if session_store._using_postgres():
        return _confirm_postgres(code)
    request_id = session.get('registration_request', '')
    storage = current_app.container.storage
    invalid = False
    owner_details = None
    with _database() as db:
        _schema(db)
        if not session_store._using_postgres():
            db.execute('BEGIN IMMEDIATE')
        lock = ' FOR UPDATE' if session_store._using_postgres() else ''
        row = _execute(db, "SELECT email,password_hash,kind,tenant,business_name,code_hash,application FROM registration_requests WHERE id=? AND status='verification' AND expires>? AND attempts<5" + lock, (request_id,time.time())).fetchone()
        if not row:
            raise ValueError('Verification expired or already used. Start again.')
        email, password_hash, kind, tenant, name, expected, application = row
        if not _code_matches(expected, request_id, code):
            _execute(db, 'UPDATE registration_requests SET attempts=attempts+1 WHERE id=?', (request_id,))
            _execute(db, "UPDATE registration_requests SET status='expired',password_hash='',code_hash='' WHERE id=? AND attempts>=5", (request_id,))
            invalid = True
        else:
            if _reserved_email(email):
                raise ValueError('An account already exists for this email. Use the existing sign-in.')
            if kind == 'join':
                if not storage.tenant_exists(tenant):
                    raise ValueError('This company request cannot be completed. Check the company key with its owner.')
                if any(a['email'] == email for a in AccountService(storage).list_accounts(tenant)):
                    raise ValueError('An account already exists for this company. Use the existing sign-in.')
                _execute(db, "UPDATE registration_requests SET status='pending',code_hash='' WHERE id=?", (request_id,))
            else:
                _check_new_owner(db, storage, email)
                owner_details = (email,password_hash,tenant,name,application)
                _execute(db, "UPDATE registration_requests SET status='creating',code_hash='' WHERE id=?", (request_id,))
    if owner_details:
        email,password_hash,tenant,name,application = owner_details
        from service.tenant_service import TenantService
        identity = {'id':'signup:'+request_id,'email':email,'tenant':tenant,'roles':['business_owner']}
        try:
            TenantService(storage).create_tenant(tenant,name,owner=identity,
                initial_account={'id':identity['id'],'email':email,'password_hash':password_hash,'roles':['business_owner'],'active':True,'permissions':[]})
            from service.business_applications import submit_verified
            submit_verified(tenant, email, json.loads(application))
        except Exception:
            with _database() as db:
                _execute(db, "UPDATE registration_requests SET status='failed',password_hash='' WHERE id=?", (request_id,))
            raise ValueError('The workspace could not be created. The company key may already be in use. Sign in if your account was created, or contact the operator.') from None
        with _database() as db:
            _execute(db, "UPDATE registration_requests SET status='approved',password_hash='' WHERE id=?", (request_id,))
        from service.application_notifications import deliver_pending_mail
        deliver_pending_mail(current_app.container)
    if invalid:
        raise ValueError('Code not accepted. Check your email and try again.')
    return status()


def _confirm_postgres(code):
    """Create an owner's workspace and finish its request in one transaction."""
    request_id = session.get('registration_request', '')
    storage = current_app.container.storage
    invalid = False
    with _database() as db:
        row = _execute(db, "SELECT email,password_hash,kind,tenant,business_name,code_hash,application "
                       "FROM registration_requests WHERE id=? AND status='verification' "
                       "AND expires>? AND attempts<5 FOR UPDATE", (request_id,time.time())).fetchone()
        if not row:
            raise ValueError('Verification expired or already used. Start again.')
        email, password_hash, kind, tenant, name, expected, application = row
        if not _code_matches(expected, request_id, code):
            _execute(db, 'UPDATE registration_requests SET attempts=attempts+1 WHERE id=?', (request_id,))
            _execute(db, "UPDATE registration_requests SET status='expired',password_hash='',code_hash='' "
                       "WHERE id=? AND attempts>=5", (request_id,))
            invalid = True
        else:
            if _reserved_email(email):
                raise ValueError('An account already exists for this email. Use the existing sign-in.')
            if kind == 'join':
                tenant = storage.canonical_tenant_key(tenant)
                if not storage.tenant_exists(tenant):
                    raise ValueError('This company request cannot be completed. Check the company key with its owner.')
                if any(a['email'] == email for a in AccountService(storage).list_accounts(tenant)):
                    raise ValueError('An account already exists for this company. Use the existing sign-in.')
                _execute(db, "UPDATE registration_requests SET status='pending',code_hash='',tenant=? WHERE id=?", (tenant,request_id))
            else:
                from service.account_service import ACCOUNT_FILE
                from service.postgres_business_documents import PostgresBusinessDocuments
                from service.tenant_access import owner_key
                from service.tenant_service import TenantService
                _check_new_owner(db, storage, email)
                repository = PostgresBusinessDocuments(tenant)
                identity = {'id':'signup:'+request_id,'email':email,'tenant':tenant,'roles':['business_owner']}
                documents = TenantService._starter_documents(name)
                documents[ACCOUNT_FILE] = [{**identity, 'password_hash':password_hash,
                                            'active':True,'permissions':[]}]
                # The validated, verified request determines scope. This scope
                # is transaction-local and matches all workspace document rows.
                db.execute("SELECT set_config('v7.tenant', %s, true)", (tenant,))
                try:
                    repository.create_tenant(documents, owner_key=owner_key(identity), transaction=db)
                    from service.business_applications import submit_verified
                    submit_verified(tenant, email, json.loads(application), db=db)
                except Exception:
                    raise ValueError('The workspace could not be created. The company key may already be in use. '
                                     'Use a different company key or contact the operator.') from None
                _execute(db, "UPDATE registration_requests SET status='approved',password_hash='',code_hash='' "
                           "WHERE id=?", (request_id,))
    if invalid:
        raise ValueError('Code not accepted. Check your email and try again.')
    if kind == 'owner':
        from service.application_notifications import deliver_pending_mail
        deliver_pending_mail(current_app.container)
    return status()


def pending(tenant):
    tenant = current_app.container.storage.canonical_tenant_key(tenant)
    with _database() as db:
        _schema(db)
        tenant_match = 'tenant=?' if session_store._using_postgres() else 'lower(tenant)=lower(?)'
        rows = _execute(db, "SELECT id,email,created FROM registration_requests WHERE "+tenant_match+" AND status='pending' AND created>? ORDER BY created LIMIT 100", (tenant,time.time()-30*86400)).fetchall()
    return [{'id':r[0],'email':r[1],'created':r[2]} for r in rows]


@contextmanager
def _decision_database(tenant):
    storage = current_app.container.storage
    if session_store._using_postgres():
        # Account documents and request status share the tenant transaction.
        with storage.write_lock(tenant) as db:
            yield db
    else:
        with _database() as db:
            _schema(db)
            db.execute('BEGIN IMMEDIATE')
            with storage.write_lock(tenant):
                yield db


def _notify_join_decision(tenant, email, approve):
    """Email the applicant after a join decision. A mail failure never undoes the decision."""
    from service import registration_mail
    if not registration_mail.configured():
        return
    subject = ('Your request to join ' + tenant + ' was approved') if approve else (
        'Your request to join ' + tenant + ' was declined')
    body = (
        'The business owner approved your request to join ' + tenant +
        '. Sign in with your password and set up an authenticator. Staff access does not include billing.'
        if approve else
        'The business owner declined your request to join ' + tenant +
        '. Contact the business owner if you think this is a mistake.'
    )
    url = current_app.container.settings.BASE_URL.rstrip('/') + '/console/'
    text = body + '\n\nOpen the workspace: ' + url + '\n\nVertex Seven\n'
    html = ('<!doctype html><html lang="en"><body><p>' + body + '</p><p><a href="' + url +
            '">Open the workspace</a></p></body></html>')
    try:
        registration_mail.send_transactional(
            email, subject, text, html,
            idempotency_key='v7-join-' + tenant + '-' + email + '-' + ('approved' if approve else 'rejected'),
        )
    except Exception as exc:
        current_app.logger.warning('Join decision mail could not be sent (%s)', type(exc).__name__)


def decide(tenant, request_id, approve, actor):
    tenant = current_app.container.storage.canonical_tenant_key(tenant)
    with _decision_database(tenant) as db:
        _schema(db)
        lock = ' FOR UPDATE' if session_store._using_postgres() else ''
        tenant_match = 'tenant=?' if session_store._using_postgres() else 'lower(tenant)=lower(?)'
        row = _execute(db, "SELECT email,password_hash FROM registration_requests WHERE id=? AND "+tenant_match+" AND status='pending' AND created>?" + lock, (request_id,tenant,time.time()-30*86400)).fetchone()
        if not row:
            raise ValueError('Request not found or already processed.')
        if approve:
            service = AccountService(current_app.container.storage)
            accounts = service._accounts(tenant)
            if any(a.get('email','').lower() == row[0] for a in accounts):
                raise ValueError('An account already exists for this email in this company.')
            # Never accept client-provided roles, account IDs, activation or permissions.
            from service.account_service import ACCOUNT_FILE
            account = {'id':'signup:'+request_id,'email':row[0],'password_hash':row[1],
                       'roles':['business_staff'],'active':True,'permissions':[]}
            service.storage._write_json(tenant,ACCOUNT_FILE,[*accounts,account])
        email = row[0]
        _execute(db, "UPDATE registration_requests SET status=?,password_hash='',code_hash='',decided_by=? WHERE id=?", ('approved' if approve else 'rejected',actor,request_id))
    _notify_join_decision(tenant, email, approve)
