"""In-request application mail, join decisions, trial status and checkout messaging."""
import time
from unittest.mock import Mock

from service import business_applications as applications, included_credit, registration_mail, subscriptions, tenant_access
from tests.conftest import set_test_identity
from tests.test_business_applications import apply, decide
from tests.test_registration import owner, request_account

pytest_plugins = ['tests.test_business_applications', 'tests.test_registration', 'tests.test_subscriptions']


def test_application_approval_mail_sends_when_worker_is_off(workspace, monkeypatch):
    sent = Mock()
    monkeypatch.setattr(registration_mail, 'configured', lambda: True)
    monkeypatch.setattr(registration_mail, 'send_transactional', sent)
    apply(workspace)
    assert decide(workspace, 'approve').status_code == 200
    bodies = ' '.join(str(call) for call in sent.call_args_list)
    assert 'approved' in bodies.lower()
    with applications.database() as db:
        pending = applications._execute(
            db, "SELECT COUNT(*) FROM business_application_notifications WHERE state='pending'",
        ).fetchone()[0]
    assert pending == 0


def test_join_decision_emails_are_sent(client, app, mailbox):
    assert request_account(client, 'join', 'EXAMPLE').status_code == 202
    assert client.post('/auth/register/confirm', json={'code': mailbox['new@testing.test']}).status_code == 200
    operator = app.test_client()
    owner(operator)
    request_id = operator.get('/admin/api/join-requests').json['requests'][0]['id']
    assert operator.post('/admin/api/join-requests/' + request_id, json={'decision': 'approve'}).status_code == 200
    assert 'new@testing.test' in mailbox.get('transactional', [])


def test_trial_activation_includes_end_and_first_charge_dates(client):
    tenant_access.register('EXAMPLE')
    subscriptions.select_plan('EXAMPLE', 'starter')
    subscriptions._contract('EXAMPLE', 'platform')
    due = int(time.time()) + 14 * 86400
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_plan_state SET active_plan='starter' WHERE tenant='EXAMPLE'")
        db.execute(
            "UPDATE billing_contracts SET subscription='sub_trial', status='trialing', next_due=? "
            "WHERE tenant='EXAMPLE' AND kind='platform'",
            (due,),
        )
        db.execute(
            "INSERT INTO billing_invoices VALUES ('in_trial_dates','EXAMPLE','platform','2026-12',1,NULL,0,0,0,'paid','[]',NULL)",
        )
    with applications.database('EXAMPLE', write=True) as db:
        applications.schema(db)
        applications._execute(
            db,
            'INSERT INTO business_applications (tenant,status,revision,details,contact_email,policy_version,created,updated) '
            'VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            ('EXAMPLE', 'APPROVED', 1, '{}', 'owner@example.test', 'draft-2', 1, 1),
        )
        applications._execute(db, "UPDATE business_applications SET status='APPROVED' WHERE tenant='EXAMPLE'")
    included_credit.grant_trial('EXAMPLE', 'sub_trial')
    result = tenant_access.activation('EXAMPLE')
    assert result['status'] == 'trialing'
    assert result['trial_ends'] == due
    assert result['first_charge_at'] == due


def test_trial_billing_unavailable_is_logged_for_operators(client, monkeypatch, caplog):
    monkeypatch.setattr(subscriptions, 'checkout', Mock(side_effect=ValueError('trial_billing_unavailable')))
    with client.session_transaction() as state:
        set_test_identity(client, state, {
            'id': 'owner', 'email': 'owner@example.test', 'roles': ['business_owner'], 'tenant': 'EXAMPLE',
        })
    with caplog.at_level('ERROR'):
        response = client.post('/billing/checkout?tenant=EXAMPLE', json={'kind': 'platform', 'plan_id': 'starter'})
    assert response.status_code == 400
    assert response.json['error'] == 'trial_billing_unavailable'
    assert 'trial_billing_unavailable' in caplog.text
