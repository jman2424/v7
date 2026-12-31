"""Platform admins can send one fixed test email to their own address only."""
import json
from pathlib import Path

from flask.testing import FlaskClient

from service import platform_test_email, registration_mail
from service.audit import AuditService
from tests.conftest import set_test_identity


def _identity(client, *, role, email, user_id):
    with client.session_transaction() as state:
        set_test_identity(client, state, {
            'id': user_id, 'email': email, 'roles': [role], 'tenant': 'EXAMPLE',
        })


def _audit_events():
    path = Path(AuditService().log_path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def test_platform_admin_sends_fixed_test_email_to_own_address(client, monkeypatch):
    platform_test_email.reset_limiter()
    sent = []
    monkeypatch.setattr(registration_mail, 'send_transactional',
                        lambda email, subject, text, html, *, idempotency_key: sent.append(
                            (email, subject, text, html, idempotency_key)))
    _identity(client, role='platform_admin', email='admin@example.test', user_id='admin')
    response = client.post('/admin/api/platform/test-email', json={})
    assert response.status_code == 200
    assert response.json == {'ok': True, 'result': 'sent'}
    assert len(sent) == 1
    assert sent[0][0] == 'admin@example.test'
    assert sent[0][1] == platform_test_email.SUBJECT
    assert 'SMTP_PASSWORD' not in response.get_data(as_text=True)
    events = [row for row in _audit_events() if row.get('action') == 'platform.test_email']
    assert events and events[-1]['extra']['result'] == 'sent'
    assert 'admin@example.test' not in json.dumps(events[-1])


def test_test_email_rejects_recipient_and_non_admins(client, app, monkeypatch):
    platform_test_email.reset_limiter()
    sent = []
    monkeypatch.setattr(registration_mail, 'send_transactional',
                        lambda *args, **kwargs: sent.append(args[0]))
    assert client.post('/admin/api/platform/test-email', json={}).status_code == 401
    owner = app.test_client()
    _identity(owner, role='business_owner', email='owner@example.test', user_id='owner')
    assert owner.post('/admin/api/platform/test-email', json={}).status_code == 403
    staff = app.test_client()
    _identity(staff, role='business_staff', email='staff@example.test', user_id='staff')
    assert staff.post('/admin/api/platform/test-email', json={}).status_code == 403
    admin = app.test_client()
    _identity(admin, role='platform_admin', email='admin@example.test', user_id='admin')
    rejected = admin.post('/admin/api/platform/test-email', json={'email': 'victim@example.test'})
    assert rejected.status_code == 400
    assert rejected.json['error'] == 'invalid_test_email_request'
    queried = admin.post('/admin/api/platform/test-email?to=victim@example.test', json={})
    assert queried.status_code == 400
    assert sent == []


def test_test_email_requires_csrf(app, monkeypatch):
    platform_test_email.reset_limiter()
    monkeypatch.setattr(registration_mail, 'send_transactional', lambda *args, **kwargs: None)
    raw = FlaskClient(app)
    _identity(raw, role='platform_admin', email='admin@example.test', user_id='admin')
    response = raw.post('/admin/api/platform/test-email', json={})
    assert response.status_code == 403


def test_missing_admin_email_is_reported_without_sending(client, monkeypatch):
    platform_test_email.reset_limiter()
    sent = []
    monkeypatch.setattr(registration_mail, 'send_transactional',
                        lambda *args, **kwargs: sent.append(args[0]))
    monkeypatch.setattr(platform_test_email, 'admin_email', lambda user: '')
    _identity(client, role='platform_admin', email='admin@example.test', user_id='admin')
    response = client.post('/admin/api/platform/test-email', json={})
    assert response.status_code == 400
    assert response.json['error'] == 'platform_admin_email_missing'
    assert sent == []


def test_test_email_is_limited_to_three_per_hour(client, monkeypatch):
    platform_test_email.reset_limiter()
    monkeypatch.setattr(registration_mail, 'send_transactional', lambda *args, **kwargs: None)
    _identity(client, role='platform_admin', email='admin@example.test', user_id='admin')
    for _ in range(3):
        assert client.post('/admin/api/platform/test-email', json={}).status_code == 200
    blocked = client.post('/admin/api/platform/test-email', json={})
    assert blocked.status_code == 429
    assert blocked.json['error'] == 'test_email_rate_limited'


def test_test_email_failure_returns_error_class_without_secrets(client, monkeypatch):
    platform_test_email.reset_limiter()

    def boom(*args, **kwargs):
        raise RuntimeError('SMTP_PASSWORD=super-secret host=smtp.example')

    monkeypatch.setattr(registration_mail, 'send_transactional', boom)
    _identity(client, role='platform_admin', email='admin@example.test', user_id='admin')
    response = client.post('/admin/api/platform/test-email', json={})
    assert response.status_code == 502
    assert response.json == {'ok': False, 'result': 'failed', 'error_class': 'RuntimeError'}
    body = response.get_data(as_text=True)
    assert 'super-secret' not in body
    assert 'smtp.example' not in body
    events = [row for row in _audit_events() if row.get('action') == 'platform.test_email']
    assert events[-1]['extra']['error_class'] == 'RuntimeError'
    assert 'super-secret' not in json.dumps(events[-1])
